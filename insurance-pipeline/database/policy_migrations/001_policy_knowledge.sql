CREATE TABLE IF NOT EXISTS policy_documents (
  id VARCHAR(36) PRIMARY KEY,
  tenant_id VARCHAR(128) NOT NULL,
  policy_id VARCHAR(128) NOT NULL,
  version VARCHAR(64) NOT NULL,
  source_name VARCHAR(255) NOT NULL,
  source_sha256 VARCHAR(64) NOT NULL,
  source_mime_type VARCHAR(128) NOT NULL,
  source_blob BYTEA,
  source_pages JSONB NOT NULL DEFAULT '[]'::jsonb,
  effective_from DATE NOT NULL,
  effective_to DATE,
  approval_status VARCHAR(24) NOT NULL CHECK (approval_status IN ('pending','approved','revoked')),
  approved_by VARCHAR(128),
  approved_at TIMESTAMPTZ,
  ingestion_status VARCHAR(24) NOT NULL,
  ocr_quality DOUBLE PRECISION NOT NULL,
  page_count INTEGER NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_policy_tenant_id_version UNIQUE (tenant_id, policy_id, version)
);
CREATE INDEX IF NOT EXISTS ix_policy_documents_lookup
  ON policy_documents (tenant_id, policy_id, version, approval_status);
CREATE TABLE IF NOT EXISTS policy_chunks (
  id VARCHAR(64) PRIMARY KEY,
  document_id VARCHAR(36) NOT NULL REFERENCES policy_documents(id) ON DELETE CASCADE,
  tenant_id VARCHAR(128) NOT NULL,
  policy_id VARCHAR(128) NOT NULL,
  policy_version VARCHAR(64) NOT NULL,
  effective_from DATE NOT NULL,
  effective_to DATE,
  source_name VARCHAR(255) NOT NULL,
  source_sha256 VARCHAR(64) NOT NULL,
  page_number INTEGER NOT NULL,
  clause_id VARCHAR(128) NOT NULL,
  chunk_index INTEGER NOT NULL,
  content TEXT NOT NULL,
  embedding vector(384) NOT NULL,
  embedding_model VARCHAR(128) NOT NULL,
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  CONSTRAINT uq_policy_chunk_position UNIQUE (document_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS ix_policy_chunks_filter
  ON policy_chunks (tenant_id, policy_id, policy_version, effective_from, effective_to);
CREATE INDEX IF NOT EXISTS ix_policy_chunks_embedding_hnsw
  ON policy_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_policy_chunks_fts
  ON policy_chunks USING gin (to_tsvector('english', content));
