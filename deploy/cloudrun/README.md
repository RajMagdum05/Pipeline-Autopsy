# Cloud Run demo deployment preparation

This is the deployment target selected for the demo. The apps stay separate:

| Service | Runtime | Persistent data |
|---|---|---|
| `pipeline-autopsy` | Cloud Run container, including its investigator UI | Autopsy Supabase Postgres; Autopsy-only GCS bucket mounted at `/app/storage/artifacts` |
| `insurance-api` | Cloud Run container | Insurance Supabase Postgres; Insurance-only GCS bucket mounted at `/app/insurance-pipeline/storage` |
| `insurance-ui` | Cloud Run Nginx container | Static UI; `INSURANCE_API_URL` points to the Insurance API service URL |
| GitHub Pages | Static documentation in `docs/` | None |

Do not use real claims or medical records on this free-tier demo. Free tiers can change, suspend idle services, or incur charges. Cloud Run requires a billing-enabled project. Supabase Free projects may pause and do not provide automatic backups. Cloud Storage's free allowance is limited by region and usage; set billing budgets and alerts before creating resources.

## Required project setup

1. Create or select a GCP project, enable billing, and choose one region supported by Cloud Run, Supabase connectivity, and the desired Cloud Storage free allowance. Keep all three Cloud Run services and both buckets in the same region where possible.
2. Enable Cloud Run, Artifact Registry, and Cloud Build APIs. Create a Docker Artifact Registry repository.
3. Create two distinct Supabase projects: one for Autopsy and one for Insurance. Use their direct/session-mode PostgreSQL connection strings with TLS and the `postgresql+psycopg://` SQLAlchemy scheme. Do not share credentials or database projects between the apps.
4. Create two private GCS buckets, one for insurance uploads and one for Autopsy artifacts. Grant each service identity access only to its own bucket. Configure retention and lifecycle deletion deliberately; do not make buckets public.
5. Generate a long random `AUTOPSY_API_KEY`. Configure it as a Secret Manager secret and grant access only to the Autopsy and Insurance service identities. Keep Gemini keys unset for the deterministic demo unless optional explanations are deliberately enabled.
6. Configure Supabase network access for Cloud Run egress according to the selected Supabase plan. If fixed egress is required, provision a Cloud NAT/static address and account for its cost; do not weaken database access controls to make connectivity work.

## Container build and release sequence

The repository's root `docker-compose.yml` is the local integrated stack. For Cloud Run, build and push three images from the repository root; use an immutable git SHA tag for release traceability:

```sh
gcloud builds submit --tag REGION-docker.pkg.dev/PROJECT/REPOSITORY/pipeline-autopsy:COMMIT_SHA -f Dockerfile pipeline-autopsy
gcloud builds submit --tag REGION-docker.pkg.dev/PROJECT/REPOSITORY/insurance-api:COMMIT_SHA -f insurance-pipeline/backend/Dockerfile .
gcloud builds submit --tag REGION-docker.pkg.dev/PROJECT/REPOSITORY/insurance-ui:COMMIT_SHA -f Dockerfile insurance-pipeline/frontend
```

Deploy the Autopsy service first with its Supabase `AUTOPSY_DATABASE_URL`, `AUTOPSY_API_KEY`, `AUTOPSY_REQUIRE_API_KEY=true`, and an Autopsy-only GCS bucket volume mounted at `/app/storage/artifacts` (`AUTOPSY_BLOB_DIR` must point there). Deploy it with authenticated service-to-service access if supported by the chosen ingress setup. The Insurance exporter currently sends the API key in its OTLP headers; configure `AUTOPSY_ENDPOINT` to the Autopsy service URL and `AUTOPSY_API_KEY` from Secret Manager.

Register the versioned manifests before sending Insurance traffic. The local Compose `manifest-register` one-shot service demonstrates the required idempotent `PUT` calls. In a cloud release, run the same registration from a trusted operator job/CI step using the Autopsy service URL and secret; do not expose the key in a public job log. Confirm both `insurance-claims` and `toy-summarizer` appear from `GET /v1/pipelines` before continuing.

Deploy `insurance-api` with only the Insurance Supabase connection string, the Autopsy endpoint/key, and its own GCS bucket mounted at `/app/insurance-pipeline/storage`. Deploy `insurance-ui` with `INSURANCE_API_URL` set to the Insurance API URL. Verify that the Nginx proxy preserves same-origin upload paths and that API CORS/authorization behavior is correct. Deploy each app service with its own least-privilege runtime identity and an explicit concurrency/memory/CPU configuration; tune from synthetic load checks.

## Release gates

Before enabling public demo access:

- GitHub Actions passes all unit, build, browser, Docker Compose build, and integrated smoke jobs.
- Deploy immutable images to a staging revision; check health, OpenAPI, UI routes, API key enforcement, and manifest registration.
- Submit only a synthetic claim, confirm the claim result is persisted in Insurance, and confirm its trace/diagnosis appears in Autopsy.
- Verify an Autopsy outage does not change the Insurance business result.
- Restart or redeploy both services and verify synthetic uploads/artifacts remain available through their GCS mounts.
- Check logs/traces for document text, extracted values, prompts, tokens, and secrets. Confirm buckets are private and service identities cannot read the other app's bucket/database.
- Set billing budgets/alerts, Supabase pause expectations, retention, and a rollback revision before publication.

GitHub Pages is only the static documentation landing page. It cannot host Docker containers, APIs, databases, or the upload UI. This guide is preparation, not evidence that any cloud resources have been provisioned or deployed.
