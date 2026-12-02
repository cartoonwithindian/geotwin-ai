---
name: GeoTwin AI
description: Work on the GeoTwin AI repository — FastAPI backend, LangGraph research pipeline, provenance and confidence contracts, OSM/MediaWiki/YouTube/Google sources, SQLite persistence, WebSocket progress, Blender model-job handoff, tests, and deployment. Use when modifying, reviewing, debugging, or extending GeoTwin AI or its Agent 1 / Agent 2 boundary.
---

# GeoTwin AI

GeoTwin AI turns a place name into a provenance-preserving research record and
a geometry job for a Blender-based digital-twin pipeline. The core rule is that
verified, estimated, conflicting and unknown information stay distinct. Missing
facts are `null`; the system never invents architectural facts to make a model
look complete.

All paths below are from the repository root. Read `README.md`,
`docs/ARCHITECTURE.md`, `docs/DATA_SOURCES.md`, `docs/AGENT2_INTEGRATION.md` and
`contracts/README.md` before making non-trivial changes.

## Ownership boundary

| Owner | Directories | Responsibility |
|---|---|---|
| Agent 1 | `agents/`, `backend/`, `core/`, `database/`, `contracts/`, `sources/`, `source/`, `tests/`, `docs/`, deployment files | Research, persistence, APIs, contracts, validation, model-job lifecycle |
| Agent 2 | `frontend/`, `blender/`, `viewer/`, 3D geometry implementation | UI, Blender reconstruction, viewer |

Do not modify Agent 2's directories or 3D geometry files while working on the
backend. Cross-agent work is done through the JSON Schemas in `contracts/`, the
REST API and the WebSocket progress stream. Agent 2 must not import Python
modules from this repository.

`source/` (singular) contains standalone downloader utilities. It is separate
from `sources/` (plural), which contains the permitted research adapters used by
the pipeline.

## Repository map

- `backend/main.py` — FastAPI app, middleware, routers, static artifact mounts.
- `backend/api/` — projects, documents, models, health endpoints.
- `backend/services/` — project, research, document, model and storage services.
- `backend/ws/` — progress WebSocket manager and routes.
- `agents/orchestrator.py` — LangGraph graph and `ResearchState`.
- `agents/factory.py` — central agent construction; tests inject a fake suite.
- `sources/` — polite adapters for OSM, Nominatim, MediaWiki, official sites,
  YouTube and Google, all around `sources/http.py`.
- `core/` — settings, domain models, contracts, provenance, confidence, geo and
  text helpers, security.
- `database/` — SQLAlchemy models, sessions and repositories.
- `contracts/` — shared JSON Schemas and coordinate/null conventions.
- `tests/` — offline test suite with fake adapters and `httpx.MockTransport`.
- `docs/` — architecture, source policy and Agent 2 integration guide.

## Non-negotiable data rules

1. **Unknown is `null`.** Never use `0`, a guessed floor height or a placeholder
   dimension as "no data". Zero is a real value.
2. **Preserve provenance.** Every external observation is a claim with
   `source_ids`, `status`, `confidence` and a short `snippet`. Do not strip
   attribution.
3. **Respect evidence status.** `verified` means an authorized document or at
   least two independent reputable sources agreeing; `estimated` is a single
   secondary source or derived measurement; `conflicting` keeps candidates and
   leaves the factual value `null` unless an authorized document wins;
   `unknown` has no evidence.
4. **Do not fabricate interiors or geometry.** Only explicitly dimensioned rooms
   from authorized documents appear in `interior`. No OCR guessing is promoted
   to fact.
5. **Coordinates.** Source data is EPSG:4326; GeoJSON positions are
   `[longitude, latitude]`; model geometry is local ENU metres with `+X` east,
   `+Y` north, `+Z` up. glTF/GLB is Y-up and is Agent 2's conversion.
6. **Show attribution.** OSM-derived maps and facts require
   "© OpenStreetMap contributors"; Wikimedia images require their per-file
   licence and author/credit.

## Research pipeline

The graph is linear and deterministic:

`resolve_location` → `geospatial` → `web_research` → `video` → `images` →
`documents` → `validation` → `geometry` → finalize.

- Location resolution and report persistence are critical. A critical failure
  marks the project `failed`, emits `research_failed` and re-raises.
- Optional source failures become explicit warnings; the run continues.
- A project with no buildings finishes as `partial`, never as fully researched.
- Progress is persisted before it is broadcast. Reconnect with
  `/ws/projects/{id}?since_seq=<last_seen_seq>` for ordered replay.

Project statuses: `created`, `researching`, `researched`, `partial`,
`model_ready`, `failed`.

## API and model handoff

- Mutations and document downloads require `Authorization: Bearer <key>` or
  `X-API-Key: <key>`. Reads and the progress WebSocket are public in the current
  deployment.
- Production (`GEOTWIN_ENV=production`) requires `GEOTWIN_API_KEY` and forbids
  `GEOTWIN_ALLOW_INSECURE_DEV=true`.
- `POST /api/v1/projects/{id}/research` starts research; a second active run
  returns `409 state_conflict`.
- `POST /api/v1/models/generate` requires a `researched`, `partial` or
  `model_ready` project with at least one building. The backend writes
  `geometry.json` and `manifest.json`; Agent 2 renders and uploads `model.glb`,
  or `BLENDER_RUNNER_COMMAND` runs the worker.
- Model-job statuses: `queued`, `preparing_geometry`, `awaiting_worker`,
  `rendering`, `validating`, `completed`, `failed`.
- Validate outbound payloads with `validate_contract()` and keep schema changes
  additive. Unknown fields must not be silently reinterpreted.

## Source policy

Permitted by default: OpenStreetMap Overpass, Nominatim, Wikipedia, Wikidata,
Wikimedia Commons and official websites discovered from geocoder/Wikidata
metadata. Optional and key-gated: YouTube Data API and Google Places/Maps
Platform. Authorized user PDFs are processed locally.

- No scraping of restricted services and no access-control bypass.
- No YouTube transcript scraping or caption circumvention; metadata only through
  the permitted API.
- New outbound access must go through `sources/http.py` with scheme/host
  validation, DNS/IP checks, redirect re-validation, size/time caps, retries,
  robots.txt enforcement where applicable and rate limiting.
- `GEOTWIN_OFFLINE=true` blocks all outbound requests; the test suite runs this
  way. Do not add tests that reach the public internet.
- A new source needs an adapter, a `docs/DATA_SOURCES.md` entry, attribution and
  tests before it is used by an agent.

### Standalone downloaders

`source/dailymotion_downloader.py` (yt-dlp) and
`source/instagram_downloader.py` (Instaloader) are manual utilities, not part of
the permitted research adapters. They may accept cookies or a login session.
Use them only for content you own or are authorized to download, and never to
bypass paywalls, private-account controls, login requirements, rate limits or
platform terms. Do not wire them into `agents/` or the API without an explicit
policy review and documentation update. See `source/README.md`.

## Commands

```bash
# Setup
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

# Verify (run before claiming a change is complete)
pytest -q
ruff check .
ruff format --check .

# Contract-only check
python -m pytest tests/test_contracts.py -q

# Development server
uvicorn backend.main:app --reload

# Container deployment
cp .env.example .env
docker compose up --build -d
curl http://localhost:8000/api/v1/health
```

Runtime data (SQLite database, uploads, images, generated models) lives under
`GEOTWIN_DATA_DIR` (`./data` by default) and is git-ignored. The schema is
created with `Base.metadata.create_all`; add Alembic migrations before
multi-node or rolling deployments. Rate limiting, the task registry and
WebSocket fan-out are in-process and assume one worker.

## Change workflow

1. Check `git status`, the current branch and recent history before editing.
   Backend work belongs on `agent-1/backend`; do not rewrite Agent 2's branch.
2. Make the smallest change that preserves the existing layering: API →
   service → agent/source → core/database. Keep one responsibility per module.
3. Add or update offline tests for behavior changes. Use the existing fake
   `AgentSuite` and `httpx.MockTransport` patterns; do not hit the network.
4. Run `pytest -q`, `ruff check .` and `ruff format --check .`.
5. Update the relevant docs and, for contract changes, `contracts/README.md`.
   Never weaken authentication, SSRF protection, upload limits, robots.txt
   handling or the null/uncertainty policy to make a test pass.
6. Commit with a conventional message. Do not force-push shared branches.

## Reference documents

- `README.md` — quick start, API surface, status.
- `docs/ARCHITECTURE.md` — topology, persistence, security, model lifecycle.
- `docs/DATA_SOURCES.md` — provider policy, licensing and attribution.
- `docs/AGENT2_INTEGRATION.md` — REST/WebSocket handoff and geometry spec.
- `contracts/README.md` — coordinate systems, null policy and schema list.
- `source/README.md` — standalone downloader policy.
