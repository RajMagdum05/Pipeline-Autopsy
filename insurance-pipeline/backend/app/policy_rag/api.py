"""Authenticated policy administration and tenant/version-filtered retrieval APIs."""
from datetime import date
import hashlib
import hmac
import os
import re

import fitz
import autopsy_sdk as autopsy
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.policy_rag.analysis import analyze_policy
from app.policy_rag.database import get_policy_db
from app.policy_rag.models import PolicyChunk, PolicyDocument
from app.policy_rag.schemas import PolicyApprovalRequest, PolicyIngestRequest, PolicyIngestResponse, PolicySearchRequest, PolicySearchResponse
from app.policy_rag.service import PolicyRagError, approve_policy, ingest_pages, retrieve

router = APIRouter(prefix="/v1/policy-rag", tags=["policy knowledge"])
MAX_POLICY_BYTES = 20 * 1024 * 1024
PII_PATTERNS = (
    re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I),
    re.compile(r"\b(?:\+?\d[\d ()-]{8,}\d)\b"),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
)


def _authorize(value: str | None, *, admin=False):
    configured = os.getenv("POLICY_RAG_ADMIN_API_KEY" if admin else "POLICY_RAG_API_KEY", "").strip()
    if not configured:
        raise HTTPException(status_code=503, detail="Policy RAG API key is not configured")
    if not value or not hmac.compare_digest(value, configured):
        raise HTTPException(status_code=401, detail="Invalid policy API key")


def _extract_pdf(content: bytes):
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Only PDF policy documents are accepted")
    try:
        pdf = fitz.open(stream=content, filetype="pdf")
        pages = []
        quality = []
        for page_number, page in enumerate(pdf, 1):
            text_content = page.get_text("text").strip()
            score = 1.0 if len(text_content) >= 24 else 0.0
            if len(text_content) < 24:
                try:
                    import pytesseract
                    from pytesseract import Output
                    from PIL import Image
                    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                    image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    data = pytesseract.image_to_data(image, output_type=Output.DICT)
                    text_content = " ".join(item for item in data["text"] if item.strip()).strip()
                    confidence = [float(item) for item in data["conf"] if str(item).strip() not in {"", "-1"}]
                    score = (sum(confidence) / len(confidence) / 100) if confidence else 0.0
                except Exception:
                    pass
            pages.append((page_number, text_content))
            quality.append(score)
        return pages, quality
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Policy PDF could not be parsed") from exc


def _response(result):
    document = result["document"]
    return PolicyIngestResponse(
        document_id=document.id, tenant_id=document.tenant_id, policy_id=document.policy_id,
        version=document.version, approval_status=document.approval_status,
        page_count=document.page_count, chunk_count=result["chunk_count"],
        ocr_quality=document.ocr_quality, source_sha256=document.source_sha256,
        embedding_model=result["embedding_model"],
    )


def _ingest_traced(db, **kwargs):
    with autopsy.run(trigger="api", pipeline_name="insurance-policy-ingestion", pipeline_version="1.0.0") as run:
        with autopsy.stage("policy_ingestion") as stage:
            result = ingest_pages(db, **kwargs)
            stage.set_attribute("pipeline.policy_rag.page_count", result["document"].page_count)
            stage.set_attribute("pipeline.policy_rag.chunk_count", result["chunk_count"])
            stage.set_attribute("pipeline.policy_rag.embedding_model", result["embedding_model"])
            stage.record_artifact("policy_index_metadata", {
                "page_count": result["document"].page_count,
                "chunk_count": result["chunk_count"],
                "embedding_model": result["embedding_model"],
                "approval_status": result["document"].approval_status,
            })
            stage.check("policy.ingestion.quality", kind="threshold", result="pass",
                        action="continued", observed="quality_gate_passed", expected="minimum_quality")
        run.set_outcome("success")
        return result


@router.post("/policies", response_model=PolicyIngestResponse, status_code=201)
def ingest_policy(request: PolicyIngestRequest, x_policy_api_key: str | None = Header(default=None),
                  db: Session = Depends(get_policy_db)):
    _authorize(x_policy_api_key, admin=True)
    try:
        result = _ingest_traced(
            db, tenant_id=request.tenant_id, policy_id=request.policy_id, version=request.version,
            source_name=request.source_name, effective_from=request.effective_from,
            effective_to=request.effective_to, approval_status=request.approval_status,
            approved_by=request.approved_by, pages=[(page.page_number, page.text) for page in request.pages],
            source_mime_type="application/json",
        )
    except PolicyRagError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _response(result)


@router.post("/policies/upload", response_model=PolicyIngestResponse, status_code=201)
async def upload_policy(
    tenant_id: str = Form(...), policy_id: str = Form(...), version: str = Form(...),
    effective_from: date = Form(...), effective_to: date | None = Form(default=None),
    approval_status: str = Form(default="pending"), approved_by: str | None = Form(default=None),
    file: UploadFile = File(...), x_policy_api_key: str | None = Header(default=None),
    db: Session = Depends(get_policy_db),
):
    _authorize(x_policy_api_key, admin=True)
    content = await file.read(MAX_POLICY_BYTES + 1)
    if len(content) > MAX_POLICY_BYTES:
        raise HTTPException(status_code=413, detail="Policy upload exceeds 20 MiB")
    pages, quality = _extract_pdf(content)
    try:
        result = _ingest_traced(
            db, tenant_id=tenant_id, policy_id=policy_id, version=version,
            source_name=(file.filename or "policy.pdf")[:255], effective_from=effective_from,
            effective_to=effective_to, approval_status=approval_status, approved_by=approved_by,
            pages=pages, source_sha256=hashlib.sha256(content).hexdigest(), page_quality=quality,
            source_blob=content, source_mime_type="application/pdf",
        )
    except PolicyRagError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _response(result)


@router.put("/policies/{tenant_id}/{policy_id}/{version}/approval", response_model=PolicyIngestResponse)
def approve_policy_endpoint(tenant_id: str, policy_id: str, version: str, request: PolicyApprovalRequest,
                            x_policy_api_key: str | None = Header(default=None),
                            db: Session = Depends(get_policy_db)):
    _authorize(x_policy_api_key, admin=True)
    try:
        with autopsy.run(trigger="api", pipeline_name="insurance-policy-ingestion", pipeline_version="1.0.0") as run:
            with autopsy.stage("policy_ingestion") as stage:
                result = approve_policy(db, tenant_id=tenant_id, policy_id=policy_id,
                                        version=version, approved_by=request.approved_by)
                stage.set_attribute("pipeline.policy_rag.page_count", result["document"].page_count)
                stage.set_attribute("pipeline.policy_rag.chunk_count", result["chunk_count"])
                stage.set_attribute("pipeline.policy_rag.embedding_model", result["embedding_model"])
                stage.record_artifact("policy_index_metadata", {
                    "page_count": result["document"].page_count,
                    "chunk_count": result["chunk_count"], "embedding_model": result["embedding_model"],
                    "approval_status": "approved",
                })
                stage.check("policy.ingestion.approved", kind="safety", result="pass",
                            action="continued", observed="owner_approved", expected="approved")
            run.set_outcome("success")
        return _response(result)
    except PolicyRagError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/search", response_model=PolicySearchResponse)
def search_policy(request: PolicySearchRequest, x_policy_api_key: str | None = Header(default=None),
                  db: Session = Depends(get_policy_db)):
    _authorize(x_policy_api_key)
    if any(pattern.search(request.query) for pattern in PII_PATTERNS):
        raise HTTPException(status_code=422, detail="Search questions must not contain personal identifiers")
    try:
        with autopsy.run(trigger="api", pipeline_name="insurance-policy-rag-search", pipeline_version="1.0.0") as run:
            with autopsy.stage("policy_retrieval") as stage:
                citations, model_id = retrieve(
                    db, tenant_id=request.tenant_id, policy_id=request.policy_id,
                    version=request.version, effective_on=request.effective_on,
                    query=request.query, limit=request.limit,
                )
                analysis = analyze_policy(request.query, citations)
                stage.set_attribute("pipeline.policy_rag.result_count", len(citations))
                stage.set_attribute("pipeline.policy_rag.embedding_model", model_id)
                stage.record_artifact("policy_citation_metadata", {
                    "citation_ids": [row["citation_id"] for row in citations],
                    "pages": [row["page_number"] for row in citations],
                    "clauses": [row["clause_id"] for row in citations],
                    "abstained": analysis.abstained,
                })
                stage.check("policy.citations.validated", kind="grounding",
                            result="pass" if citations and not analysis.abstained else "warn",
                            action="continued" if citations else "review",
                            observed="validated_citations" if citations else "no_eligible_evidence",
                            expected="approved_effective_policy_evidence")
            run.set_outcome("success")
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Policy embedding provider is unavailable or misconfigured") from exc
    return PolicySearchResponse(
        tenant_id=request.tenant_id, policy_id=request.policy_id, version=request.version,
        effective_on=request.effective_on, embedding_model=model_id,
        citations=citations, analysis=analysis.value, abstained=analysis.abstained,
    )


@router.post("/policies/{tenant_id}/{policy_id}/{version}/revoke", status_code=204)
def revoke_policy(tenant_id: str, policy_id: str, version: str,
                  x_policy_api_key: str | None = Header(default=None),
                  db: Session = Depends(get_policy_db)):
    _authorize(x_policy_api_key, admin=True)
    row = db.execute(select(PolicyDocument).where(
        PolicyDocument.tenant_id == tenant_id, PolicyDocument.policy_id == policy_id,
        PolicyDocument.version == version,
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Policy version not found")
    with autopsy.run(trigger="api", pipeline_name="insurance-policy-ingestion", pipeline_version="1.0.0") as run:
        with autopsy.stage("policy_ingestion") as stage:
            row.approval_status = "revoked"
            row.approved_by = None
            row.approved_at = None
            row.ingestion_status = "REVOKED"
            db.commit()
            count = db.query(PolicyChunk).filter_by(document_id=row.id).count()
            stage.set_attribute("pipeline.policy_rag.revoked", True)
            stage.set_attribute("pipeline.policy_rag.chunk_count", count)
            stage.record_artifact("policy_index_metadata", {"approval_status": "revoked", "chunk_count": count})
            stage.check("policy.version.revoked", kind="safety", result="pass",
                        action="continued", observed="retrieval_disabled", expected="revoked")
        run.set_outcome("success")
    return None
