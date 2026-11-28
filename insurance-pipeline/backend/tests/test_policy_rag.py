"""Policy knowledge isolation, indexing, version filters, citations, and safety rails."""
from datetime import date
import json
import os

import fitz
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Keep module-level app initialization independent from developer .env files.
# The fixture below still creates a fresh isolated DB for each test.
os.environ.setdefault("POLICY_DATABASE_URL", "sqlite:///./policy_test_default.db")
from app.main import app
from app.policy_rag.analysis import GuardrailRejected, analyze_policy, validate_analysis
from app.policy_rag.database import PolicyBase, claims_engine, get_policy_db, init_policy_db
from app.policy_rag.models import PolicyDocument
from app.policy_rag.service import PolicyRagError, approve_policy, ingest_pages, retrieve


@pytest.fixture
def policy_store(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'policy-only.db').as_posix()}")
    init_policy_db(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield factory
    engine.dispose()


def _ingest(db, *, tenant="tenant-a", policy="health-basic", version="v1", status="approved",
            start=date(2024, 1, 1), end=date(2024, 12, 31), pages=None, approved_by="reviewer",
            page_quality=None):
    return ingest_pages(
        db, tenant_id=tenant, policy_id=policy, version=version, source_name=f"{tenant}-{version}.pdf",
        effective_from=start, effective_to=end, approval_status=status, approved_by=approved_by,
        pages=pages or [(1, "2.1 Coverage limit\nThe annual inpatient benefit limit is INR 50000 per insured person."),
                        (2, "3.4 Cosmetic exclusion\nCosmetic surgery is excluded unless medically necessary after an accident.")],
        page_quality=page_quality,
    )


def test_tenant_version_effective_date_and_approval_are_mandatory(policy_store):
    with policy_store() as db:
        _ingest(db)
        _ingest(db, version="v2", start=date(2025, 1, 1), end=None,
                pages=[(1, "2.1 Coverage limit\nThe annual inpatient benefit limit is INR 75000 per insured person.")])
        _ingest(db, tenant="tenant-b", version="v1", pages=[(1, "8.2 Adventure sports\nAvalanche rescue injuries are covered by this optional extension.")])
        pending_doc = _ingest(db, version="pending-v3", status="pending", start=date(2024, 1, 1), end=None)
        assert pending_doc["chunk_count"] == 0
        assert pending_doc["embedding_model"] == "pending-approval"

        hits, _ = retrieve(db, tenant_id="tenant-a", policy_id="health-basic", version="v1",
                           effective_on=date(2024, 7, 1), query="annual inpatient benefit limit", limit=5)
        assert hits and hits[0]["clause_id"] == "2.1"
        assert hits[0]["page_number"] == 1 and len(hits[0]["source_sha256"]) == 64

        future, _ = retrieve(db, tenant_id="tenant-a", policy_id="health-basic", version="v1",
                             effective_on=date(2025, 2, 1), query="annual inpatient benefit limit", limit=5)
        assert future == []
        tenant_leak, _ = retrieve(db, tenant_id="tenant-a", policy_id="health-basic", version="v1",
                                  effective_on=date(2024, 7, 1), query="avalanche rescue injuries", limit=5)
        assert tenant_leak == []
        pending, _ = retrieve(db, tenant_id="tenant-a", policy_id="health-basic", version="pending-v3",
                              effective_on=date(2024, 7, 1), query="annual inpatient benefit limit", limit=5)
        assert pending == []
        approved = approve_policy(db, tenant_id="tenant-a", policy_id="health-basic",
                                  version="pending-v3", approved_by="owner-approved-test")
        assert approved["chunk_count"] == 2
        now_eligible, _ = retrieve(db, tenant_id="tenant-a", policy_id="health-basic", version="pending-v3",
                                   effective_on=date(2024, 7, 1), query="annual inpatient benefit limit", limit=5)
        assert now_eligible


def test_immutable_policy_version_and_ocr_quality_gate(policy_store):
    with policy_store() as db:
        _ingest(db)
        with pytest.raises(PolicyRagError, match="immutable"):
            _ingest(db, pages=[(1, "2.1 Different coverage\nThe annual benefit limit changed to INR 90000 for this version.")])
        with pytest.raises(PolicyRagError, match="coverage gate"):
            _ingest(db, version="bad-ocr", pages=[(1, "unreadable")])
        with pytest.raises(PolicyRagError, match="quality gate"):
            _ingest(db, version="low-confidence", page_quality=[0.2, 0.3])
        with pytest.raises(PolicyRagError, match="approved_by"):
            _ingest(db, version="no-review", approved_by=None)


def test_policy_database_must_never_be_the_claim_database():
    with pytest.raises(RuntimeError, match="isolated"):
        init_policy_db(claims_engine)


def test_revoke_and_version_model_are_enforced(policy_store, monkeypatch):
    from app.policy_rag.models import PolicyDocument
    with policy_store() as db:
        indexed = _ingest(db)
        assert indexed["embedding_model"] == "hashing-bow-v1-384"
        indexed["document"].approval_status = "revoked"
        db.commit()
        hits, _ = retrieve(db, tenant_id="tenant-a", policy_id="health-basic", version="v1",
                           effective_on=date(2024, 7, 1), query="annual inpatient benefit limit", limit=5)
        assert hits == []


def test_analysis_requires_existing_exact_citations_and_no_decision_fields():
    citations = [{"citation_id": "c1", "quote": "The annual benefit limit is INR 50000."}]
    valid = {"summary": "Policy passages are quoted for human review and do not determine a claim outcome.", "abstained": False,
             "statements": [{"text": "The annual benefit limit is INR 50000.",
                             "quote": "The annual benefit limit is INR 50000.", "citation_ids": ["c1"]}]}
    assert validate_analysis(valid, citations) == valid
    bad_quote = json.loads(json.dumps(valid))
    bad_quote["statements"][0]["quote"] = "The limit is INR 90000."
    with pytest.raises(GuardrailRejected, match="quote"):
        validate_analysis(bad_quote, citations)
    fake_decision = json.loads(json.dumps(valid))
    fake_decision["decision"] = "APPROVED"
    with pytest.raises(GuardrailRejected, match="decision"):
        validate_analysis(fake_decision, citations)
    unknown = json.loads(json.dumps(valid))
    unknown["statements"][0]["citation_ids"] = ["foreign-id"]
    with pytest.raises(GuardrailRejected, match="outside"):
        validate_analysis(unknown, citations)
    unsupported_summary = json.loads(json.dumps(valid))
    unsupported_summary["summary"] = "The contract guarantees reimbursement for every treatment."
    with pytest.raises(GuardrailRejected, match="summary"):
        validate_analysis(unsupported_summary, citations)


def test_model_decision_attempt_falls_back_to_extractive_evidence():
    class FakeMaliciousModel:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                class Response:
                    text = json.dumps({"summary": "approved", "abstained": False, "statements": [], "decision": "APPROVED"})
                return Response()

    citation = {"citation_id": "c1", "quote": "2.1 Coverage. Annual inpatient services are covered.",
                "page_number": 1, "clause_id": "2.1"}
    result = analyze_policy("coverage", [citation], client=FakeMaliciousModel())
    assert result.source == "extractive_fallback"
    assert "decision" not in result.value
    assert result.value["statements"][0]["citation_ids"] == ["c1"]


def test_model_provider_failure_falls_back_to_exact_source_quotes():
    class OfflineModel:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                raise TimeoutError("provider timeout")

    citation = {"citation_id": "c1", "quote": "2.1 Coverage. Annual inpatient services are covered.",
                "page_number": 1, "clause_id": "2.1"}
    result = analyze_policy("coverage", [citation], client=OfflineModel())
    assert result.source == "extractive_fallback"
    assert result.value["statements"][0]["quote"] == citation["quote"]
    assert not ({"decision", "claim_status", "payable_amount"} & result.value.keys())


def test_api_authorization_pdf_ingestion_retrieval_and_pii_filter(policy_store, monkeypatch):
    monkeypatch.setenv("POLICY_RAG_API_KEY", "synthetic-test-key")
    monkeypatch.setenv("POLICY_RAG_ADMIN_API_KEY", "synthetic-admin-key")
    monkeypatch.setattr("app.main.init_db", lambda: None)
    monkeypatch.setattr("app.main.init_policy_db", lambda: None)
    def override_db():
        with policy_store() as db:
            yield db
    app.dependency_overrides[get_policy_db] = override_db
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "2.1 Coverage limit. The annual inpatient benefit limit is INR 50000 per person.")
    content = pdf.tobytes()
    pdf.close()
    try:
        with TestClient(app) as client:
            missing = client.post("/v1/policy-rag/search", json={
                "tenant_id": "tenant-a", "policy_id": "health-basic", "version": "v1",
                "effective_on": "2024-08-01", "query": "annual inpatient limit",
            })
            assert missing.status_code == 401
            admin_headers = {"X-Policy-Api-Key": "synthetic-admin-key"}
            read_key_upload = client.post("/v1/policy-rag/policies/upload", headers={"X-Policy-Api-Key": "synthetic-test-key"},
                data={"tenant_id": "tenant-a", "policy_id": "wrong-key", "version": "v1",
                      "effective_from": "2024-01-01"},
                files={"file": ("policy.pdf", content, "application/pdf")})
            assert read_key_upload.status_code == 401
            uploaded = client.post("/v1/policy-rag/policies/upload", headers=admin_headers,
                data={"tenant_id": "tenant-a", "policy_id": "health-basic", "version": "v1",
                      "effective_from": "2024-01-01", "approval_status": "pending"},
                files={"file": ("policy.pdf", content, "application/pdf")})
            assert uploaded.status_code == 201, uploaded.text
            assert uploaded.json()["approval_status"] == "pending"
            assert uploaded.json()["chunk_count"] == 0
            with policy_store() as db:
                source = db.query(PolicyDocument).one()
                assert source.source_blob == content
                assert source.source_mime_type == "application/pdf"
                assert len(source.source_sha256) == 64
            withheld = client.post("/v1/policy-rag/search", headers={"X-Policy-Api-Key": "synthetic-test-key"}, json={
                "tenant_id": "tenant-a", "policy_id": "health-basic", "version": "v1",
                "effective_on": "2024-08-01", "query": "annual inpatient benefit limit",
            })
            assert withheld.status_code == 200 and withheld.json()["citations"] == []
            approved = client.put("/v1/policy-rag/policies/tenant-a/health-basic/v1/approval",
                headers=admin_headers, json={"approved_by": "owner"})
            assert approved.status_code == 200, approved.text
            assert approved.json()["chunk_count"] >= 1
            result = client.post("/v1/policy-rag/search", headers={"X-Policy-Api-Key": "synthetic-test-key"}, json={
                "tenant_id": "tenant-a", "policy_id": "health-basic", "version": "v1",
                "effective_on": "2024-08-01", "query": "annual inpatient benefit limit",
            })
            assert result.status_code == 200, result.text
            body = result.json()
            assert body["citations"][0]["page_number"] == 1
            assert body["citations"][0]["clause_id"] == "2.1"
            assert body["citations"][0]["source_sha256"] == uploaded.json()["source_sha256"]
            assert body["analysis"]["statements"][0]["citation_ids"] == [body["citations"][0]["citation_id"]]
            admin_cannot_search = client.post("/v1/policy-rag/search", headers=admin_headers, json={
                "tenant_id": "tenant-a", "policy_id": "health-basic", "version": "v1",
                "effective_on": "2024-08-01", "query": "annual inpatient benefit limit",
            })
            assert admin_cannot_search.status_code == 401
            pii = client.post("/v1/policy-rag/search", headers={"X-Policy-Api-Key": "synthetic-test-key"}, json={
                "tenant_id": "tenant-a", "policy_id": "health-basic", "version": "v1",
                "effective_on": "2024-08-01", "query": "Coverage for jane@example.com?",
            })
            assert pii.status_code == 422
            revoked = client.post("/v1/policy-rag/policies/tenant-a/health-basic/v1/revoke", headers=admin_headers)
            assert revoked.status_code == 204
            after_revoke = client.post("/v1/policy-rag/search", headers={"X-Policy-Api-Key": "synthetic-test-key"}, json={
                "tenant_id": "tenant-a", "policy_id": "health-basic", "version": "v1",
                "effective_on": "2024-08-01", "query": "annual inpatient benefit limit",
            })
            assert after_revoke.status_code == 200 and after_revoke.json()["citations"] == []
            bad_pdf = client.post("/v1/policy-rag/policies/upload", headers=admin_headers,
                data={"tenant_id": "tenant-a", "policy_id": "other", "version": "v1",
                      "effective_from": "2024-01-01", "approval_status": "approved", "approved_by": "owner"},
                files={"file": ("fake.pdf", b"not a pdf", "application/pdf")})
            assert bad_pdf.status_code == 415
            monkeypatch.setenv("POLICY_EMBEDDING_PROVIDER", "gemini")
            monkeypatch.delenv("GEMINI_API_KEY", raising=False)
            monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
            offline = client.post("/v1/policy-rag/search", headers={"X-Policy-Api-Key": "synthetic-test-key"}, json={
                "tenant_id": "tenant-a", "policy_id": "health-basic", "version": "v1",
                "effective_on": "2024-08-01", "query": "annual inpatient limit",
            })
            assert offline.status_code == 503
    finally:
        app.dependency_overrides.clear()


def test_synthetic_rag_evaluation_dataset_is_owner_approved_and_green():
    from evals.policy_rag.run import evaluate
    result = evaluate()
    assert result["owner_approved"] is True
    assert result["sample_count"] == 5
    assert result["passed"] == 5
    assert result["citation_correctness"] == 1.0
    assert result["abstention_correctness"] == 1.0
