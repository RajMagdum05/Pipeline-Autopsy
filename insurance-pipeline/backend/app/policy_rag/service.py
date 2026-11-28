"""Policy-only ingestion and filtered hybrid retrieval."""
from datetime import date, datetime, timezone
import hashlib
import math
import re
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.policy_rag.chunking import make_chunks
from app.policy_rag.embeddings import embed_texts
from app.policy_rag.models import PolicyChunk, PolicyDocument

MIN_PAGE_CHARS = 24
MIN_PAGE_COVERAGE = 0.80
LEXICAL_RE = re.compile(r"[\w]+", re.UNICODE)
STOPWORDS = {"the", "a", "an", "and", "or", "of", "in", "to", "for", "is", "are", "on", "with", "by", "from", "what", "when", "does", "this", "that"}
MIN_VECTOR_RELEVANCE = 0.28


class PolicyRagError(ValueError):
    pass


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _tokens(value: str) -> set[str]:
    return {token.casefold() for token in LEXICAL_RE.findall(value) if len(token) > 1 and token.casefold() not in STOPWORDS}


def _cosine(left, right):
    if not left or not right or len(left) != len(right):
        return 0.0
    return sum(float(a) * float(b) for a, b in zip(left, right))


def ingest_pages(db: Session, *, tenant_id: str, policy_id: str, version: str, source_name: str,
                 effective_from: date, effective_to: date | None, approval_status: str,
                 approved_by: str | None, pages: list[tuple[int, str]],
                 source_sha256: str | None = None, page_quality: list[float] | None = None,
                 source_blob: bytes | None = None, source_mime_type: str = "application/json") -> dict:
    """Store source versions; only approved documents are embedded and indexed."""
    if not tenant_id.strip() or not policy_id.strip() or not version.strip():
        raise PolicyRagError("tenant_id, policy_id, and version are required")
    if effective_to and effective_to < effective_from:
        raise PolicyRagError("effective_to must not precede effective_from")
    if approval_status not in {"pending", "approved"}:
        raise PolicyRagError("invalid approval status")
    if approval_status == "approved" and not (approved_by and approved_by.strip()):
        raise PolicyRagError("approved policy requires approved_by")
    if not pages or any(not text.strip() for _, text in pages):
        raise PolicyRagError("policy pages must contain extracted text")
    pages = sorted(pages, key=lambda item: item[0])
    if len({number for number, _ in pages}) != len(pages) or any(number < 1 for number, _ in pages):
        raise PolicyRagError("page numbers must be unique positive integers")
    coverage = sum(len(content.strip()) >= MIN_PAGE_CHARS for _, content in pages) / len(pages)
    if coverage < MIN_PAGE_COVERAGE:
        raise PolicyRagError(f"OCR/text coverage gate failed ({coverage:.0%} pages have usable text)")
    if page_quality is not None and len(page_quality) != len(pages):
        raise PolicyRagError("page quality scores must align with extracted pages")
    quality = (sum(page_quality) / len(page_quality)) if page_quality else coverage
    if any(not 0 <= score <= 1 for score in (page_quality or [])) or quality < 0.60:
        raise PolicyRagError(f"OCR quality gate failed ({quality:.0%}; minimum 60%)")
    source_text = "\n".join(f"--- page {number} ---\n{content.strip()}" for number, content in pages)
    source_hash = source_sha256 or _sha(source_text.encode("utf-8"))
    if not re.fullmatch(r"[a-fA-F0-9]{64}", source_hash):
        raise PolicyRagError("source_sha256 must be a SHA-256 hex digest")
    source_hash = source_hash.lower()
    existing = db.execute(select(PolicyDocument).where(
        PolicyDocument.tenant_id == tenant_id, PolicyDocument.policy_id == policy_id,
        PolicyDocument.version == version,
    )).scalar_one_or_none()
    if existing:
        if existing.source_sha256 != source_hash:
            raise PolicyRagError("policy version is immutable; ingest changed content under a new version")
        if existing.approval_status != approval_status:
            if existing.approval_status == "revoked":
                raise PolicyRagError("revoked policy versions are immutable; create a new version")
            if existing.approval_status == "approved" and approval_status != "approved":
                raise PolicyRagError("approved policy versions cannot be downgraded; revoke them instead")
            existing.approval_status = approval_status
            existing.approved_by = approved_by if approval_status == "approved" else None
            existing.approved_at = datetime.now(timezone.utc) if approval_status == "approved" else None
            if approval_status == "approved" and existing.ingestion_status != "INDEXED":
                _index_document(db, existing, pages)
            else:
                db.commit()
        return {"document": existing, "chunk_count": db.query(PolicyChunk).filter_by(document_id=existing.id).count(),
                "embedding_model": _first_embedding_model(db, existing.id) or
                (embedding_model_id() if existing.ingestion_status == "INDEXED" else "pending-approval")}

    document_id = str(uuid4())
    document = PolicyDocument(
        id=document_id, tenant_id=tenant_id, policy_id=policy_id, version=version,
        source_name=source_name, source_sha256=source_hash, source_mime_type=source_mime_type,
        source_blob=source_blob, source_pages=[{"page_number": number, "text": content} for number, content in pages],
        effective_from=effective_from,
        effective_to=effective_to, approval_status=approval_status,
        approved_by=approved_by if approval_status == "approved" else None,
        approved_at=datetime.now(timezone.utc) if approval_status == "approved" else None,
        ingestion_status="PENDING_APPROVAL", ocr_quality=quality, page_count=len(pages),
    )
    db.add(document)
    if approval_status == "approved":
        _index_document(db, document, pages)
    else:
        db.flush()
        db.commit()
    return {"document": document, "chunk_count": db.query(PolicyChunk).filter_by(document_id=document_id).count(),
            "embedding_model": _first_embedding_model(db, document_id) or "pending-approval"}


def _index_document(db: Session, document: PolicyDocument, pages: list[tuple[int, str]]):
    chunk_rows = make_chunks(pages)
    if not chunk_rows:
        raise PolicyRagError("no policy clauses were extracted")
    vectors, model_id = embed_texts([row["content"] for row in chunk_rows], task="document")
    for global_index, (row, vector) in enumerate(zip(chunk_rows, vectors)):
        chunk_id = hashlib.sha256(
            f"{document.tenant_id}\0{document.policy_id}\0{document.version}\0{document.source_sha256}\0{row['page_number']}\0{row['clause_id']}\0{global_index}".encode()
        ).hexdigest()
        db.add(PolicyChunk(
            id=chunk_id, document_id=document.id, tenant_id=document.tenant_id, policy_id=document.policy_id,
            policy_version=document.version, effective_from=document.effective_from, effective_to=document.effective_to,
            source_name=document.source_name, source_sha256=document.source_sha256,
            page_number=row["page_number"], clause_id=row["clause_id"], chunk_index=global_index,
            content=row["content"], embedding=vector, embedding_model=model_id,
            metadata_json={"source_page": row["page_number"], "clause_id": row["clause_id"],
                           "embedding_model": model_id},
        ))
    document.ingestion_status = "INDEXED"
    db.commit()
    return model_id


def approve_policy(db: Session, *, tenant_id: str, policy_id: str, version: str, approved_by: str) -> dict:
    document = db.execute(select(PolicyDocument).where(
        PolicyDocument.tenant_id == tenant_id, PolicyDocument.policy_id == policy_id,
        PolicyDocument.version == version,
    )).scalar_one_or_none()
    if document is None:
        raise PolicyRagError("policy version not found")
    if document.approval_status == "revoked":
        raise PolicyRagError("revoked policy versions are immutable; create a new version")
    if not approved_by.strip():
        raise PolicyRagError("approval requires an approver identity")
    document.approval_status = "approved"
    document.approved_by = approved_by.strip()
    document.approved_at = datetime.now(timezone.utc)
    pages = [(row["page_number"], row["text"]) for row in document.source_pages]
    model_id = _index_document(db, document, pages) if document.ingestion_status != "INDEXED" else _first_embedding_model(db, document.id)
    if document.ingestion_status == "INDEXED" and db.is_modified(document, include_collections=False):
        db.commit()
    return {"document": document, "chunk_count": db.query(PolicyChunk).filter_by(document_id=document.id).count(),
            "embedding_model": model_id or "unknown"}


def embedding_model_id():
    from app.policy_rag.embeddings import embedding_model_id as get_model_id
    return get_model_id()


def _first_embedding_model(db, document_id):
    row = db.execute(select(PolicyChunk.embedding_model).where(PolicyChunk.document_id == document_id).limit(1)).first()
    return row[0] if row else None


def _serialize_chunk(row, score):
    return {
        "citation_id": row["id"], "policy_id": row["policy_id"], "version": row["policy_version"],
        "source_name": row["source_name"], "source_sha256": row["source_sha256"],
        "page_number": row["page_number"], "clause_id": row["clause_id"],
        "quote": row["content"], "score": round(float(score), 6),
    }


def retrieve(db: Session, *, tenant_id: str, policy_id: str, version: str,
             effective_on: date, query: str, limit: int = 5) -> tuple[list[dict], str]:
    """Fuse pgvector cosine candidates and FTS candidates after mandatory filters."""
    query_vectors, model_id = embed_texts([query], task="query")
    vector = query_vectors[0]
    if db.bind.dialect.name == "postgresql":
        params = {"tenant": tenant_id, "policy": policy_id, "version": version,
                  "effective": effective_on, "model": model_id,
                  "embedding": "[" + ",".join(format(float(v), ".9g") for v in vector) + "]", "limit": limit * 4}
        base = """ FROM policy_chunks c JOIN policy_documents d ON d.id=c.document_id
            WHERE c.tenant_id=:tenant AND c.policy_id=:policy AND c.policy_version=:version
              AND c.effective_from <= :effective AND (c.effective_to IS NULL OR c.effective_to >= :effective)
              AND c.embedding_model=:model AND d.approval_status='approved' AND d.ingestion_status='INDEXED' """
        vector_rows = db.execute(text(
            "SELECT c.id,c.policy_id,c.policy_version,c.source_name,c.source_sha256,c.page_number,c.clause_id,c.content, "
            "(1-(c.embedding <=> CAST(:embedding AS vector))) AS relevance " + base +
            " ORDER BY c.embedding <=> CAST(:embedding AS vector) LIMIT :limit"), params).mappings().all()
        lexical_params = dict(params, query=query)
        lexical_rows = db.execute(text(
            "SELECT c.id,c.policy_id,c.policy_version,c.source_name,c.source_sha256,c.page_number,c.clause_id,c.content, "
            "ts_rank_cd(to_tsvector('english',c.content),plainto_tsquery('english',:query)) AS relevance " + base +
            " AND to_tsvector('english',c.content) @@ plainto_tsquery('english',:query) "
            "ORDER BY relevance DESC LIMIT :limit"), lexical_params).mappings().all()
        candidates = _rrf(
            [row for row in vector_rows if float(row["relevance"] or 0) >= MIN_VECTOR_RELEVANCE],
            [row for row in lexical_rows if float(row["relevance"] or 0) > 0], limit,
        )
    else:
        query_rows = db.execute(
            select(PolicyChunk).join(PolicyDocument, PolicyChunk.document_id == PolicyDocument.id).where(
                PolicyChunk.tenant_id == tenant_id, PolicyChunk.policy_id == policy_id,
                PolicyChunk.policy_version == version, PolicyChunk.effective_from <= effective_on,
                (PolicyChunk.effective_to.is_(None) | (PolicyChunk.effective_to >= effective_on)),
                PolicyChunk.embedding_model == model_id, PolicyDocument.approval_status == "approved",
                PolicyDocument.ingestion_status == "INDEXED",
            )
        ).scalars().all()
        qtokens = _tokens(query)
        semantic = sorted(query_rows, key=lambda row: _cosine(vector, row.embedding), reverse=True)
        lexical = sorted(query_rows, key=lambda row: len(qtokens & _tokens(row.content)), reverse=True)
        candidates = _rrf(
            [_model_row(row, _cosine(vector, row.embedding)) for row in semantic
             if _cosine(vector, row.embedding) >= MIN_VECTOR_RELEVANCE],
            [_model_row(row, len(qtokens & _tokens(row.content))) for row in lexical
             if qtokens & _tokens(row.content)], limit,
        )
    return candidates, model_id


def _model_row(row, relevance):
    return {"id": row.id, "policy_id": row.policy_id, "policy_version": row.policy_version,
            "source_name": row.source_name, "source_sha256": row.source_sha256,
            "page_number": row.page_number, "clause_id": row.clause_id,
            "content": row.content, "relevance": relevance}


def _rrf(vector_rows, lexical_rows, limit):
    fused = {}
    for weight, rows in ((0.60, vector_rows), (0.40, lexical_rows)):
        for rank, row in enumerate(rows, 1):
            key = row["id"]
            if key not in fused:
                fused[key] = {"row": dict(row), "score": 0.0}
            fused[key]["score"] += weight / (60 + rank)
    ordered = sorted(fused.values(), key=lambda item: item["score"], reverse=True)[:limit]
    return [_serialize_chunk(item["row"], item["score"]) for item in ordered]
