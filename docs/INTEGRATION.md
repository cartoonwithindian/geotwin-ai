# Agent 1 ↔ Agent 2 integration guide

This branch now speaks Agent 1's published contract: the schemas in
[`contracts/`](../contracts), [`docs/AGENT2_INTEGRATION.md`](AGENT2_INTEGRATION.md)
and the live FastAPI service. The client adapts only documented naming
differences; unknown values stay `null` and are labelled in the UI.

## Boundaries

| Concern | Owner |
| --- | --- |
| Location research, source retrieval, confidence scoring | Agent 1 |
| Project/job persistence, API, WebSocket fan-out, asset storage | Agent 1 |
| Interior authorization records and supplied plans | Agent 1 / data owner |
| GeoJSON projection, building geometry, GLB/glTF export | Agent 2 |
| Viewer, hierarchy, floors, layers, provenance UI | Agent 2 |
| Deployment | Joint; see [`DEPLOYMENT.md`](DEPLOYMENT.md) |

## API key

All mutations require `X-API-Key` (or `Authorization: Bearer`) in the current
deployment. Configure it at runtime so it is never baked into the bundle:

```js
window.__GEOTWIN_CONFIG__ = { apiBaseUrl: 'https://api.example.com', apiKey: '…' };
```

or build with `VITE_API_KEY`. Read endpoints and the progress WebSocket are
public in the current deployment. Without a key, writes fail with `401`; the UI
reports that instead of retrying forever.

## REST surface used by the frontend

### `POST /api/v1/projects`

Request (matches `ProjectCreate`, extra fields are rejected):

```json
{ "name": "Example University", "query": "Example University, Delhi" }
```

`latitude`/`longitude` may be supplied together to confirm a place. The response
is the project detail: `project_id`, `name`, `query`, `status`, `stage`,
`progress`, `location_name`, `latitude`, `longitude`, `buildings`, `warnings`.

The client rejects a response without a project id (`invalid_contract`) rather
than inventing one.

### `POST /api/v1/projects/{project_id}/research`

Starts research (`202`); duplicate runs return `409 state_conflict`. The client
then polls `/research/status` while the WebSocket streams the same progress.

```json
{ "project_id": "…", "status": "researching", "progress": 0,
  "stage": "queued", "has_report": false, "error": null }
```

### `GET /api/v1/projects/{project_id}/research`

Final `research.schema.json` payload. The UI reads `sources`, `claims`,
`conflicts`, `missing`, `media`, `confidence`, `warnings` and `disclaimer`.
Missing fields are displayed, never filled.

### `GET /api/v1/projects/{project_id}/buildings`

`{ project_id, buildings, count, attribution }`. Building items follow
`building.schema.json`.

### `POST /api/v1/models/generate`

```json
{ "project_id": "…", "options": {} }
```

Requires a `researched`/`partial`/`model_ready` project with at least one
building; otherwise `409 state_conflict`. Omit `building_ids` to model all.

### `GET /api/v1/models/{model_id}`

The polling source of truth (canonical shape is `model_job.schema.json`):

```json
{
  "model_id": "…",
  "project_id": "…",
  "status": "awaiting_worker",
  "progress": 40,
  "stage": "awaiting_worker",
  "units": "meters",
  "crs": { "source": "EPSG:4326", "model": "local-ENU",
           "origin": { "latitude": 28.6, "longitude": 77.2, "altitude_meters": 0 } },
  "geometry_spec_url": "http://localhost:8000/files/model_jobs/…/geometry.json",
  "model": null,
  "options": {},
  "warnings": [],
  "error": null
}
```

When completed, `model` is `{ "format": "glb", "url": "...", "size_bytes": ...,
"sha256": "...", "validated": true, "validation": {...} }`. The viewer loads
`model.url`; it fetches `geometry_spec_url` for building labels and provenance.

Job statuses: `queued`, `preparing_geometry`, `awaiting_worker`, `rendering`,
`validating`, `completed`, `failed`. `completed` maps to the viewer's `ready`;
the intermediate work states map to `running`.

### `POST /api/v1/models/{model_id}/artifacts`

Optional Agent 2 upload path (`multipart/form-data`, field `file`) for a
validated `model.glb`. The backend validates the glTF header, `asset.version`,
meshes and buffer references before publishing. Do not upload while the job is
`queued`, `preparing_geometry`, `rendering`, `validating` or `completed`.

### Errors

```json
{ "error": { "code": "state_conflict", "message": "…", "details": {} } }
```

The client displays `message` (and legacy `detail`) and preserves `code` and
`status`; `X-Request-ID` is included in bug reports.

## WebSocket progress

Connect to `ws://host/ws/projects/{project_id}?since_seq=<last_seq>`. The client
derives `ws://`/`wss://` from the API origin unless overridden. Events follow
`progress.schema.json`:

```json
{
  "seq": 42, "project_id": "…", "type": "buildings_identified",
  "progress": 25, "stage": "geospatial",
  "message": "Collected 12 building footprints and 3 roads from OpenStreetMap.",
  "data": {}, "timestamp": "2026-01-01T00:00:00Z"
}
```

- `progress` is already 0–100 and monotonic; the client never invents progress.
- Reconnect with the last `seq`; polling continues if the socket is unavailable.
- Event types such as `location_resolved`, `buildings_identified`,
  `validation_completed`, `geometry_ready`, `model_queued`, `model_rendering`,
  `model_completed` and `model_failed` are mapped to the seven viewer steps and
  to the failed state. Heartbeats/`pong` are ignored.

## Geometry specification (Blender worker input)

`geometry.json` is served at `geometry_spec_url` and documented in
[`AGENT2_INTEGRATION.md`](AGENT2_INTEGRATION.md). `blender/spec_adapter.py`
adapts it to the internal scene:

| Spec field | Internal use |
| --- | --- |
| `crs.origin.latitude/longitude` | Local ENU origin (`x` east, `z` south) |
| `footprint_enu` | Already metres `[east, north]`; mapped to `(east, −north)` with no second projection |
| `footprint_geojson` | EPSG:4326, projected once around the origin |
| `height_meters` / `height_status` | Extruded only when present; `estimated` is labelled |
| `estimated_height_meters` + `height_estimation_basis` | Extruded **only** as an explicit estimate |
| both heights `null` | Flat footprint slab, `height_m: null`, `height_unknown: true`, warning |
| `floors` (`int` or `null`) | Never replaced with a typical storey count |
| `interior` documents | Unplaced rooms are **never** positioned; counts and warnings are kept in metadata |
| `roads` | Centre lines rendered as context ribbons; widths are estimated visuals, not access |

### Worker entrypoint

Agent 1 runs the operator-configured `BLENDER_RUNNER_COMMAND` with
`GEOTWIN_GEOMETRY_SPEC`, `GEOTWIN_OUTPUT_PATH`, `GEOTWIN_MODEL_ID`,
`GEOTWIN_PROJECT_ID` and `GEOTWIN_JOB_DIR`. This branch provides
`python3 -m blender.worker` (also usable as `blender -b -P blender/worker.py`),
which exports, validates and copies the GLB to `GEOTWIN_OUTPUT_PATH`, exiting
non-zero on any validation failure so the job is marked failed rather than
publishing a broken model.

Example:

```bash
BLENDER_RUNNER_COMMAND="python3 -m blender.worker"
```

## Viewer and fallback behaviour

- `model.url` loads into Three.js; `geometry_spec_url` supplies building labels
  and provenance when Agent 1 has no Agent 2 metadata document.
- If the GLB is missing or blocked, the viewer builds labelled geometry from the
  returned WGS84 footprints. It never presents that fallback as a validated
  export or as surveyed architecture.
- Interior mode stays locked unless the building carries an explicit
  `interior_authorization.authorized === true` record **and** a document
  reference **and** a floor marked `authorized`/`documented`. Agent 1's unplaced
  room schedules are shown as counts only and are not placed in 3D.
- Sensitive room types are omitted even from authorized plans.

## Integration verification checklist

- [x] `POST /api/v1/projects` uses `{name, query}` and normalises the project detail.
- [x] Research is started and polled; report sources/confidence/warnings reach the UI.
- [x] Model jobs read `model.url` and `geometry_spec_url`, including `awaiting_worker`.
- [x] Geometry specs with `null` height render a flat placeholder with a warning.
- [x] Unplaced interior rooms are not positioned.
- [x] The worker writes a validated `model.glb` to the configured output path.
- [ ] End-to-end run against a live Agent 1 deployment with `BLENDER_RUNNER_COMMAND`.
- [ ] CORS, WebSocket origin and `X-API-Key` verified for the deployed frontend.
