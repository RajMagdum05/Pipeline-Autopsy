"""Exercise the Insurance SDK exporter against a real local Autopsy HTTP service."""

from __future__ import annotations

import importlib
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import uvicorn


ROOT = Path(__file__).resolve().parents[1]
INSURANCE_BACKEND = ROOT / "insurance-pipeline" / "backend"
INSURANCE_TESTS = INSURANCE_BACKEND / "tests"
AUTOPSY_BACKEND = ROOT / "pipeline-autopsy"
API_KEY = "integration-test-autopsy-key"


def _unused_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _wait_for_service(client: httpx.Client, url: str, server: uvicorn.Server) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not server.should_exit:
        try:
            if client.get(f"{url}/health").status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise AssertionError("Autopsy HTTP service did not become healthy")


def test_insurance_claim_exports_over_otlp_and_is_diagnosed_by_autopsy(tmp_path, monkeypatch):
    """Use separate app databases and real OTLP/HTTP between the two applications."""
    sys.path[:0] = [str(AUTOPSY_BACKEND), str(INSURANCE_BACKEND), str(INSURANCE_TESTS)]
    autopsy_db = tmp_path / "autopsy.db"
    # The two services must be isolated even when a developer's local .env
    # points at PostgreSQL. Keep both databases disposable for this test.
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'insurance-claims.db').as_posix()}")
    monkeypatch.setenv("POLICY_DATABASE_URL", f"sqlite:///{(tmp_path / 'insurance-policy.db').as_posix()}")
    monkeypatch.setenv("AUTOPSY_DATABASE_URL", f"sqlite:///{autopsy_db.as_posix()}")
    monkeypatch.setenv("AUTOPSY_BLOB_DIR", str(tmp_path / "autopsy-blobs"))
    monkeypatch.setenv("AUTOPSY_API_KEY", API_KEY)
    monkeypatch.setenv("AUTOPSY_REQUIRE_API_KEY", "true")
    monkeypatch.setenv("AUTOPSY_SETTLE_SECONDS", "0")
    monkeypatch.setenv("AUTOPSY_LLM_MODEL", "")
    monkeypatch.setenv("AUTOPSY_EVIDENCE_LEVEL", "E1")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")

    import autopsy.main as autopsy_main

    autopsy_app = autopsy_main.app

    async def _hold_worker_loop():
        import asyncio

        await asyncio.Event().wait()

    # Drive the exact worker function deterministically below; keep its polling
    # loop out of the test to avoid racing the explicit due-job run.
    monkeypatch.setattr(autopsy_main, "run_worker", _hold_worker_loop)

    port = _unused_port()
    autopsy_url = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("AUTOPSY_ENDPOINT", autopsy_url)
    monkeypatch.setenv("AUTOPSY_API_KEY", API_KEY)

    server = uvicorn.Server(uvicorn.Config(
        autopsy_app, host="127.0.0.1", port=port, log_level="error", access_log=False,
    ))
    server_thread = threading.Thread(target=lambda: __import__("asyncio").run(server.serve()), daemon=True)
    server_thread.start()

    headers = {"X-Autopsy-Api-Key": API_KEY}
    engine = None
    client = None
    try:
        with httpx.Client(timeout=5) as autopsy_client:
            _wait_for_service(autopsy_client, autopsy_url, server)
            manifest_path = ROOT / "shared-docs" / "manifests" / "insurance-claims.yaml"
            import yaml

            manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
            registered = autopsy_client.put(
                f"{autopsy_url}/v1/pipelines/insurance-claims/versions/2.0.0",
                json=manifest, headers=headers,
            )
            assert registered.status_code == 200, registered.text
            for manifest_name, pipeline_name in (
                ("insurance-policy-ingestion.yaml", "insurance-policy-ingestion"),
                ("insurance-policy-rag-search.yaml", "insurance-policy-rag-search"),
            ):
                policy_manifest = yaml.safe_load((ROOT / "shared-docs" / "manifests" / manifest_name).read_text(encoding="utf-8"))
                response = autopsy_client.put(
                    f"{autopsy_url}/v1/pipelines/{pipeline_name}/versions/1.0.0",
                    json=policy_manifest, headers=headers,
                )
                assert response.status_code == 200, response.text

            claim_run_tests = importlib.import_module("test_claim_run")
            client, _, engine, claim_id = claim_run_tests.setup(
                tmp_path, monkeypatch, run_status="COMPLETED",
            )
            with client:
                result = claim_run_tests.post_process(client, claim_id)
                assert result.status_code == 200, result.text
                business = result.json()
                assert business["decision"]["decision"] == "APPROVED"

                import autopsy_sdk

                assert autopsy_sdk.flush(timeout=10)

                # Exercise the isolated Insurance-owned policy store and the
                # actual policy API while Autopsy OTLP is configured.
                from sqlalchemy import create_engine
                from sqlalchemy.orm import sessionmaker
                from app.policy_rag.database import PolicyBase, get_policy_db

                policy_engine = create_engine(f"sqlite:///{(tmp_path / 'rag-policy.db').as_posix()}")
                PolicyBase.metadata.create_all(policy_engine)
                policy_factory = sessionmaker(bind=policy_engine, autoflush=False, expire_on_commit=False)
                def policy_db_override():
                    with policy_factory() as session:
                        yield session
                client.app.dependency_overrides[get_policy_db] = policy_db_override
                monkeypatch.setenv("POLICY_RAG_API_KEY", "integration-policy-read-key")
                monkeypatch.setenv("POLICY_RAG_ADMIN_API_KEY", "integration-policy-admin-key")
                monkeypatch.setenv("POLICY_RAG_LLM_ENABLED", "false")
                policy_headers = {"X-Policy-Api-Key": "integration-policy-read-key"}
                policy_admin_headers = {"X-Policy-Api-Key": "integration-policy-admin-key"}
                policy_text = (
                    "2.1 Annual inpatient benefit limit\n"
                    "TELEMETRY_SENTINEL_POLICY_TEXT states the annual benefit limit is INR 50000 per insured person."
                )
                indexed = client.post("/v1/policy-rag/policies", headers=policy_admin_headers, json={
                    "tenant_id": "tenant-demo", "policy_id": "health-demo", "version": "demo-v1",
                    "source_name": "synthetic-rag.pdf", "effective_from": "2024-01-01",
                    "approval_status": "approved", "approved_by": "integration-test-owner",
                    "pages": [{"page_number": 1, "text": policy_text}],
                })
                assert indexed.status_code == 201, indexed.text
                searched = client.post("/v1/policy-rag/search", headers=policy_headers, json={
                    "tenant_id": "tenant-demo", "policy_id": "health-demo", "version": "demo-v1",
                    "effective_on": "2024-08-01",
                    "query": "What is the annual inpatient benefit limit?",
                })
                assert searched.status_code == 200, searched.text
                assert searched.json()["citations"], searched.text
                assert searched.json()["citations"][0]["clause_id"] == "2.1"
                assert searched.json()["analysis"]["statements"][0]["citation_ids"]
                assert autopsy_sdk.flush(timeout=10)
                policy_engine.dispose()

            execution_id = business["run_id"]
            execution = None
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                response = autopsy_client.get(
                    f"{autopsy_url}/v1/executions/{execution_id}", headers=headers,
                )
                if response.status_code == 200:
                    execution = response.json()
                    break
                time.sleep(0.1)
            assert execution is not None, "Insurance OTLP trace was not ingested by Autopsy"
            spans_response = autopsy_client.get(
                f"{autopsy_url}/v1/executions/{execution_id}/spans", headers=headers,
            )
            assert spans_response.status_code == 200, spans_response.text
            spans = spans_response.json()["spans"]
            assert any(row["attrs"].get("pipeline.span.role") == "execution" for row in spans)
            assert any(row["attrs"].get("pipeline.stage.name") == "adjudication" for row in spans)

            diagnosis_response = autopsy_client.get(
                f"{autopsy_url}/v1/executions/{execution_id}/diagnosis", headers=headers,
            )
            if diagnosis_response.status_code == 409:
                from autopsy.db.database import SessionLocal
                from autopsy.worker.jobs import process_due_jobs

                from autopsy.db.models import DiagnosisJobRecord, ExecutionRecord

                now = datetime.now(timezone.utc)
                for offset in (1, 2):
                    processed = process_due_jobs(
                        SessionLocal, now=now + timedelta(minutes=offset),
                    )
                    assert processed >= 1, "queued Autopsy diagnosis jobs were not processed"
                    with SessionLocal() as db:
                        execution_row = db.get(ExecutionRecord, execution_id)
                        job_row = db.get(DiagnosisJobRecord, execution_id)
                        if execution_row.status == "diagnosed":
                            assert job_row.status == "done"
                            break
                        # E2 manifests requeue once when the producer is running
                        # at E1 and has therefore uploaded no artifacts.
                        assert job_row.status == "pending" and job_row.attempt == 1
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    diagnosis_response = autopsy_client.get(
                        f"{autopsy_url}/v1/executions/{execution_id}/diagnosis", headers=headers,
                    )
                    if diagnosis_response.status_code == 200:
                        break
                    time.sleep(0.1)
            assert diagnosis_response.status_code == 200, diagnosis_response.text
            diagnosis = diagnosis_response.json()
            assert diagnosis["execution_id"] == execution_id
            assert diagnosis["pipeline"] == "insurance-claims"
            assert diagnosis["explanation"]["source"] == "template"

            exported = repr(spans)
            for sensitive_value in ("Asha Rao", "POL-101", "100.00", "150.00"):
                assert sensitive_value not in exported
            for pipeline_name, stage_name in (
                ("insurance-policy-ingestion", "policy_ingestion"),
                ("insurance-policy-rag-search", "policy_retrieval"),
            ):
                records = []
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    response = autopsy_client.get(
                        f"{autopsy_url}/v1/executions", params={"pipeline": pipeline_name}, headers=headers,
                    )
                    assert response.status_code == 200, response.text
                    records = response.json()["executions"]
                    if records:
                        break
                    time.sleep(0.1)
                assert records, f"No {pipeline_name} trace reached Autopsy"
                rag_spans_response = autopsy_client.get(
                    f"{autopsy_url}/v1/executions/{records[0]['id']}/spans", headers=headers,
                )
                assert rag_spans_response.status_code == 200, rag_spans_response.text
                rag_spans = rag_spans_response.json()["spans"]
                assert any(row["attrs"].get("pipeline.stage.name") == stage_name for row in rag_spans)
                assert "TELEMETRY_SENTINEL_POLICY_TEXT" not in repr(rag_spans)
                assert "annual benefit limit is INR 50000" not in repr(rag_spans)
    finally:
        if client is not None:
            client.close()
        if engine is not None:
            engine.dispose()
        try:
            import app.main as insurance_main

            insurance_main.app.dependency_overrides.clear()
        except ImportError:
            pass
        # Stop the SDK batch processor while Autopsy is still accepting spans;
        # otherwise its periodic worker can log a harmless retry after teardown.
        try:
            import autopsy_sdk

            autopsy_sdk.shutdown(timeout=10)
        except ImportError:
            pass
        server.should_exit = True
        server_thread.join(timeout=10)
        if server_thread.is_alive():
            pytest.fail("Autopsy HTTP test service did not shut down")
