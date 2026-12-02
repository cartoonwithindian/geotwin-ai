# Architecture

GeoTwin AI is a single-process FastAPI backend that turns a place name into a
provenance-preserving research record and a geometry job for a Blender worker.
This document describes the implemented system, its boundaries and the rules
that keep it from inventing architectural facts.

## 1. Ownership boundary

| Owner | Directories | Responsibility |
|---|---|---|
| Agent 1 | `agents/`, `backend/`, `core/`, `database/`, `contracts/`, `sources/`, `tests/`, `docs/`, deployment files | Research, persistence, APIs, contracts, validation, model-job lifecycle |
| Agent 2 | `frontend/`, `blender/`, `viewer/`, 3D geometry implementation | UI, Blender reconstruction, viewer |

The only cross-agent interfaces are the JSON Schemas in `contracts/`, the REST
API and the WebSocket progress stream. Agent 2 never needs to import Python
modules from this repository. See [AGENT2_INTEGRATION.md](AGENT2_INTEGRATION.md).

## 2. Runtime topology

```
Browser / Agent 2 frontend
        │  REST (JSON + uploads)          WebSocket (/ws/projects/{id})
        ▼                                        ▼
FastAPI app (backend/main.py)
  ├─ middleware: request ID, security headers, CORS, trusted hosts
  ├─ API routers: projects, documents, models, health
  ├─ task registry (background jobs)
  ├─ WebSocket manager (replay + fan-out)
  └─ static artifacts: /files/models, /files/model_jobs, /files/projects, /files/images
        │
        ▼
LangGraph orchestrator (agents/orchestrator.py)
  resolve_location → geospatial → web_research → video → images
  → documents → validation → geometry → finalize
        │
        ├─ agents/*       one responsibility per module
        ├─ sources/*      polite adapters around one SafeHttpClient
        ├─ core/*         settings, domain models, contracts, geo/text math
        └─ database/*     SQLAlchemy models, sessions, repositories
```

SQLite is the default store. `DATABASE_URL` switches to PostgreSQL without
changing model code. Runtime files live under `GEOTWIN_DATA_DIR` (`./data` by
default) and are not committed.

## 3. Research pipeline

The graph is intentionally linear and deterministic. Nodes persist their output
**before** emitting progress, so a WebSocket client never observes progress that
is not backed by stored data.

| Stage | Agent | Critical? | Output |
|---|---|---|---|
| Location resolution | `GeospatialAgent.resolve` | Yes | `locations` row, confidence, source record |
| Geospatial collection | `GeospatialAgent.collect` | Best effort | `buildings`, roads in `locations.roads`, footprint claims |
| Web research | `ResearchAgent` | Best effort | Wikipedia/Wikidata/official-site/Google/Commons claims |
| Video | `VideoAgent` | Best effort | Permitted YouTube metadata |
| Images | `ImageAgent` | Best effort | Commons image records + conservative visual measurements |
| Documents | `ArchitectureAgent` | Best effort | PDF text facts, room schedule, interior spec |
| Validation | `ValidationAgent` | Yes | Resolved claims, conflicts, missing-field ledger, report |
| Geometry | `GeometryAgent` | Best effort | Local ENU `geometry.json`, `location.geojson` |
| Finalize | Orchestrator | Yes | Project status `researched`/`partial`, progress 100 |

A critical failure (location resolution, report persistence) marks the project
`failed`, emits `research_failed`, and re-raises to the background task. Optional
source failures become explicit warnings and the run continues. A project with
no buildings finishes as `partial`, never as fully researched.

The LangGraph state is `ResearchState` (`agents/orchestrator.py`). Agent
construction is centralised in `agents/factory.py`; tests inject a fake
`AgentSuite` through `suite_factory` so no test performs public network access.

## 4. Persistence

SQLAlchemy 2.0 declarative models (`database/models.py`):

| Table | Purpose |
|---|---|
| `projects` | Project metadata, status/stage/progress, seed coordinates, research summary |
| `locations` | Resolved place, coordinates, bbox, boundary, roads, attribution |
| `buildings` | Footprint, centroid, floors/height with per-field provenance, OSM tags, linked documents |
| `research_sources` | Every source actually consulted, with licence/attribution and reliability |
| `research_reports` | Latest research contract snapshot for the project |
| `architectural_documents` | Authorized uploads, hash, processing status, extracted facts |
| `model_jobs` | Geometry/model job state, options, warnings, error |
| `generated_models` | Validated GLB metadata, hash, URL, validation result |
| `agent_tasks` | Agent-task records, with start/finish helpers on `ProgressReporter` |
| `validation_reports` | Validation summary persisted for audit |
| `progress_events` | Ordered progress event log used for WebSocket replay |

Project statuses: `created`, `researching`, `researched`, `partial`,
`model_ready`, `failed`. Model-job statuses: `queued`, `preparing_geometry`,
`awaiting_worker`, `rendering`, `validating`, `completed`, `failed`. Progress
stages: `queued`, `location`, `web_research`, `geospatial`, `video`, `images`,
`documents`, `validation`, `geometry`, `model`, `completed`, `failed`.

### Data that must never be fabricated

- `Building.height_meters` and `Building.floors` are `null` when unknown or when
  an unresolved conflict exists. Estimates live in separate provenance fields
  and in the geometry spec's `estimated_height_meters`.
- A conflicting name is stored as `null`; the candidates remain in the report.
- `architectural_documents` contains only files the user actually supplied.
- Room schedules contain only explicitly dimensioned rooms. No OCR guessing is
  promoted to fact.

## 5. Provenance and confidence

Every external observation becomes a `Claim` with `subject_type`, `subject_id`,
`field`, `value`, `status`, `confidence`, `source_ids` and an optional snippet.
`ValidationAgent` applies the policy:

- authorized document → `verified` (document value wins over secondary values,
  but the conflict is still recorded as `preferred_authoritative`);
- two independent strong public sources agreeing → `verified`;
- one secondary source → `estimated`;
- disagreement without a document → `conflicting` and the factual value is
  `null`;
- no evidence → `unknown`/`null`.

Confidence in `[0, 1]` is an evidence score, not a probability or a survey
measurement. It is deterministic and lives in `core/confidence.py`. The
missing-field ledger (`required_for_model` vs `nice_to_have`) is exposed in the
research contract so the frontend can show what is absent instead of filling it
in.

## 6. Security model

- **Write authentication:** API key via `Authorization: Bearer` or `X-API-Key`.
  Enforced with `Depends(require_write_access)` on every mutation. Document
  downloads use `Depends(require_api_key)` and are not statically mounted.
- **Production:** `GEOTWIN_ENV=production` requires `GEOTWIN_API_KEY` and forbids
  `GEOTWIN_ALLOW_INSECURE_DEV=true`; startup fails otherwise.
- **Uploads:** size caps, PDF magic check, sanitised filenames, SHA-256 duplicate
  detection, storage confined below the data directory.
- **Outbound HTTP:** one hardened client (`sources/http.py`) with scheme/host
  validation, DNS resolution checks, private/link-local/loopback/metadata IP
  blocking, redirect re-validation, response-size caps, timeouts, bounded
  retries, optional robots.txt enforcement and per-provider rate limiters.
- **Offline mode:** `GEOTWIN_OFFLINE=true` blocks all outbound requests, which is
  also how the test suite runs.
- **Secrets:** keys are read from the environment, never returned by health or
  contract payloads. `.env` is git-ignored.

## 7. Progress and WebSockets

`ProgressReporter` writes a `progress_events` row first and only then calls the
WebSocket manager. The manager serialises replay and subscription under a
per-project lock, so events cannot slip between them. Clients reconnect with
`?since_seq=<last_seen_seq>` and receive persisted events in order. Progress is
emitted only when a stage actually completes or produces a finding; there is no
timer-driven progress.

## 8. Model-job lifecycle

1. `POST /api/v1/models/generate` creates a `ModelJob` and checks the project is
   `researched`, `partial` or `model_ready`.
2. `GeometryAgent.prepare` writes `geometry.json` and `manifest.json` under
   `data/model_jobs/<model_id>/`; the job becomes `awaiting_worker`.
3. Either `BLENDER_RUNNER_COMMAND` runs the worker (job `rendering` →
   `validating`), or Agent 2 uploads the GLB.
4. `POST /api/v1/models/<id>/artifacts` validates the GLB and records a
   `GeneratedModel`; the job becomes `completed` and the project `model_ready`.
5. The response is validated against `contracts/model_job.schema.json`.

The GLB validator checks the 12-byte header, declared length, JSON chunk,
`asset.version == "2.0"`, buffer/accessor consistency, at least one mesh, and
embedded binary data. It does not replace Agent 2's own mesh-quality checks.

## 9. Deployment and scaling limits

- `Dockerfile` + `docker-compose.yml` run the API with a persistent `data/`
  volume.
- The schema is created at startup (`Base.metadata.create_all`) for this MVP.
  Add Alembic migrations before multi-node or rolling deployments.
- In-process rate limiting, task registry and WebSocket fan-out assume one
  process. Move to Redis/PostgreSQL and a shared task queue before horizontal
  scaling.
- SQLite writes are serialised; keep `GEOTWIN_MAX_BUILDINGS` and upload sizes
  modest for the default deployment.
- No geometry is fabricated to compensate for missing data. Coverage and detail
  depend on what OpenStreetMap and authorized documents actually contain.

## 10. Testing

`pytest` runs against a temporary SQLite database and temporary data directory
with `GEOTWIN_OFFLINE=true`. All external integrations are replaced by fakes or
`httpx.MockTransport`. Coverage includes contracts, geo/text parsing, OSM
parsing, validation policy, geometry/ENU output, GLB validation, SSRF/path
security, all HTTP APIs, WebSocket replay, auth enforcement and the full
LangGraph pipeline including failure recovery.
