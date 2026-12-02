# GeoTwin shared data contracts

These JSON Schemas are the integration boundary between Agent 1 (backend /
research) and Agent 2 (3D frontend / Blender). Both agents must consume these
formats rather than inventing parallel structures.

| File | Schema ID | Use |
|---|---|---|
| `location.schema.json` | `https://geotwin.ai/schemas/location.schema.json` | Location + buildings + sources |
| `building.schema.json` | `https://geotwin.ai/schemas/building.schema.json` | One building record |
| `research.schema.json` | `https://geotwin.ai/schemas/research.schema.json` | Claims, conflicts, sources, media |
| `model_job.schema.json` | `https://geotwin.ai/schemas/model_job.schema.json` | 3D job + output |
| `progress.schema.json` | `https://geotwin.ai/schemas/progress.schema.json` | WebSocket event |

Schemas use JSON Schema 2020-12. Cross-schema `$ref`s use the stable
`https://geotwin.ai/schemas/...` IDs and are resolved from the local
`contracts/` directory by `core/contracts.py`; validation is offline-safe.

## Units and coordinate systems

- **Geographic source data:** EPSG:4326 / WGS84, decimal degrees.
- **GeoJSON geometry:** RFC 7946 order — `[longitude, latitude]`, not lat/lon.
- **Distances / heights:** metres (decimal).
- **Building floors:** integer storeys above ground; basement levels may be
  negative; `null` when unknown.
- **Model geometry:** local East-North-Up (ENU) metres relative to the job's
  declared `crs.origin`: `+X` east, `+Y` north, `+Z` up.
- **glTF/GLB:** metres, Y-up as required by glTF. Agent 2 converts from the ENU
  spec (Z-up) to glTF Y-up (e.g. `(x, z, -y)` or an equivalent Blender export).
- **Timestamps:** RFC 3339 UTC with `Z` suffix.
- **Bounding boxes:** `[west, south, east, north]`.

## Null and uncertainty policy

| Value | Meaning |
|---|---|
| `null` | Unknown, absent, or unresolved conflict. Never a placeholder zero. |
| `estimated` | Present but derived/single-source; label it in the UI. |
| `verified` | Authorized document, or corroborated by ≥2 independent reputable sources. |
| `conflicting` | Sources disagree; show the conflict and do not pick silently. |

Rules:

1. Never fabricate a measurement, floor count, architect, date or interior
   layout.
2. Unknown facts are `null`; zero is a real value and must not be used as "no
   data" (except confidence, where `0` means no usable evidence).
3. Estimates must name their basis (e.g. "3.2 m per documented floor").
4. `architectural_documents` lists only documents actually supplied by the
   user/authorized party.
5. Source attribution must be displayed wherever source data appears
   (especially "© OpenStreetMap contributors").

## Confidence

`confidence` is in `[0, 1]` and expresses evidence quality. It is not a
probability of correctness. Formulas are documented in
`core/confidence.py` and are deterministic.

## Progress events

`seq` is monotonically increasing for the project; reconnect with
`/ws/projects/{project_id}?since_seq=<last_seq>` to replay persisted events.
`progress` represents completed work only. A skipped optional source (e.g. no
YouTube key) completes its stage without increasing research certainty.

## Model handoff (summary)

`POST /api/v1/models/generate` returns a `model_job.schema.json` object.

1. Backend writes `geometry.json` + `manifest.json` to
   `data/model_jobs/<model_id>/` and exposes them at `/files/model_jobs/...`.
2. Agent 2's worker (or `BLENDER_RUNNER_COMMAND`) reads the geometry spec and
   writes `model.glb` into the same directory.
3. Backend validates the GLB (header, JSON chunk, buffers, meshes, size, hash)
   and marks the job `completed`.
4. Alternatively, Agent 2 uploads the GLB with
   `POST /api/v1/models/{model_id}/artifacts`.

Full guide: `docs/AGENT2_INTEGRATION.md`.

## Schemas are versioned by `$id`

Additive fields may be introduced in a minor release with a documented changelog.
Breaking changes require a new schema ID path or an explicit version field. Do
not silently reinterpret existing fields.

## Validating schemas

```bash
pytest tests/test_contracts.py -q
```

The backend validates outbound contract payloads with `validate_contract()`.
