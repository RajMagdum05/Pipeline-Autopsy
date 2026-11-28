
# Pipeline Autopsy

**Finds the stage that actually caused a bad AI pipeline result, not just the stage where it showed up.**

In a multi-stage AI pipeline (OCR → classification → extraction → decision), a wrong answer at the end is usually a *symptom*. The cause may be three stages earlier, for example a permissive OCR check that let a low-confidence value through. Logs and dashboards show where things broke. Pipeline Autopsy works out **why**.

This repository contains two independent systems that talk only through OpenTelemetry traces:

| | What it is |
|---|---|
| [`pipeline-autopsy/`](pipeline-autopsy) + [`autopsy-sdk/`](autopsy-sdk) | The diagnosis service. It ingests OTLP traces, rebuilds the execution graph, follows artifact lineage and separates root causes from downstream symptoms. |
| [`insurance-pipeline/`](insurance-pipeline) | A realistic system to diagnose: a claims-document pipeline with OCR, quality gates, LLM classification and evidence-backed extraction. |

---

## How it works

```mermaid
flowchart LR
    subgraph P[Any AI pipeline]
      S1[Stage 1] --> S2[Stage 2] --> S3[Stage 3]
    end
    P -- "OTLP spans + artifact refs<br/>(via autopsy-sdk)" --> I[Ingest]
    I --> G[Rebuild execution graph<br/>& artifact lineage]
    G --> D[Detectors & checks]
    D --> R[Deterministic root-cause core]
    R --> E[Explanation<br/>LLM draft → guardrails → or template]
    E --> F[Finding: origin stage, affected stages,<br/>evidence, confidence, playbook]
```

1. **Instrument.** A pipeline wraps its stages with `autopsy-sdk`, a thin layer over the OpenTelemetry API. It records which artifacts each stage read and wrote, and which checks passed or failed. The SDK never captures document content, prompts or extracted values.
2. **Reconstruct.** The service ingests standard OTLP (`POST /v1/traces`) and rebuilds the run as a DAG, including fan-out stages.
3. **Diagnose.** Detectors flag suspicious behaviour, and the **deterministic core** assigns roles (origin, propagated, symptom) by following lineage backwards. If the trace lacks the evidence to decide, it returns `INSUFFICIENT_EVIDENCE` instead of guessing.
4. **Explain.** An LLM can optionally draft the explanation text. The draft must pass guardrails (G1–G9), or the deterministic template is published instead. **The LLM never changes the root cause, classification, confidence or verdict.**

## The claims pipeline it diagnoses

`insurance-pipeline/` is built to *fail loudly*:

- **OCR quality gate.** Pages with low recognition confidence, too few words or too many suspicious characters never reach extraction.
- **Classify, then extract.** Each document is checked against its declared type first. A mismatch blocks that document instead of extracting against the wrong schema.
- **Evidence-backed fields.** Every extracted value must cite an exact quote and page, which application code verifies. Missing or conflicting fields are marked as such and never guessed.
- **Deterministic validation.** Strict schemas, date and currency normalization, and bill arithmetic checks run after the model and before anything is accepted.

## Status

| | |
|---|---|
| Diagnosis service + SDK | Working prototype · 188 service tests + 20 SDK tests · recorded diagnosis cases (`toy_healthy`, `toy_publish_timeout`, `toy_short_body`) checked in CI |
| Claims pipeline | Working prototype through intake, OCR, classification, extraction, validation and rules · backend test suite in CI |
| Explanation-quality eval (L2) | Harness built; recorded cases are awaiting review, so no L2 metrics are reported yet |
| Deployment | Local only (Docker Compose). **Synthetic data only**: no real claims or medical documents |

## Run it

```bash
# Diagnosis service (API on :8080, docs at /docs)
cd pipeline-autopsy && cp .env.example .env && docker compose up --build

# Claims pipeline (+ Jaeger trace UI)
cd insurance-pipeline && docker compose up
```

Tests:

```bash
cd autopsy-sdk && pip install -e ".[dev]" && pytest -q
cd pipeline-autopsy && pip install -r requirements.txt pytest && pytest tests -q && python evals/run_l1.py
cd insurance-pipeline/backend && pip install -r requirements.txt && pytest -q   # needs Tesseract on PATH
```

A Gemini API key is optional. Without one, extraction tests use recorded synthetic responses and explanations use the deterministic template.

## Design notes

- [`shared-docs/TRACE_CONTRACT.md`](shared-docs/TRACE_CONTRACT.md): the span and attribute contract between any pipeline and Autopsy
- [`shared-docs/SYSTEM_ARCHITECTURE.md`](shared-docs/SYSTEM_ARCHITECTURE.md): boundaries and milestones
- [`pipeline-autopsy/playbooks/`](pipeline-autopsy/playbooks): remediation playbooks attached to findings
- Interactive walkthrough (synthetic, front-end only): [Autopsy_demo_raj](https://github.com/RajMagdum05/Autopsy_demo_raj)

## Limitations
=======
<div align="center">

# Pipeline Autopsy

### Find the first bad stage. Follow the evidence. Keep the verdict deterministic.

**A forensic diagnosis engine for multi-stage AI pipelines.** Pipelines emit OpenTelemetry traces; Autopsy reconstructs data lineage, tests the evidence, and points engineers to the earliest supported cause.

[Architecture](#architecture) · [Data boundaries](#data-boundaries) · [Run locally](#run-locally) · [Tests and evaluation](#tests-and-evaluation) · [Roadmap](#roadmap)

</div>

<p align="center">
  <img src="docs/assets/pipeline-autopsy-architecture.svg" alt="Animated architecture: the independent Insurance Pipeline sends OpenTelemetry spans and optional redacted E2 evidence through the autopsy-sdk contract to Pipeline Autopsy, where a pure diagnosis core feeds guarded explanations, playbooks, feedback, and the investigation UI." width="100%" />
</p>

## The system, at a glance

Pipeline Autopsy is the analysis side of a deliberately split system:

- **Insurance Pipeline** is one example producer. It owns claim intake, document processing, extraction, validation, deterministic adjudication, and final results.
- **`autopsy-sdk`** gives a producer small, semantic calls for runs, stages, operations, artifacts, and checks. It exports standard OpenTelemetry; it does not contain insurance logic.
- **Pipeline Autopsy** accepts the trace and any explicitly allowed evidence, rebuilds the execution and artifact graph, diagnoses failures, and serves the findings in its API and React UI.

The insurance service and Autopsy do not import one another or share a database. Their integration is the versioned trace contract and the registered pipeline manifest.

## Architecture

The animated map shows the current implemented boundary. The bright moving dots represent trace flow; the second, opt-in path represents redacted evidence at E2.

1. **Instrument the work.** A producer uses `autopsy-sdk` to describe one run and its item-scoped or run-scoped stages. Checks capture silent validation failures that ordinary exception telemetry misses.
2. **Send standard telemetry.** The application-owned OpenTelemetry provider exports spans over OTLP/HTTP, directly or through a customer collector.
3. **Add evidence only by choice.** E0 sends spans; E1 adds checks; E2 permits only manifest-allow-listed evidence. Uploads are additionally gated by `AUTOPSY_EVIDENCE_LEVEL`; evidence content is minimized or redacted before leaving the producer.
4. **Diagnose with deterministic code.** Autopsy validates the trace, expands fan-out stages, connects artifact IDs into lineage, runs generic detectors and consistency checks, then traces evidence back to the earliest supported cause.
5. **Explain without changing the finding.** A deterministic explanation template is the safe baseline. An optional Gemini draft must pass guardrails; otherwise Autopsy falls back to the template. The model cannot change the verdict, origin, classification, or confidence.

The core diagnosis package is kept pure: no database, network, clock, or LLM calls. The API, persistence, worker, explanation service, and UI surround it as a modular monolith.

## Data boundaries

| Component | Owns | Does not own |
|---|---|---|
| Insurance Pipeline | Claims database, source documents, extracted facts, and business decisions | Autopsy diagnosis or evidence database |
| `autopsy-sdk` | Stable telemetry semantics and artifact references | Business rules or storage |
| Pipeline Autopsy | Trace metadata, diagnosis, findings, explanations, feedback, and opt-in evidence blobs | Claim records, insurance APIs, or producer database access |
| Shared contract | Trace fields, manifest shape, artifact identity, and privacy rules | Runtime state |

**Privacy defaults:** artifact identifiers can travel in spans; document text and extracted values do not. E2 is opt-in and bounded by both the producer configuration and the manifest. The SDK rejects artifact uploads unless the configured level is E2.

## What is implemented

- **Producer workflow:** claim intake and document processing, OCR quality gates, classification and extraction, application validation, deterministic adjudication, and final-result checks.
- **Diagnosis:** OpenTelemetry OTLP ingestion, manifest validation, execution and fan-out reconstruction, artifact lineage, generic checks and consistency validation, root-cause analysis, and L1 golden evaluation.
- **Investigation:** FastAPI read APIs, persisted findings, a React run list and investigation view, evidence display, and feedback.
- **MVP+1 explanation support:** evidence bundles, deterministic templates, guarded optional Gemini drafting, and keyed playbook retrieval.
- **SDK and contract:** a standalone SDK package and the shared `pipeline-trace/3` contract.

The L2 evaluation runner is in place, but the current toy `expected.yaml` files are drafts rather than owner-approved explanation samples. The last offline run therefore had **zero eligible L2 cases**; no explanation-quality rates are claimed. See [`pipeline-autopsy/README.md`](pipeline-autopsy/README.md#explanation-quality-evaluation-l2) and [`evals/run_l2.py`](pipeline-autopsy/evals/run_l2.py).

## Roadmap

The codebase contains the trace diagnosis, feedback, playbook, and guarded explanation components tracked across M3/M4 and MVP+1. A root Compose definition now wires the two applications together for local evaluation, while separate Compose files remain available for each app. The integrated stack still needs Docker-enabled end-to-end verification. The M5 Policy RAG extension is **not implemented or approved yet** and is deferred from this release. Policy knowledge belongs to the Insurance Pipeline; Autopsy’s playbooks remain a separate diagnostic feature.

For architecture decisions and implementation status, start with:

- [Target architecture](planning/03_architecture/20_target_architecture.md)
- [Architecture decisions](planning/03_architecture/21_architecture_decisions.md)
- [Trace contract v3](shared-docs/TRACE_CONTRACT.md)
- [Manifest specification](shared-docs/MANIFEST_SPEC.md)
- [Task roadmap](planning/08_roadmap/70_task_list.md)
- [Milestones and definition of done](planning/08_roadmap/72_milestones_and_done.md)

## Run locally

Each application can run independently, or use the root Compose stack to demonstrate their integration. The Insurance Pipeline emits telemetry; Pipeline Autopsy receives and diagnoses it.

### Integrated local demo

```powershell
Copy-Item .env.example .env
# Edit .env and replace the local-only password and API key placeholders.
docker compose config
docker compose up --build
```

The Insurance UI is at [http://localhost:5173](http://localhost:5173), its API docs at [http://localhost:8000/docs](http://localhost:8000/docs), and the Autopsy investigation UI at [http://localhost:8080/ui/](http://localhost:8080/ui/). The applications use separate databases and exchange telemetry through the SDK and OTLP contract. See the [Insurance–Autopsy integration guide](shared-docs/INSURANCE_AUTOPSY_INTEGRATION.md). Docker is required; this integrated stack has not yet been verified in the current workspace.

### Pipeline Autopsy

```powershell
cd pipeline-autopsy
Copy-Item .env.example .env
docker compose up --build
```

Open the API at [http://localhost:8080/docs](http://localhost:8080/docs) and the Autopsy UI at [http://localhost:8080/ui/](http://localhost:8080/ui/).

### Insurance Pipeline

```powershell
cd insurance-pipeline
Copy-Item .env.example .env
docker compose up --build
```

See [`insurance-pipeline/README.md`](insurance-pipeline/README.md) for intake, configuration, and local frontend details. To run only one application, continue using its component Compose file above.

The GitHub Pages workflow publishes read-only project documentation from `docs/`; it does not publish either application UI. The claim intake and investigation apps need an application host with authentication and durable file storage.

### Tests and evaluation

Run component tests from their project directories:

```powershell
cd pipeline-autopsy
pytest tests/

cd ..\autopsy-sdk
pytest

cd ..\insurance-pipeline\backend
pytest tests/
```

The recorded diagnosis evaluation is deterministic and offline:

```powershell
cd pipeline-autopsy
python evals/run_l1.py
python evals/run_l2.py
```

L1 measures diagnosis correctness. L2 measures explanations only and includes cases only after their expected findings and evidence have been reviewed and explicitly approved. Live L2 calls require explicit `--live` and user-supplied Gemini configuration; a model judge is advisory, never ground truth.

## Repository map

```text
autopsy-sdk/          Producer-side OpenTelemetry and evidence SDK
insurance-pipeline/   Example producer and insurance-owned business workflow
pipeline-autopsy/     Independent trace diagnosis API, worker, UI, and evals
shared-docs/          Shared trace contract, manifest, and architecture entry points
planning/             Canonical architecture decisions, task prompts, and roadmap
```


- No durable job queue. Claims processing runs inside the API request.
- Diagnosis is validated on recorded toy traces and the claims pipeline, not on third-party production pipelines.
- The claims pipeline makes no coverage or eligibility decisions intended for real use.


<div align="center">

**Observe the run. Reconstruct the data path. Find the earliest supported cause.**

</div>
