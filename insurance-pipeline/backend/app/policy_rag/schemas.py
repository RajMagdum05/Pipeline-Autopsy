from datetime import date
from pydantic import BaseModel, ConfigDict, Field, field_validator


class PolicyTextPage(BaseModel):
    page_number: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=100_000)


class PolicyIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=1, max_length=128)
    policy_id: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=64)
    source_name: str = Field(min_length=1, max_length=255)
    effective_from: date
    effective_to: date | None = None
    approval_status: str = "pending"
    approved_by: str | None = Field(default=None, max_length=128)
    pages: list[PolicyTextPage] = Field(min_length=1, max_length=2000)

    @field_validator("approval_status")
    @classmethod
    def approval_value(cls, value):
        if value not in {"pending", "approved"}:
            raise ValueError("approval_status must be pending or approved")
        return value


class PolicyIngestResponse(BaseModel):
    document_id: str
    tenant_id: str
    policy_id: str
    version: str
    approval_status: str
    page_count: int
    chunk_count: int
    ocr_quality: float
    source_sha256: str
    embedding_model: str


class PolicyApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved_by: str = Field(min_length=1, max_length=128)


class PolicySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=1, max_length=128)
    policy_id: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=64)
    effective_on: date
    query: str = Field(min_length=3, max_length=1000)
    limit: int = Field(default=5, ge=1, le=20)


class PolicyCitation(BaseModel):
    citation_id: str
    policy_id: str
    version: str
    source_name: str
    source_sha256: str
    page_number: int
    clause_id: str
    quote: str
    score: float


class PolicySearchResponse(BaseModel):
    tenant_id: str
    policy_id: str
    version: str
    effective_on: date
    embedding_model: str
    citations: list[PolicyCitation]
    analysis: dict
    abstained: bool
