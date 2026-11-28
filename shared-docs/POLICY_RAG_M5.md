# Insurance Policy RAG (M5)

This is an advisory, tenant-isolated policy knowledge service. It does not make,
change, or recommend `APPROVED`, `REJECTED`, `MANUAL_REVIEW`, or payable amounts.
The deterministic `adjudication-rules-v1` module remains the only claim decision
authority. Policy RAG accepts a generic policy question and explicit tenant,
policy, version, and effective date; callers must not send claimant identifiers.

## Ownership and storage

The Insurance application owns the knowledge store. PostgreSQL claim data,
PostgreSQL policy knowledge, and Autopsy diagnostic data use separate databases.
Compose starts a dedicated `pgvector/pgvector:pg16` service and configures the
Insurance API with `POLICY_DATABASE_URL`. Production PostgreSQL startup fails if
the policy DB URL is missing, and startup rejects a policy URL that equals the
claims DB URL. Local development uses a separate `database/policy_knowledge.db`
SQLite file for portability. PostgreSQL schema changes are versioned under
`database/policy_migrations/`.

Policy versions are immutable by `(tenant_id, policy_id, version)`. A source
must be explicitly approved with an approver identity before retrieval. Pending
uploads retain the original PDF, extracted pages, checksums, and quality results
in the policy database but are not embedded or indexed. The approval route
creates embeddings and searchable clause chunks. Only approved, indexed
documents effective on the requested date are eligible. Revocation removes a
version from future retrieval immediately and is irreversible for that version.
Upload, approval, and revocation routes require a separate
`POLICY_RAG_API_KEY`; a pending document is never returned.

## Ingestion and retrieval

`POST /v1/policy-rag/policies/upload` accepts PDF files up to 20 MiB. Native page
text is preferred; low-text pages use Tesseract OCR. Page coverage and OCR
confidence/quality gates reject incomplete input. Clause-aware chunks retain
source SHA-256, filename, page, clause, policy version, and effective dates.
Each chunk stores a versioned 384-dimensional embedding. `hash` is a stable,
offline feature-hashing provider for local use and reproducible CI. Configure
`POLICY_EMBEDDING_PROVIDER=gemini` and an embedding API key to use
`gemini-embedding-001` for semantic embeddings; document and query task types are
selected separately. Re-index when the embedding model version changes.

Retrieval requires all four filters: tenant, policy, exact version, and effective
date. PostgreSQL fuses pgvector cosine candidates and PostgreSQL full-text
candidates with reciprocal-rank fusion. SQLite development/tests apply the same
filters and scoring semantics in process. A relevance floor permits abstention
on unrelated questions. Each result carries an opaque citation ID plus source
hash, page, clause, and exact source excerpt.

The optional Gemini analysis is disabled by default. When enabled, it receives
only the generic question and retrieved clauses, with clauses and question
delimited as untrusted data. Output schema has no decision fields. Guardrails
require citations to come from retrieved results, quotes to match source text,
and statements to share at least 72% of factual terms with cited evidence. Any
schema, citation, grounding, or provider failure falls back to extractive source
quotes; no evidence yields an explicit abstention. Search questions with common
personal identifiers are rejected before provider calls.

## API examples

Search requires `POLICY_RAG_API_KEY` in `X-Policy-Api-Key`. Upload, approval, and
revocation require the separate `POLICY_RAG_ADMIN_API_KEY`. Ingestion starts as
`pending` unless the authorized administrator explicitly supplies
`approval_status=approved` and `approved_by`.

```http
POST /v1/policy-rag/policies/upload
X-Policy-Api-Key: <secret>
Content-Type: multipart/form-data
```

`POST /v1/policy-rag/search` accepts `tenant_id`, `policy_id`, `version`,
`effective_on`, `query`, and optional `limit` (1–20). Do not put a claimant name,
email, phone number, or other personal identifier in `query`.

## Telemetry and integration

The SDK emits two independent pipeline identities:

- `insurance-policy-ingestion` 1.0.0 / `policy_ingestion`
- `insurance-policy-rag-search` 1.0.0 / `policy_retrieval`

Only stage name, embedding model, result count, approval/quality state, and
citation identity metadata are recorded. Raw policy text, user query, source
filename, tenant ID, policy ID, claim facts, and generated interpretation are
not placed in spans or Autopsy evidence. Register the corresponding manifests in
`shared-docs/manifests/` before sending these traces to Autopsy.

## Evaluation limits

`backend/evals/policy_rag/golden.json` is a small, owner-authorized synthetic
corpus, not an insurer's policy corpus. It covers a limit, exclusion, version
filter, effective date, tenant isolation, citation identity, and abstention.
The runner reports Recall@5, Precision@5, MRR, nDCG@5, citation correctness, and
abstention correctness. The suite does not establish production retrieval
quality, legal interpretation quality, or live Gemini performance. Add a
reviewed insurer-owned gold set and run it before relying on the results.
