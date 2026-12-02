# Data sources, licences and source policy

GeoTwin AI only uses sources that permit the access pattern implemented here.
Every consulted source is recorded in `research_sources` with its URL, retrieval
time, licence (when known), attribution, reliability and retrieval status.
Claims keep `source_ids` so the UI can trace every factual value back to a
source.

This document is an engineering summary, not legal advice. Re-check provider
terms before a public/commercial launch.

## 1. Provider summary

| Source | Default | Credentials | Adapter | Licence / attribution |
|---|---|---|---|---|
| OpenStreetMap Overpass API | Enabled | None | `sources/overpass.py` | Data © OpenStreetMap contributors, ODbL 1.0 |
| Nominatim (OSM geocoder) | Enabled | None (contact email required) | `sources/nominatim.py` | Geocoding © OpenStreetMap contributors, ODbL 1.0 |
| Wikipedia API | Enabled | None | `sources/mediawiki.py` | CC BY-SA 4.0; attribute “Wikipedia contributors” |
| Wikidata API | Enabled | None | `sources/mediawiki.py` | CC0 1.0 |
| Wikimedia Commons API | Enabled | None | `sources/mediawiki.py` | Per-file licence; artist/credit + licence shown per image |
| Official websites | Enabled | None | `sources/web.py` | Site copyright; only short factual snippets are retained |
| YouTube Data API | Disabled unless key | `YOUTUBE_API_KEY` | `sources/youtube.py` | YouTube Terms of Service; metadata only |
| Google Places / Geocoding | Disabled unless key | `GOOGLE_PLACES_API_KEY`, `GOOGLE_MAPS_API_KEY` | `sources/google.py` | Google Maps Platform Terms of Service |
| Authorized user documents | Enabled | API key for upload | `agents/architecture_agent.py` | User-supplied, permission required |

## 2. OpenStreetMap (Overpass + Nominatim)

**What is used:** building footprints, building tags (`building`, `name`,
`building:levels`, `height`, address tags, selected heritage/architectural
tags), public road centrelines, administrative boundaries, geocoding results.

**Policy:**

- One descriptive `User-Agent` (`GEOTWIN_USER_AGENT`) and contact email
  (`GEOTWIN_CONTACT_EMAIL`) are sent to Nominatim.
- Nominatim is limited to one request every 1.1 s; results are cached only in
  memory for the run. Do not bulk-geocode.
- Overpass requests are serialised with a 2 s minimum interval, bounded by a
  radius (`GEOTWIN_RESEARCH_RADIUS_M`, default 500 m) and a building cap
  (`GEOTWIN_MAX_BUILDINGS`, default 500), and use a single `out geom` query.
- If a public endpoint rate-limits or fails, the run records an explicit warning
  and continues with other sources. It does not silently fall back to a
  different dataset.
- OSM tags are evidence, not ground truth. A mapped `height` remains
  single-source `estimated` until corroborated or confirmed by an authorized
  document.

**Attribution requirement:** display “© OpenStreetMap contributors” wherever
OSM-derived maps, footprints or facts appear. The ODbL also applies to derived
databases; do not present the research record as a replacement for OSM.

## 3. Wikipedia and Wikidata

- Wikipedia infobox/text is parsed conservatively for explicit values only
  (height, floors, completion year, architect, address). A sentence is retained
  as the claim `snippet` for traceability.
- Wikidata statements are read through the public API. Ranks and references are
  not treated as verification by themselves.
- Both are secondary evidence: a single claim is `estimated`; agreement from two
  independent strong sources may become `verified`.
- Do not copy long prose. The UI should link to the article and attribute
  “Wikipedia contributors, CC BY-SA 4.0”. Wikidata is CC0.

## 4. Wikimedia Commons images

- Images are selected near the resolved coordinates and downloaded only when
  licence/attribution metadata is available.
- Each image record stores `license`, `attribution`, source page URL, author or
  credit, and dimensions when available.
- The frontend must show the licence and attribution for every displayed image.
  A missing licence is a reason not to display the image, not a reason to guess.
- OpenCV measurements (edge/line ratios, dominant colours) are labelled as
  derived measurements with low confidence. They are never promoted to
  documented dimensions.

## 5. Official websites and public web pages

- The crawler only visits pages explicitly linked as the official website by
  Nominatim or Wikidata (or discovered same-site “about / architecture /
  buildings” links).
- `robots.txt` is fetched and obeyed. If the policy is unknown or unavailable,
  the page is not fetched.
- Redirects are re-validated. Private, loopback, link-local, metadata and
  non-HTTP(S) targets are blocked (SSRF protection).
- Response size, timeout and page count are capped. Binary/document links are
  not downloaded or parsed from the open web.
- Only short, explicitly stated facts are extracted. No paywall, login,
  access-control or CAPTCHA circumvention; no aggressive crawling.
- Official-site text remains under the site's copyright. Store only the
  necessary snippet and URL, and link back to the source.

## 6. YouTube

- Disabled unless `YOUTUBE_API_KEY` is configured.
- Uses the YouTube Data API for search/list metadata only.
- **No transcript scraping.** No watch-page HTML scraping, no caption
  circumvention. A transcript may be used only if supplied through a permitted
  API or an authorized upload; the default deployment does not configure one.
- Video metadata is context, not an architectural measurement. Claims derived
  from descriptions/titles require corroboration.

## 7. Google Places / Google Maps Platform

- Disabled unless the relevant key is configured.
- Used as an optional fallback geocoder and for place metadata when OSM results
  are insufficient.
- Keys are server-side only and are redacted from logs and error payloads.
- Google terms govern caching, display and attribution. The adapter records
  “Google Maps Platform Terms of Service” and the required attribution; confirm
  current display requirements before launch.
- If the key is absent or the quota is exhausted, the run continues with a
  warning; no key is sent to the browser.

## 8. Authorized architectural documents

- A user must have the right to upload and process the document. The UI should
  state this before upload.
- Accepted formats: PDF (magic-checked), within `GEOTWIN_MAX_UPLOAD_MB`.
- Duplicate content is rejected by SHA-256 per project.
- Files are stored below `GEOTWIN_DATA_DIR/uploads/` and are **not** statically
  mounted. Download requires the API key.
- Text extraction is local (`pypdf`); OCR is not used to guess dimensions.
  Room schedules include only rooms with explicit areas or dimensions.
- Document facts are `verified` only for that building/location and only when
  the extraction is unambiguous. Conflicting secondary values remain visible in
  the conflict record, with the document preferred as
  `preferred_authoritative`.
- Do not upload classified, personal or third-party confidential material
  without authorization.

## 9. Data minimisation, retention and display

- Only source URLs, timestamps, short snippets, structured facts and required
  attribution are persisted. Full web pages are not stored.
- Downloaded Commons images live under `data/images/` and are served from
  `/files/images` with their licence metadata in the research report.
- Runtime data is local to the deployment. Operators are responsible for
  backups, access control and deletion requests.
- Unknown values stay `null`. The API never returns a placeholder measurement to
  make a model look complete.
- This is a research and visualisation aid, not a survey, structural assessment
  or security assessment.

## 10. Failure and offline behaviour

`GEOTWIN_OFFLINE=true` blocks every outbound request. Otherwise, optional source
failures are recorded as warnings and the pipeline continues; only location
resolution and report persistence are critical. Public endpoints may rate-limit
or change schema at any time, so the adapters validate response shapes and
surface errors instead of fabricating fallback data.

## 11. Attribution checklist for Agent 2

- [ ] “© OpenStreetMap contributors” on every map/footprint view.
- [ ] Wikipedia/Wikidata attribution and article links for extracted facts.
- [ ] Per-image licence, author/credit and source link for Commons images.
- [ ] “Estimated” / “conflicting” / “unknown” labels next to affected values.
- [ ] Google/YouTube attribution where their data appears, per provider terms.
- [ ] Missing fields shown as missing, never filled with invented values.
