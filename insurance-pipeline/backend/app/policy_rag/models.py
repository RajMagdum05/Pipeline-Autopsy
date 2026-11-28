from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Column, Date, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.types import JSON

from app.policy_rag.database import PolicyBase
from app.policy_rag.vector_type import Vector

EMBEDDING_DIMENSIONS = 384


class PolicyDocument(PolicyBase):
    __tablename__ = "policy_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "policy_id", "version", name="uq_policy_tenant_id_version"),
        Index("ix_policy_documents_lookup", "tenant_id", "policy_id", "version", "approval_status"),
    )

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    tenant_id = Column(String(128), nullable=False)
    policy_id = Column(String(128), nullable=False)
    version = Column(String(64), nullable=False)
    source_name = Column(String(255), nullable=False)
    source_sha256 = Column(String(64), nullable=False)
    source_mime_type = Column(String(128), nullable=False)
    source_blob = Column(LargeBinary)
    source_pages = Column(JSON, nullable=False, default=list)
    effective_from = Column(Date, nullable=False)
    effective_to = Column(Date)
    approval_status = Column(String(24), nullable=False)
    approved_by = Column(String(128))
    approved_at = Column(DateTime(timezone=True))
    ingestion_status = Column(String(24), nullable=False, default="PENDING_APPROVAL")
    ocr_quality = Column(Float, nullable=False)
    page_count = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class PolicyChunk(PolicyBase):
    __tablename__ = "policy_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_policy_chunk_position"),
        Index("ix_policy_chunks_filter", "tenant_id", "policy_id", "policy_version", "effective_from", "effective_to"),
    )

    id = Column(String(64), primary_key=True)
    document_id = Column(String(36), ForeignKey("policy_documents.id", ondelete="CASCADE"), nullable=False)
    tenant_id = Column(String(128), nullable=False)
    policy_id = Column(String(128), nullable=False)
    policy_version = Column(String(64), nullable=False)
    effective_from = Column(Date, nullable=False)
    effective_to = Column(Date)
    source_name = Column(String(255), nullable=False)
    source_sha256 = Column(String(64), nullable=False)
    page_number = Column(Integer, nullable=False)
    clause_id = Column(String(128), nullable=False)
    chunk_index = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    embedding = Column(Vector(EMBEDDING_DIMENSIONS), nullable=False)
    embedding_model = Column(String(128), nullable=False)
    metadata_json = Column("metadata", JSON, nullable=False, default=dict)
