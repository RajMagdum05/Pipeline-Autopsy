# Final Build and Deployment Runbook

This runbook turns the seven completion phases into small, sequential tasks. Each task has a check and a gate. Do not start the next task until the current gate passes and its result is recorded. Keep the application boundaries in the final architecture: Insurance owns claims and policy data; Autopsy owns diagnostic data; their integration is through the trace contract, manifests, and explicitly allowed evidence.

## Working rules

1. Start each task by checking the current branch, commit, worktree status, and relevant files. Preserve unrelated user changes.
2. Make one small, reviewable change at a time. Keep a short task log with files changed, commands run, results, and gaps.
3. Run only checks relevant to the current change, then run the full required regression suite at each phase gate.
4. Never claim a check passed unless its command completed successfully. Record skipped checks and why.
5. Do not use real claim or medical documents in tests or demos. Use synthetic fixtures and FakeGemini by default.
6. Never put secrets in the repository, logs, traces, screenshots, or this runbook. Use the deployment platform's secret store.
7. Pause at decisions that need owner input: production target, public domain, RAG scope, data retention, and any paid or externally visible deployment action.

## Phase 1 — Confirm the baseline

### 1.1 Capture repository state
- Record branch, HEAD, `git status`, tracked generated files, and current working-tree changes.
- Read root and component READMEs, CI workflow, `.env.example` files, Dockerfiles, and Compose files.
- Check that no secret values are printed or committed as part of the review.
- **Gate:** baseline report is saved; unrelated edits are identified and protected.

### 1.2 Confirm CI and local tooling
- Inspect the latest CI workflow configuration and available CI results.
- Check Python, Node, npm, Docker, and Compose versions locally.
- Compare CI jobs with documented project test commands; identify missing jobs or untested build paths.
- **Gate:** a check matrix maps each component to its command and expected evidence.

### 1.3 Establish component test baselines
- Run insurance backend tests.
- Run SDK tests.
- Run Autopsy backend tests and L1 evaluation.
- Run Autopsy UI unit tests, build, and browser tests.
- Run insurance frontend build/tests that exist.
- Record exact commands, counts, failures, and environment requirements. Do not modify expected/golden files to make failures disappear.
- **Gate:** all baseline failures are either fixed in separately reviewed small changes or explicitly classified as pre-existing blockers.

### 1.4 Build each existing stack independently
- Build and start the Autopsy Compose stack; check health endpoint, database readiness, and UI route.
- Build and start the Insurance Compose stack; check API health/docs, frontend route, and database readiness.
- Exercise shutdown and restart with volumes retained.
- **Gate:** both stacks can be reproduced independently, with their limits documented.

## Phase 2 — Integrate the applications

### 2.1 Define the integrated service map
- List services, ports, internal DNS names, volumes, health checks, startup dependencies, and environment variables.
- Confirm the two databases remain separate and Autopsy has no Insurance DB credentials or network dependency.
- Decide the local demo ports and whether Jaeger is an optional profile.
- **Gate:** service map agrees with the architecture and exposes no business database to Autopsy.

### 2.2 Add root Compose configuration
- Create a root Compose file for Insurance API, Insurance frontend, Insurance PostgreSQL, Autopsy API/UI, and Autopsy PostgreSQL.
- Put services on a private Compose network; use named volumes for databases and allowed evidence/uploads.
- Add health checks and `depends_on` readiness conditions; avoid relying on container start order alone.
- Move dev passwords to local-only defaults or a local env file and make production use explicit secrets.
- **Gate:** Compose config validation passes and no component shares the other's database volume.

### 2.3 Wire Insurance telemetry to Autopsy
- Configure the Insurance exporter to use the internal Autopsy service URL and the appropriate API key.
- Confirm missing Autopsy availability does not fail or delay business processing beyond bounded exporter behavior.
- Confirm telemetry export uses the expected OTLP transport and contract version.
- **Gate:** a synthetic Insurance run reaches Autopsy without cross-database access.

### 2.4 Register manifests predictably
- Add a one-shot registration step or equivalent startup mechanism for the Insurance and toy manifests.
- Make registration idempotent and fail visibly on incompatible manifest versions.
- Confirm application startup behavior is intentional if registration fails.
- **Gate:** both manifests are visible through Autopsy's registry API after a clean startup.

### 2.5 Verify integrated startup and recovery
- Run root `docker compose config`, build all images, start from empty volumes, and check health endpoints.
- Restart containers and verify data persists where expected.
- Stop Autopsy temporarily and verify Insurance business processing still completes.
- **Gate:** clean start, restart, and Autopsy-unavailable checks pass; update local run instructions.

## Phase 3 — Complete the MVP demo path

### 3.1 Audit the fault scenario inventory
- Compare implemented fault scenarios with the canonical scenario document.
- Map each scenario to its intended business result, trace events, diagnosis, and UI evidence.
- Confirm fault injection cannot be activated unless explicitly enabled.
- **Gate:** a scenario matrix has no unaccounted scenario or ambiguous expected outcome.

### 3.2 Run and verify each synthetic scenario
- Run each scenario with FakeGemini and synthetic documents.
- Verify claim result independently from Autopsy diagnosis; a valid rejection must not be labeled a technical failure.
- Verify blocked stages are represented as not executed, not failed.
- Verify healthy runs and clean business rejections do not become infrastructure diagnoses.
- **Gate:** each scenario's business outcome and diagnostic expectation match reviewed criteria.

### 3.3 Capture and review golden recordings
- Record traces and allowed artifacts for the supported Insurance scenarios.
- Check stable IDs, manifest conformance, evidence links, and telemetry privacy.
- Draft expected results from observed behavior, then review them against the acceptance criteria; never edit expectations solely to pass a failing implementation.
- **Gate:** reviewed Insurance golden cases are committed and replay through L1.

### 3.4 Complete the user investigation path
- Add or verify an “Open in Autopsy” link using a safe run identifier and correct base URL configuration.
- Verify the Autopsy runs list, investigation graph, finding evidence, and E2 pane for applicable cases.
- Check authorization and that the UI does not expose claim documents or secrets.
- **Gate:** a user can go from synthetic claim run to the corresponding Autopsy investigation.

### 3.5 Add repeatable demo commands
- Provide PowerShell and shell scripts that run the headline scenarios and print links/results.
- Make scripts check prerequisites, wait for healthy services, fail on unexpected results, and clean up only resources they created.
- **Gate:** demo scripts work from a fresh checkout using documented setup.

### 3.6 M3 acceptance review
- Run all scenario, privacy, integration, API, UI, and L1 checks.
- Verify the two supported origins for the same rejection symptom, the blocked-policy behavior, healthy run outcome, and toy domain-neutral path.
- Save a short evidence report with command outputs and links/screenshots where useful.
- **Gate:** every M3 definition-of-done item has recorded evidence; otherwise list remaining blockers.

## Phase 4 — Close evaluation gates

### 4.1 Review L1 expectations
- Inspect each expected finding, origin, verdict, evidence reference, and confidence against its trace and manifest.
- Record reviewer approval and version the reviewed cases.
- **Gate:** L1 suite has a nonzero, meaningful set of approved cases.

### 4.2 Make L2 cases eligible
- Identify explanation examples with approved findings and evidence bundles.
- Review expected explanation quality/faithfulness labels; exclude cases without sound reference answers.
- Keep adversarial drafts deterministic and offline.
- **Gate:** evaluator reports eligible-case count and exclusions clearly.

### 4.3 Run offline explanation evaluation
- Run the L2 evaluator without credentials and confirm no external model calls occur.
- Record pass/fallback/faithfulness metrics, sample counts, and limitations.
- Run guardrail adversarial and valid-draft cases.
- **Gate:** published metrics are reproducible and do not overstate what the sample proves.

### 4.4 Optional live model evaluation
- Only after offline checks pass, use an explicitly configured test credential in a local secret store.
- Use synthetic cases, bounded calls, and record model/version/cost if available.
- Confirm failures fall back to deterministic templates and healthy/no-finding runs do not call the model.
- **Gate:** live evaluation is optional and cannot change deterministic diagnosis fields.

## Phase 5 — Decide Policy RAG scope

### 5.1 Make the release decision
- Decide whether Policy RAG is part of this deployment or deferred.
- If deferred, update the product/release notes to say so and keep it outside the MVP dependency graph.
- If included, confirm data owner, tenant model, policy approval/version lifecycle, effective dates, data location, and retention requirements.
- **Gate:** written scope decision exists before RAG implementation begins.

### 5.2 If RAG is approved, approve the design
- Review the RAG proposal and settle storage ownership, ingestion approval, OCR quality gates, source/page/clause identity, embedding/index versions, retrieval filters, and abstention behavior.
- Confirm that deterministic rules alone control claim decisions and Autopsy never queries the policy KB.
- **Gate:** owner-approved architecture and threat model are recorded.

### 5.3 If approved, implement in gated increments
- Add isolated Insurance-owned schema/storage and migrations.
- Implement approved-policy ingestion with OCR and metadata quality checks.
- Implement clause-aware chunks and source lineage.
- Add versioned embeddings and hybrid retrieval with tenant/policy/version/effective-date filters applied before ranking.
- Add structured analysis, citation validation, injection defenses, abstention, and decision-boundary tests.
- Add retrieval/generation evaluation and privacy-safe telemetry.
- **Gate:** each substage passes its own migration, unit, security, and evaluation checks before the next begins; M5 evidence is complete before release.

## Phase 6 — Harden Docker and deployment artifacts

### 6.1 Inventory deployment configuration
- Classify every environment variable as required, optional, development-only, or secret.
- Remove unsafe production defaults, including predictable credentials and public database ports.
- Define allowed origins, API keys, CORS, request limits, upload limits, and evidence controls.
- **Gate:** deployment configuration has no secret/default ambiguity.

### 6.2 Harden images and runtime
- Use reproducible pinned dependencies/base image strategy and multi-stage frontend builds where appropriate.
- Run services as non-root where supported; minimize packages and build context; add `.dockerignore` files.
- Set container resource limits and bounded worker/concurrency settings appropriate to the selected environment.
- **Gate:** image build, vulnerability scan, and container startup checks pass; findings are triaged.

### 6.3 Harden persistent services
- Set database access to private networking, strong credentials, backups, restore procedure, and migration strategy.
- Define upload/evidence volume encryption, retention, deletion, and backup boundaries.
- Verify logs/traces contain no document text, extracted facts, prompts, responses, PII, or secrets.
- **Gate:** storage, privacy, restore, and retention decisions are documented and tested.

### 6.4 Add deployment smoke and rollback checks
- Add a smoke test for health endpoints, claim intake with synthetic input, trace delivery, manifest presence, and investigation view.
- Define image tags and rollback steps; do not rely on `latest` for release rollback.
- Test a deployment rollback in a non-production environment.
- **Gate:** a release candidate can be installed, smoke-tested, and rolled back repeatably.

## Phase 7 — Deploy and operate

### 7.1 Provision staging
- Provision the chosen platform, private network, database services/volumes, secrets, ingress, and DNS/TLS for staging.
- Apply least-privilege service identities and restrict administrative access.
- **Gate:** staging health checks pass and secrets are present only in the platform secret manager.

### 7.2 Deploy staging release candidate
- Deploy versioned images and apply migrations using the agreed safe procedure.
- Run smoke tests, full synthetic demo, security/privacy checks, and UI/API validation.
- Verify backup and restore in staging.
- **Gate:** signed-off staging evidence; no unresolved release-blocking failure.

### 7.3 Prepare production operation
- Set production domain/TLS, alerting, dashboards, log retention, database backup schedule, evidence retention, support contacts, and incident/rollback procedure.
- Confirm expected traffic, availability target, budget ceiling, and recovery objectives.
- **Gate:** production runbook and alerts are reviewed; secrets and access are provisioned.

### 7.4 Production deployment
- Deploy the approved versioned release using the platform's deployment mechanism.
- Run non-destructive health and synthetic smoke checks; do not submit real claims without explicit product/data authorization.
- Watch errors, trace delivery, DB health, and resource usage through the agreed observation window.
- **Gate:** production is declared complete only after all checks pass and rollback remains available.

### 7.5 Handoff
- Deliver deployment URL, release/version, architecture/service map, configuration reference, backup/restore steps, rollback steps, operational alerts, known limitations, and final check report.
- **Gate:** handoff materials are complete and match the deployed release.

## Required choices and access before execution reaches the dependent tasks

Work on repository-local baseline and implementation planning can start without cloud access. These items are needed before the relevant gated work:

1. **RAG scope:** include Policy RAG in this release, or defer it? Default recommendation: defer unless it is a release requirement; it is not required for M3/M4.
2. **Deployment target:** accepted demo target is Google Cloud Run plus two separate Supabase Free projects for PostgreSQL, with separate Google Cloud Storage buckets for claim uploads and Autopsy evidence. Cloud Run requires an active billing account and usage beyond free quotas can be charged; Supabase Free databases can pause after inactivity and do not include automatic backups. Cloud Run's GCS volume mounts provide the filesystem paths these applications currently expect. Confirm region and quotas before provisioning; the GCS free allowance is region-limited and is not a guarantee of zero cost.
3. **Domain and TLS:** provide the intended domain/DNS owner or confirm a temporary platform-provided hostname.
4. **Account access:** provide the required deployment access through the platform's approved mechanism. Do not paste credentials into chat or commit them.
5. **Runtime configuration:** decide whether optional Gemini explanations are enabled in production. If yes, configure the key through the secret manager; never send it in chat.
6. **Data/operations requirements:** confirm single-tenant vs multi-tenant expectations, retention periods for claims/uploads/evidence/traces, backup/restore objectives, expected traffic, and monthly infrastructure budget.
7. **Production authorization:** staging can be prepared and validated first. Production publication and any real-data processing must wait for explicit authorization once the concrete release candidate and target are reviewable.

GitHub Pages is reserved for static project documentation. Do not put the Insurance claim intake UI, Autopsy investigator UI, API keys, or document uploads on Pages. The Insurance frontend handles claim files and owner tokens, and GitHub Pages is static hosting with terms restricting sensitive transactions and commercial SaaS use. Host the application UIs with the backend services or on a suitable application host.

## Current implementation status (2026-11-28)

- Root Compose now defines separate Postgres databases, both APIs/UIs, artifact/upload volumes, and idempotent manifest registration. CI builds and smoke-checks this integrated stack; local Docker execution was unavailable during this work and must be confirmed by GitHub Actions.
- Local component verification passed: Insurance backend (135 passed, 1 skipped), Autopsy backend (188 passed), SDK (20 passed), Autopsy UI (6 unit tests and production build), Insurance UI lint/build, and Autopsy L1 toy scenarios. Playwright's browser assertion passed locally, but the Windows runner did not exit cleanly after reporting success; CI's Linux browser job remains the definitive clean-run check.
- GitHub Pages is configured for static documentation only. The application UI/API are not placed on Pages.
- Policy RAG remains deferred and is not part of the deployable MVP.
- Cloud deployment is not yet performed. It requires a GCP project with billing, two Supabase projects, two GCS buckets, secrets, and region selection. Cloud Run deployment manifests/scripts and remote CI results remain release gates.
- Production operation, custom domain/TLS, backups, retention, and restore guarantees are not established. This accepted free-tier demo target is not a production availability commitment.
- Insurance processing remains synchronous; a durable queue and human-review workflow are outside the current MVP.

