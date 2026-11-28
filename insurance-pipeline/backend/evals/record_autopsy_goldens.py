"""Record deterministic Insurance Autopsy fixtures from the actual SDK spans.

Run from backend after the reviewed expected.yaml files exist. This uses only
synthetic in-memory claims and does not call an OCR, Gemini, or network service.
"""
from datetime import date, timedelta
import importlib
import json
from pathlib import Path
import sys
import tempfile

from google.protobuf.json_format import MessageToDict
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
import pytest

ROOT = Path(__file__).resolve().parents[3]
BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "tests")]


def record(name, *, fault=None, bill_date=None):
    import autopsy_sdk
    autopsy_sdk.set_pipeline("insurance-claims", "2.0.0")
    tests = importlib.import_module("test_claim_run")
    monkeypatch = pytest.MonkeyPatch()
    with tempfile.TemporaryDirectory(prefix="insurance-autopsy-golden-") as temporary:
        client, _factory, engine, claim_id = tests.setup(
            Path(temporary), monkeypatch, run_status="COMPLETED", bill_date=bill_date,
        )
        try:
            monkeypatch.setenv("FAULT_INJECTION_ENABLED", "true")
            with autopsy_sdk.testing.InMemoryCapture() as capture:
                response = client.post(
                    f"/claims/{claim_id}/process",
                    json={"config_version": "test-config-golden-v1", **({"fault": fault} if fault else {})},
                    headers={"Authorization": f"Bearer {tests.TOKEN}"},
                )
                if response.status_code != 200:
                    raise RuntimeError(f"synthetic claim run failed: {response.status_code} {response.text}")
                trace = MessageToDict(encode_spans(capture.spans), preserving_proto_field_name=False)
                result = response.json()
            def bind_execution_id(node):
                if isinstance(node, dict):
                    if node.get("key") in {"pipeline.run.id", "execution.id"}:
                        value = node.get("value")
                        if isinstance(value, dict) and "stringValue" in value:
                            value["stringValue"] = name
                    for child in node.values():
                        bind_execution_id(child)
                elif isinstance(node, list):
                    for child in node:
                        bind_execution_id(child)
            bind_execution_id(trace)
            case = ROOT / "pipeline-autopsy" / "evals" / "golden" / name
            case.mkdir(parents=True, exist_ok=True)
            (case / "trace.json").write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
            (case / "recorded_result.json").write_text(json.dumps({
                "decision": (result.get("decision") or {}).get("decision"),
                "status": result.get("status"), "fault": fault,
            }, indent=2) + "\n", encoding="utf-8")
        finally:
            client.close()
            engine.dispose()
            app = importlib.import_module("app.main").app
            app.dependency_overrides.clear()
            monkeypatch.undo()


if __name__ == "__main__":
    record("insurance_clean_rejection", bill_date=date.today() - timedelta(days=40))
    record("insurance_final_result_mismatch", fault="final_mismatch")
