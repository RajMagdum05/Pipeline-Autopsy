# Pipeline Autopsy

**Find the earliest supported cause of a bad AI pipeline result, using trace and artifact evidence.** Pipeline Autopsy reconstructs executions from OpenTelemetry and follows lineage upstream so teams can distinguish a root cause from a downstream symptom.

This repository contains two independent systems connected through the versioned trace contract and `autopsy-sdk`:

| Component | Responsibility |
|---|---|
| [`pipeline-autopsy/`](pipeline-autopsy) | OTLP ingestion, trace and artifact-lineage reconstruction, diagnosis, explanation safeguards, and investigation UI. |
| [`autopsy-sdk/`](autopsy-sdk) | Producer-side run, stage, artifact, and check instrumentation over OpenTelemetry. |
| [`insurance-pipeline/`](insurance-pipeline) | Example producer for document intake, claims processing, deterministic adjudication, and Policy RAG. |

The Insurance service and Autopsy keep separate databases. Insurance owns policies, claim records, and business decisions; Autopsy receives telemetry through OTLP and the SDK.

## How it works

```mermaid
flowchart LR
  S[Pipeline stages] -->|OTLP spans and artifact references| I[Autopsy ingestion]
  I --> G[Execution graph and lineage]
  G --> D[Detectors and checks]
  D --> R[Deterministic root-cause analysis]
  R --> E[Guarded explanation or template]
  E --> F[Finding with origin, evidence, and confidence]
```

The diagnosis core is deterministic. Optional model-written explanations must pass guardrails and cannot change the finding. If the trace lacks evidence, Autopsy reports insufficient evidence instead of guessing.

## Insurance pipeline

The example claims workflow includes OCR quality gates, document classification, evidence-backed extraction, schema and arithmetic validation, and deterministic adjudication. It is synthetic demonstration software and is not intended to make real coverage decisions.

### Policy RAG (M5)

Policy RAG is a separate policy-knowledge feature, distinct from Autopsy's remediation playbooks. It provides:

- An isolated policy database and source-document storage.
- PDF/JSON ingestion with page provenance, hashes, and OCR quality checks.
- Approval-gated indexing, immutable policy versions, and revocation.
- Versioned embeddings and tenant, policy, version, and effective-date filtered hybrid retrieval.
- Citation validation, grounding safeguards, and abstention when evidence is insufficient.
- Separate administrator and search API keys, plus privacy-safe Autopsy spans.

See [`shared-docs/POLICY_RAG_M5.md`](shared-docs/POLICY_RAG_M5.md) for configuration, API details, and safety boundaries. Synthetic evaluation cases are included for reproducible retrieval, citation, and abstention checks; their scores do not establish real-world policy accuracy.

## Evaluation status

Local verification completed for the current implementation:

| Area | Result |
|---|---|
| Insurance backend | 144 passed; 1 OCR-runtime test skipped locally |
| Policy RAG | 9 focused tests; 5/5 synthetic golden cases |
| Pipeline Autopsy | 188 backend tests; 5/5 recorded L1 cases |
| SDK | 21 tests |
| Insurance-to-Autopsy HTTP integration | 1 end-to-end local HTTP test |
| L2 explanation set | 3 owner-approved synthetic finding cases; deterministic templates evaluated |

L2 live-model quality metrics are not reported unless an explicit live evaluation is run.

## Run locally

For the integrated demo, copy `.env.example` to `.env`, replace the local-only credentials, and run:

```bash
docker compose config
docker compose up --build
```

The Insurance UI is served at `http://localhost:5173`, its API at `http://localhost:8000/docs`, and the Autopsy UI at `http://localhost:8080/ui/`. Docker is required for this integrated stack. Each application also has its own Compose file and README.

## Run tests and evaluations

```bash
cd insurance-pipeline/backend
pip install -r requirements.txt
pytest -q
python evals/policy_rag/run.py

cd ../../pipeline-autopsy
pip install -r requirements.txt pytest
pytest tests -q
python evals/run_l1.py
python evals/run_l2.py

cd ../autopsy-sdk
pip install -e ".[dev]"
pytest -q
```

OCR tests need Tesseract. Gemini credentials are optional; local RAG and explanation evaluations use deterministic paths by default.

## GitHub Pages and deployment

GitHub Pages is for read-only project documentation under `docs/`. The claim-upload and investigation applications require authenticated API and database hosting; Pages does not host their backends. Docker Compose is the integrated local/demo deployment. Hosted deployment still requires environment-specific database URLs, secret configuration, and deployment verification.

## Design references

- [Trace contract](shared-docs/TRACE_CONTRACT.md)
- [System architecture](shared-docs/SYSTEM_ARCHITECTURE.md)
- [Insurance-Autopsy integration guide](shared-docs/INSURANCE_AUTOPSY_INTEGRATION.md)
- [Policy RAG M5 design and operations](shared-docs/POLICY_RAG_M5.md)
- [Remediation playbooks](pipeline-autopsy/playbooks/)
