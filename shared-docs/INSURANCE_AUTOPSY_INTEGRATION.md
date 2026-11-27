# Insurance Pipeline ↔ Pipeline Autopsy integration

This guide connects the Insurance producer to the independent Autopsy diagnosis service using the versioned trace contract and `autopsy-sdk`. It does not give Autopsy access to claim tables, original documents, extracted facts, or the Insurance database.

## Runtime boundary

```text
Insurance UI → Insurance API → Insurance PostgreSQL
                    │
                    ├─ autopsy-sdk + application-owned OpenTelemetry provider
                    │                  │ OTLP/HTTP + API key
                    └──────────────────┴──────────────→ Pipeline Autopsy API → Autopsy PostgreSQL
                                                                                  └→ evidence blob store (E2 only)
```

The two applications and databases stay independently deployable. The Insurance API imports `autopsy_sdk`; it must not import `pipeline-autopsy/autopsy`. Autopsy receives traces, the registered manifest, and only explicitly allowed redacted evidence. Claim decisions remain owned by deterministic Insurance adjudication rules.

## Local integrated stack

From the repository root:

```powershell
Copy-Item .env.example .env
# Edit .env: set distinct, long, URL-safe local database passwords and a long Autopsy API key.
docker compose config
docker compose up --build
```

Open the Insurance UI at `http://localhost:5173`, Insurance API docs at `http://localhost:8000/docs`, and Autopsy UI at `http://localhost:8080/ui/`. The separate databases are `insurance-db` and `autopsy-db`. Manifests register through the one-shot `manifest-register` service. To include Jaeger, start the stack with `--profile jaeger`.

Stop the services with `docker compose down`; named database and artifact/upload volumes remain. To remove demo data deliberately, use `docker compose down --volumes`.

## Separate local application stacks

Each application can also run by itself:

```powershell
cd pipeline-autopsy
Copy-Item .env.example .env
docker compose up --build
```

```powershell
cd insurance-pipeline
Copy-Item .env.example .env
docker compose up --build
```

For the Insurance stack to send traces to a separately running Autopsy service, configure `AUTOPSY_ENDPOINT` with the Autopsy base URL and `AUTOPSY_API_KEY` with the matching server-side key. Leave `AUTOPSY_ENDPOINT` empty to run Insurance without a trace exporter.

## Configuration contract

| Insurance setting | Purpose |
|---|---|
| `AUTOPSY_ENDPOINT` | Autopsy base URL. The exporter appends `/v1/traces`; do not include that path. In the integrated Compose network, use `http://pipeline-autopsy:8080`. |
| `AUTOPSY_API_KEY` | Shared secret for trace ingestion, evidence upload, and manifest registration. Store in a secret manager outside local development. |
| `AUTOPSY_EVIDENCE_LEVEL` | Default `E1`: spans plus checks. E2 must be an explicit privacy-reviewed choice. |
| `AUTOPSY_EVIDENCE_KINDS` | E2 artifact allow-list. Only redacted, approved kinds may be uploaded. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Optional explicit OTLP/HTTP trace endpoint; when set, takes precedence over deriving the endpoint from `AUTOPSY_ENDPOINT`. |
| `DEPLOYMENT_ENVIRONMENT` | Environment label on resource telemetry; never put customer identifiers here. |

Autopsy must use the same key and require API key authentication. Keep `AUTOPSY_REQUIRE_API_KEY=true`. Use HTTPS for any traffic outside a private local/container network. Never put the Autopsy key in a public frontend bundle or GitHub Pages site.

## What the integration emits

- One Insurance claim run is represented as one execution/trace.
- Stages, operations, artifacts, checks, item identifiers, and error classes use the SDK and `pipeline-trace/3` names.
- The Insurance manifest is registered before the first Insurance run so Autopsy can validate stage order, dependencies, and E2 artifact kinds.
- E1 is the default. It sends trace/check metadata without document text or extracted values.
- E2 uploads are opt-in and limited to manifest-allow-listed, redacted artifacts. Hashes do not make sensitive values anonymous.
- Autopsy outage must not alter the claim's business result; telemetry export is best effort.
- Gemini is not required for deterministic adjudication or diagnosis. Template explanations remain the default when no optional LLM key is configured.

## Integration verification sequence

1. Check both databases are distinct and healthy; confirm the Autopsy container has no Insurance DB credentials.
2. Check Autopsy health and confirm both manifests appear in `GET /v1/pipelines` using the API key.
3. Submit a synthetic claim with FakeGemini or approved synthetic extraction fixtures.
4. Confirm the Insurance result is persisted independently of Autopsy's response.
5. Confirm the corresponding run appears in Autopsy and its diagnosis points to a span/artifact observation.
6. Exercise a technical fault, a clean business rejection, and a blocked policy; compare claim outcome and Autopsy diagnosis separately.
7. Run the telemetry privacy test; verify no document text, extracted fact values, claim names, policy numbers, prompts, responses, or secrets appear in spans or logs.
8. Stop Autopsy and repeat a synthetic Insurance run; confirm Insurance still returns its business result and telemetry failure is bounded.

## GitHub Pages and deployed frontends

GitHub Pages publishes the read-only project documentation under `docs/`. It does not host the Insurance or Autopsy application UI/API. The Insurance UI accepts claim files and owner tokens; serve both app frontends with the application host over HTTPS and keep their API URLs same-origin or explicitly allow-listed. Production deployment must also provide durable, access-controlled file and evidence storage.

## Known deployment note

The local Compose files provide durable named volumes for databases, uploaded claim documents, and Autopsy evidence. Managed container hosts may use ephemeral filesystems; deployment must mount durable object storage at the configured storage paths or add an object-storage adapter before accepting uploads. Do not treat a successful container start as proof that files survive redeploy or scale-to-zero.
