# Agent 2 integration guide

This is the contract between Agent 1's research backend and Agent 2's frontend,
Blender worker and viewer. Agent 2 consumes JSON over HTTP and WebSocket; it does
not import Python modules from this repository.

## 1. Non-negotiable rules

1. **Unknown facts are `null`.** Do not substitute `0`, a guessed floor height or
   a placeholder model dimension.
2. **`height_meters` is only a documented or verified height.** If it is `null`,
   the spec may contain `estimated_height_meters`; that value must be labelled
   “estimated” in the UI and the model.
3. **Never infer interior layouts, room dimensions, security layouts, people or
   vehicle positions.** Only explicitly dimensioned authorized-document rooms
   appear in `interior`.
4. **Show attribution.** OSM data requires “© OpenStreetMap contributors”;
   Wikimedia images carry their own licence/author fields.
5. **Do not reinterpret coordinates.** Source GeoJSON is EPSG:4326 with
   `[longitude, latitude]`. The model spec is local ENU metres, `[east, north]`,
   +X east / +Y north / +Z up.

Schemas: [`contracts/`](../contracts/). Human-readable conventions:
[`contracts/README.md`](../contracts/README.md).

## 2. End-to-end flow

```
POST /api/v1/projects                 create project + query
POST /api/v1/projects/{id}/research   start research (202)
WS   /ws/projects/{id}                follow persisted progress
GET  /api/v1/projects/{id}/research   final research report (contract)
GET  /api/v1/projects/{id}/buildings  building records
GET  /api/v1/projects/{id}/geojson    map FeatureCollection
POST /api/v1/models/generate          create geometry/model job
GET  /files/model_jobs/{model_id}/geometry.json   ENU geometry spec
      Agent 2 renders model.glb
POST /api/v1/models/{model_id}/artifacts          upload validated GLB
GET  /api/v1/models/{model_id}                    final model_job contract
```

`POST /models/generate` requires the project to be `researched`, `partial` or
`model_ready` and to have at least one building. A project with no buildings
finishes research as `partial`; model generation returns `409 state_conflict`.

## 3. Authentication and CORS

All mutations and document downloads require an API key:

```http
X-API-Key: <GEOTWIN_API_KEY>
```

or

```http
Authorization: Bearer <GEOTWIN_API_KEY>
```

Read endpoints (project, report, buildings, GeoJSON, model job status, health)
and the progress WebSocket are public in the current deployment. Production
requires `GEOTWIN_API_KEY`; local development may explicitly opt into
unauthenticated writes with `GEOTWIN_ALLOW_INSECURE_DEV=true`.

Browser origins must be listed in `GEOTWIN_CORS_ORIGINS`. Allowed request headers
are `Authorization`, `X-API-Key`, `Content-Type`, `X-Request-ID`.

## 4. Create and research a project

```bash
curl -X POST http://localhost:8000/api/v1/projects \
  -H "X-API-Key: $GEOTWIN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Example University",
    "query": "Example University, London",
    "latitude": 51.5,
    "longitude": -0.12
  }'
```

`latitude`/`longitude` are optional but must be supplied together. Supplying
them confirms the location and avoids ambiguous geocoding.

```bash
curl -X POST http://localhost:8000/api/v1/projects/$PROJECT_ID/research \
  -H "X-API-Key: $GEOTWIN_API_KEY"
```

Response (`202`):

```json
{
  "project_id": "…",
  "status": "researching",
  "research_url": "/api/v1/projects/…/research",
  "status_url": "/api/v1/projects/…/research/status",
  "websocket_url": "/ws/projects/…"
}
```

Starting a second run while one is active returns `409 state_conflict`. A failed
run can be restarted.

### Research report

`GET /api/v1/projects/{id}/research` returns the `research.schema.json` payload:

- `sources` — every source actually consulted, including `kind`, `url`,
  `reliability`, `attribution`, `retrieved_at`.
- `claims` — field-level observations with `status`
  (`verified`/`estimated`/`conflicting`/`unknown`), `confidence`, `source_ids`,
  `snippet`, and candidates where relevant.
- `conflicts` — unresolved or document-preferred disagreements, including all
  candidate values.
- `missing` — fields not established, with `importance`
  (`required_for_model` or `nice_to_have`). Display these; do not fill them.
- `media.images` — licensed Commons records with attribution.
- `media.videos` — permitted YouTube metadata.
- `stats` — counts used for UI summaries.
- `confidence`, `warnings`, `disclaimer`.

### Buildings and map data

`GET /api/v1/projects/{id}/buildings` returns
`{"project_id", "buildings": [...], "count"}` where each item follows
`building.schema.json`.

`GET /api/v1/projects/{id}/buildings?format=geojson` and
`GET /api/v1/projects/{id}/geojson` return a FeatureCollection. Feature
`properties.kind` is `location`, `building` or `road`. Building features include
`building_id`; roads are map context and do not imply access.

`GET /api/v1/buildings/{building_id}` returns a single building wrapper.

## 5. Create a model job

```bash
curl -X POST http://localhost:8000/api/v1/models/generate \
  -H "X-API-Key: $GEOTWIN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "project_id": "'"$PROJECT_ID"'",
    "building_ids": ["optional-building-id"],
    "options": {"auto_render": true}
  }'
```

- Omit `building_ids` to model every building in the project.
- `options` is echoed in the model-job contract and in `geometry.json`.
- If `BLENDER_RUNNER_COMMAND` is configured and `auto_render` is not false, the
  backend starts the worker.

Response (`201`, abbreviated `model_job.schema.json`):

```json
{
  "model_id": "…",
  "project_id": "…",
  "status": "awaiting_worker",
  "progress": 40,
  "stage": "awaiting_worker",
  "units": "meters",
  "crs": {
    "source": "EPSG:4326",
    "model": "local-ENU",
    "origin": {"latitude": 51.5, "longitude": -0.12, "altitude_meters": 0.0}
  },
  "geometry_spec_url": "http://localhost:8000/files/model_jobs/…/geometry.json",
  "model": null,
  "options": {},
  "warnings": [],
  "error": null,
  "created_at": "…",
  "updated_at": "…",
  "completed_at": null
}
```

Job statuses: `queued`, `preparing_geometry`, `awaiting_worker`, `rendering`,
`validating`, `completed`, `failed`. Poll `GET /api/v1/models/{model_id}` or use
the WebSocket.

## 6. Geometry spec for the Blender worker

`geometry.json` is written under `data/model_jobs/<model_id>/` and served at the
`geometry_spec_url`. It is also accompanied by `manifest.json`. Key shape:

```json
{
  "schema_version": "1.0.0",
  "model_id": "…",
  "project_id": "…",
  "created_at": "…",
  "units": "meters",
  "crs": {
    "source": "EPSG:4326",
    "model": "local-ENU",
    "origin": {"latitude": 51.5, "longitude": -0.12, "altitude_meters": 0.0},
    "convention": "+X east, +Y north, +Z up; positions are [east, north] metres.",
    "projection": "Equirectangular approximation around the origin."
  },
  "location": {
    "name": "…",
    "display_name": "…",
    "latitude": 51.5,
    "longitude": -0.12,
    "boundary": null,
    "confidence": 0.9
  },
  "buildings": [
    {
      "building_id": "…",
      "name": "Main Hall",
      "building_type": "university",
      "footprint_geojson": {
        "type": "Polygon",
        "coordinates": [[[-0.1201, 51.4999], [-0.1199, 51.4999], [-0.1199, 51.5001], [-0.1201, 51.5001], [-0.1201, 51.4999]]]
      },
      "footprint_enu": [[[-70.1, -11.1], [70.1, -11.1], [70.1, 11.1], [-70.1, 11.1], [-70.1, -11.1]]],
      "footprint_area_m2": 308.4,
      "floors": 4,
      "floor_status": "estimated",
      "floor_sources": ["https://www.openstreetmap.org/way/1"],
      "height_meters": null,
      "height_status": "unknown",
      "height_sources": [],
      "estimated_height_meters": 12.8,
      "height_estimation_basis": "ESTIMATE ONLY: 4 storeys × 3.2 m/storey. …",
      "confidence": 0.7,
      "attributes": {"osm_tags": {"building": "university"}},
      "interior": []
    }
  ],
  "roads": [
    {
      "name": "College Road",
      "highway": "primary",
      "geometry_geojson": {"type": "LineString", "coordinates": [[-0.1201, 51.5], [-0.1199, 51.5]]},
      "geometry_enu": [[-70.1, 0.0], [70.1, 0.0]]
    }
  ],
  "interior_policy": "Only explicitly dimensioned authorized-document rooms are included. …",
  "defaults": {
    "floor_height_m": 3.2,
    "floor_height_is_estimate": true,
    "missing_height_policy": "Do not extrude a fabricated height without an estimated label."
  },
  "options": {},
  "warnings": []
}
```

### Rendering rules

- Extrude using `height_meters` when it is a number. `height_status` is
  `verified` or `estimated`; preserve the label in the model metadata.
- If `height_meters` is `null` and `estimated_height_meters` is present, you may
  extrude the estimate **only** when the UI/model marks it as an estimate. Use
  `height_estimation_basis` verbatim or a faithful translation.
- If both are `null`, do not invent a height. Render the footprint as an
  explicitly “height unknown” placeholder (e.g. flat slab) and surface the
  `warnings` entry.
- `floors` may be `null`; do not default it to a typical storey count.
- `footprint_enu` is already in metres around the declared origin. Do not apply
  a second projection.
- glTF/GLB is Y-up. Convert from the spec's Z-up ENU with the agreed mapping,
  e.g. `(x, z, -y)`, and document the choice in the exported asset metadata.
- `interior` is a list of verified/dimensioned room specs. Unplaced rooms must
  not be positioned by guessing. Security-sensitive layouts are out of scope.

## 7. Return the GLB

### Option A: backend-managed Blender worker

Set `BLENDER_RUNNER_COMMAND` to an operator-controlled command. The backend runs
it from the repository root with these environment variables:

| Variable | Meaning |
|---|---|
| `GEOTWIN_JOB_DIR` | Job directory containing `geometry.json` and `manifest.json` |
| `GEOTWIN_MODEL_ID` | Model/job ID |
| `GEOTWIN_PROJECT_ID` | Project ID |
| `GEOTWIN_GEOMETRY_SPEC` | Absolute path to `geometry.json` |
| `GEOTWIN_OUTPUT_PATH` | Path the worker must write (`model.glb`) |
| `GEOTWIN_UNITS` | `meters` |

The worker must exit `0` and write the output file. The backend then validates
and publishes it automatically. Timeout: `GEOTWIN_BLENDER_TIMEOUT_S` (default
300 s). The command is never built from user input.

### Option B: Agent 2 uploads the artifact

```bash
curl -X POST http://localhost:8000/api/v1/models/$MODEL_ID/artifacts \
  -H "X-API-Key: $GEOTWIN_API_KEY" \
  -F "file=@model.glb;type=model/gltf-binary"
```

Constraints:

- glTF 2.0 binary (`.glb`), valid header and JSON chunk;
- `asset.version` must be `"2.0"`;
- at least one mesh; buffer/accessor references must be consistent;
- size limit `GEOTWIN_MAX_MODEL_UPLOAD_MB` (default 100 MB);
- upload rejected while the job is `queued`, `preparing_geometry`, `rendering`,
  `validating` or `completed`.

Success (`201`) returns the completed `model_job` contract with:

```json
{
  "status": "completed",
  "progress": 100,
  "stage": "completed",
  "model": {
    "format": "glb",
    "url": "http://localhost:8000/files/models/<project_id>/<model_id>/model.glb",
    "size_bytes": 123456,
    "sha256": "<64 hex chars>",
    "validated": true,
    "validation": {
      "valid": true,
      "errors": [],
      "warnings": [],
      "metadata": {"format": "glb", "asset_version": "2.0", "mesh_count": 1, "vertex_count": 3}
    }
  }
}
```

The public model URL is directly consumable by the viewer. Document uploads are
**not** public; they require the API key through the download endpoint.

## 8. Progress WebSocket

```
ws://localhost:8000/ws/projects/{project_id}?since_seq=<last_seq>
```

On connect the server replays persisted events after `since_seq`, then streams
new events. Send the text `ping` to receive
`{"type":"pong","project_id":"…"}`. Unknown project IDs close with code `4404`.

Event shape (`progress.schema.json`):

```json
{
  "seq": 42,
  "project_id": "…",
  "type": "validation_completed",
  "progress": 90,
  "stage": "validation",
  "message": "Validated 1 building with 0 unresolved conflicts.",
  "data": {"stats": {"building_count": 1}},
  "timestamp": "2026-01-01T00:00:00Z"
}
```

`progress` is monotonic and represents completed work only. Reconnect using the
last `seq`; do not invent progress on the client. Event `type` values include
`research_started`, `location_resolved`, `buildings_identified`,
`web_research_completed`, `video_research_completed`, `images_processed`,
`documents_processed`, `validation_completed`, `geometry_prepared`,
`research_completed`, `research_failed`, `model_queued`, `geometry_ready`,
`model_rendering`, `model_validating`, `model_completed`, `model_failed`.

## 9. Errors

```json
{
  "error": {
    "code": "state_conflict",
    "message": "Research must complete before a model job can be created (current status: created).",
    "details": {}
  }
}
```

| HTTP | `code` | Typical cause |
|---|---|---|
| `400` | `invalid_input` | Malformed value rejected by domain validation |
| `401` | `unauthorized` | Missing/wrong API key |
| `404` | `not_found` | Unknown project, building, document or model job |
| `409` | `state_conflict` | Duplicate research run, duplicate upload, job not ready/completed |
| `413` | `payload_too_large` | Upload over configured limit |
| `415` | `unsupported_media_type` | Non-PDF document or non-GLB artifact |
| `422` | `invalid_input` | Request schema/parameter validation failure |
| `429` | `rate_limited` | Write rate limit exceeded |
| `500` | `internal_error` | Unexpected backend error (logged with request ID) |

Include `X-Request-ID` in bug reports.

## 10. Integration checklist

- [ ] Read the five schemas in `contracts/` and validate incoming payloads.
- [ ] Treat `null` as unknown everywhere; never coerce to `0`.
- [ ] Display `estimated`/`conflicting` labels and the missing-field ledger.
- [ ] Render “© OpenStreetMap contributors” and per-image attribution.
- [ ] Use `geometry_spec_url` / `/files/model_jobs/...` rather than guessing
      file paths.
- [ ] Apply the documented ENU→glTF Y-up conversion.
- [ ] Upload only a validated `model.glb`; handle `409` as “not ready”.
- [ ] Reconnect the WebSocket with the last `seq`.
- [ ] Keep `frontend/`, `blender/` and `viewer/` changes on Agent 2's branch.
