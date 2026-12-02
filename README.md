# GeoTwin AI

AI-powered geographic research and 3D digital-twin reconstruction.

GeoTwin AI accepts a location name (a college, university, office, campus,
monument or public institution), researches only permitted public sources and
authorized documents, produces provenance-preserving geographic/architectural
data, and prepares geometry jobs for a Blender-based reconstruction pipeline.

> **Core rule:** verified, estimated, conflicting and unknown information are
> distinct. Missing facts are `null`. The system never invents architectural
> facts to fill a 3D model.

**Repository owner (this branch):** Agent 1 — backend, AI orchestration, research
pipeline, APIs, database, validation, deployment.
**Separate owner:** Agent 2 — `frontend/`, `blender/`, `viewer/`, 3D geometry.

---

## Status

| Phase | Scope | Status |
|---|---|---|
| 1 | Repository, structure | ✅ |
| 2 | Architecture + shared JSON contracts | ✅ |
| 3 | FastAPI core, database, auth, uploads | ✅ |
| 4 | Research agents (web, video, images, documents) | ✅ |
| 5 | Geospatial integration (Nominatim, Overpass/OSM) | ✅ |
| 6 | Validation, conflicts, provenance, confidence | ✅ |
| 7 | WebSocket live progress | ✅ |
| 8 | Model jobs, GLB validation, export | ✅ |
| 9 | Tests (95 passing, offline) | ✅ |
| 10 | Agent 2 integration guide + deployment | ✅ |

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md),
[`docs/AGENT2_INTEGRATION.md`](docs/AGENT2_INTEGRATION.md) and
[`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md).

---

## Quick start

```bash
git clone https://github.com/cartoonwithindian/geotwin-ai.git
cd geotwin-ai
cp .env.example .env
# Set GEOTWIN_API_KEY (or keep GEOTWIN_ALLOW_INSECURE_DEV=true locally)
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
uvicorn backend.main:app --reload
```

- API docs: <http://localhost:8000/docs>
- Health: <http://localhost:8000/api/v1/health>
- Tests: `pytest -q`
- Runtime-only install: `pip install -r requirements.txt`
- Optional Blender worker: set `BLENDER_RUNNER_COMMAND` (see integration guide)

Python 3.12+ is required. Runtime data (SQLite DB, uploads, generated files)
goes to `./data/` and is git-ignored.

### Authentication

Escaping authentication misconfiguration:

- In production (`GEOTWIN_ENV=production`), `GEOTWIN_API_KEY` is mandatory and
  `GEOTWIN_ALLOW_INSECURE_DEV` must be false, enforced at startup.
- Local development may explicitly set `GEOTWIN_ALLOW_INSECURE_DEV=true`.
- Write requests use `Authorization: Bearer <key>` or `X-API-Key: <key>`.
- Read requests are public in the current deployment. Uploaded document
  downloads and all mutations require the key.

```bash
curl -X POST http://localhost:8000/api/v1/projects \
  -H "Authorization: Bearer $GEOTWIN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Example University","query":"Example University, City"}'
```

---

## API surface

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/projects` | ✅ | Create a research project |
| GET | `/api/v1/projects/{id}` | — | Project detail + counts |
| POST | `/api/v1/projects/{id}/research` | ✅ | Start/restart research |
| GET | `/api/v1/projects/{id}/research` | — | Latest research report |
| GET | `/api/v1/projects/{id}/buildings` | — | Building list (`?format=geojson`) |
| GET | `/api/v1/projects/{id}/geojson` | — | Location + building FeatureCollection |
| POST | `/api/v1/projects/{id}/documents` | ✅ | Upload authorized PDF/floor plan |
| GET | `/api/v1/projects/{id}/documents` | — | List documents |
| POST | `/api/v1/projects/{id}/documents/{doc_id}/process` | ✅ | Extract documented facts |
| GET | `/api/v1/projects/{id}/documents/{doc_id}/download` | ✅ | Download the original |
| GET | `/api/v1/buildings/{id}` | — | Building + provenance |
| POST | `/api/v1/models/generate` | ✅ | Create a geometry/model job |
| GET | `/api/v1/models/{id}` | — | Job status and model URL |
| POST | `/api/v1/models/{id}/artifacts` | ✅ | Agent 2 uploads `model.glb` |
| GET | `/api/v1/health` | — | Liveness/readiness + provider flags |
| WS | `/ws/projects/{id}?since_seq=N` | — | Live progress + replay |

Errors share the shape
`{"error":{"code":"...","message":"...","details":{...}}}`.

---

## Architecture

```
FastAPI (backend/)
   │  REST + WebSocket, API-key auth, upload limits, rate limits
   ├── LangGraph orchestrator (agents/orchestrator.py)
   │     resolve → web research → geospatial → video → images
   │     → authorized documents → validation → geometry → complete
   ├── agents/         one module per responsibility
   ├── sources/        permitted adapters (Nominatim, Overpass, MediaWiki, ...)
   ├── core/           domain models, contracts, geo math, confidence
   ├── database/       SQLAlchemy 2.0 models + sessions (SQLite → PostgreSQL)
   └── contracts/      JSON Schema shared with Agent 2
```

Progress is persisted (`progress_events`) and broadcast over WebSocket. It is
emitted only after a stage actually completes or produces a finding.

### Data sources

Enabled without credentials: OpenStreetMap Overpass API, Nominatim, Wikipedia,
Wikidata, Wikimedia Commons. Optional, enabled by key: Google Places/Google Maps
Platform, YouTube Data API. Authorized user PDFs are processed locally.

- No scraping of restricted services; no access-control bypassing.
- Nominatim is rate-limited to ≤1 request/second with a descriptive
  `User-Agent`; Overpass requests are serialised.
- Public web pages are fetched only when discovered from geocoder/Wikidata
  metadata, with robots.txt checks, SSRF protection, size/time caps.
- YouTube transcripts are only accepted through permitted APIs or user-supplied
  material; the implementation does not scrape captions.
- Images are limited to Wikimedia Commons with license/attribution metadata.

### Evidence policy

| Status | Use |
|---|---|
| `verified` | Authorized architectural document, or ≥2 independent reputable sources agreeing |
| `estimated` | Single secondary source, mapped data, or derived measurement |
| `conflicting` | Sources disagree; factual output is `null` unless a document value wins |
| `unknown` | No evidence; output is `null` |

Confidence is an evidence score (see `core/confidence.py`), not a claim of
real-world truth. Every claim carries source IDs and a short snippet.

---

## Contracts

Shared JSON Schemas in [`contracts/`](contracts/):

- `location.schema.json`
- `building.schema.json`
- `research.schema.json`
- `model_job.schema.json`
- `progress.schema.json`

Coordinates are WGS84 (`EPSG:4326`), GeoJSON positions are
`[longitude, latitude]`; heights/distances are metres; floors are integer
storeys. The 3D model uses local ENU metres with +X east, +Y north, +Z up.
Unknown factual values are `null`. Full conventions:
[`contracts/README.md`](contracts/README.md).

`python -m pytest tests/test_contracts.py` validates the schemas and rejects
malformed/fabricated values.

---

## Research pipeline

1. **Location resolution** — Nominatim forward/reverse geocoding, OSM boundary.
2. **Web research** — Wikipedia/Wikidata structured facts, official-site pages
   with conservative explicit-fact extraction.
3. **Geospatial** — Overpass building footprints and roads, GeoJSON export.
4. **Video** — YouTube metadata only when an API key is configured.
5. **Images** — Wikimedia Commons licensing + OpenCV visual measurements.
6. **Architecture** — local PDF text extraction, room schedules, documented
   attributes; no OCR guessing is persisted as fact.
7. **Validation** — conflict detection, corroboration, missing-field ledger.
8. **Geometry** — local ENU spec for Agent 2, with explicit dimension status.

## Testing

```bash
pip install -r requirements.txt
pytest -q
```

Tests use an isolated SQLite file and mocked source adapters; no test reaches
the public internet. See `tests/conftest.py`.

## Deployment

```bash
cp .env.example .env
# For production: GEOTWIN_ENV=production, a strong GEOTWIN_API_KEY,
# and GEOTWIN_ALLOW_INSECURE_DEV=false.
docker compose up --build -d
docker compose ps
curl http://localhost:8000/api/v1/health
```

The compose file keeps SQLite, uploads and generated artifacts on the
`geotwin-data` volume (`/app/data`). Back up that volume. If you mount a host
directory instead, make it writable by UID `10001` (the container user).

Production checklist:

- terminate TLS at a reverse proxy and forward HTTP + WebSocket upgrades;
- set `GEOTWIN_ENV=production`, `GEOTWIN_API_KEY`, and disable insecure dev;
- set `GEOTWIN_PUBLIC_BASE_URL` to the public origin so artifact URLs are valid;
- restrict `GEOTWIN_CORS_ORIGINS` and `GEOTWIN_TRUSTED_HOSTS` to your domains;
- set a real `GEOTWIN_USER_AGENT` and `GEOTWIN_CONTACT_EMAIL` for Nominatim;
- keep `data/` and `.env` out of version control and off public backups;
- put the API behind request-size/time limits at the proxy as well.

SQLite is the initial store; `DATABASE_URL` is the single switch to PostgreSQL.
The schema is created at startup for this MVP; migrations should move to Alembic
before multi-node production use. The in-process rate limiter, task registry and
WebSocket fan-out also assume one process.

## Known limitations

- Research quality is bounded by source coverage. OSM often lacks height,
  floor counts and interiors; those values remain `null`.
- PDF extraction uses text-layer parsing, not OCR. Scanned drawings without a
  text layer produce no facts rather than guessed dimensions.
- Image/video analysis is metadata/measurement support, not photogrammetry.
- The geometry handoff is a spec plus a validated GLB; reconstruction quality
  and viewer behaviour belong to Agent 2.
- Read APIs are public in this deployment. Add read auth if the data is
  sensitive.
- SQLite, the in-process limiter, the task registry and WebSocket fan-out are
  single-node. Add PostgreSQL/Alembic and a shared queue before scaling out.

## Ownership boundaries

Agent 1 owns `agents/`, `backend/`, `core/`, `database/`, `contracts/`,
`sources/`, `tests/`, `docs/`, deployment files and this README. Agent 2 owns
`frontend/`, `blender/`, `viewer/` and 3D geometry implementation. Do not modify
Agent 2's directories from this branch. Integration happens through the shared
contracts and the model-job artifact endpoint.

## License

Code: MIT. Source data retains its own licenses; required attributions are
stored per source and returned with API payloads. See
[`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md).
