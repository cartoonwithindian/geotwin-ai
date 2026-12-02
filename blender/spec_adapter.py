"""Adapter for Agent 1's geometry specification.

Agent 1 serves ``geometry.json`` at ``geometry_spec_url`` (see
``docs/AGENT2_INTEGRATION.md``). Its building records use ``building_id``,
``footprint_geojson``/``footprint_enu``, ``height_meters``,
``estimated_height_meters`` and ``interior`` room documents. This module maps
that documented contract onto the internal scene shape used by the generators
without inventing missing facts:

* An unknown height is preserved as ``None``; the building generator renders an
  explicitly "height unknown" flat slab instead of extruding a guessed mass.
* ``floors`` may be ``null`` and is never replaced with a typical storey count.
* Unplaced interior rooms are never positioned; only a count and the documented
  warnings are carried into the model metadata.
* ``footprint_enu`` is already local metres ``[east, north]``; it is mapped to
  the internal ``x=east, z=-north`` frame without a second projection.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

DOCUMENTED_STATUSES = {"verified", "documented", "surveyed"}
PATH_WIDTH_BY_HIGHWAY = {
    "motorway": 12.0,
    "trunk": 10.0,
    "primary": 8.0,
    "secondary": 7.0,
    "tertiary": 6.0,
    "residential": 5.0,
    "unclassified": 4.5,
    "service": 3.5,
    "pedestrian": 2.5,
    "footway": 1.8,
    "path": 1.8,
    "cycleway": 2.0,
}


def looks_like_geometry_spec(data: dict[str, Any]) -> bool:
    """True when the payload is Agent 1's geometry handoff document."""
    if not isinstance(data, dict):
        return False
    buildings = data.get("buildings")
    if not isinstance(buildings, list):
        return False
    if data.get("schema_version") == "1.0.0" and isinstance(data.get("crs"), dict):
        return True
    return any(
        isinstance(building, dict)
        and ("building_id" in building or "footprint_enu" in building or "height_meters" in building)
        for building in buildings
    )


def adapt_geometry_spec(data: dict[str, Any]) -> dict[str, Any]:
    """Return the internal scene input for a geometry specification."""
    adapted: dict[str, Any] = {
        "project_id": data.get("project_id"),
        "model_id": data.get("model_id"),
        "origin": _origin(data),
        "location": _location(data),
        "buildings": [],
        "dataset": {
            "name": "GeoTwin geometry specification",
            "source": "agent-1-geometry-spec",
            "schema_version": data.get("schema_version"),
            "is_sample": False,
        },
        "warnings": [str(warning) for warning in data.get("warnings") or [] if warning],
    }

    for index, building in enumerate(data.get("buildings") or []):
        if isinstance(building, dict):
            adapted["buildings"].append(_building(building, index))

    paths, path_warnings = _paths(data.get("roads") or [])
    adapted["paths"] = paths
    adapted["warnings"].extend(path_warnings)
    return adapted


def _origin(data: dict[str, Any]) -> dict[str, float] | None:
    candidates = [
        data.get("origin"),
        (data.get("crs") or {}).get("origin") if isinstance(data.get("crs"), dict) else None,
        data.get("location") if isinstance(data.get("location"), dict) else None,
    ]
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        lat = _first_finite(candidate.get("lat"), candidate.get("latitude"))
        lon = _first_finite(candidate.get("lon"), candidate.get("longitude"))
        if lat is not None and lon is not None:
            return {"lat": lat, "lon": lon}
    return None


def _location(data: dict[str, Any]) -> dict[str, Any]:
    raw = data.get("location") if isinstance(data.get("location"), dict) else {}
    return {
        "name": raw.get("name") or raw.get("display_name") or "Unnamed location",
        "display_name": raw.get("display_name") or "",
        "lat": _first_finite(raw.get("lat"), raw.get("latitude")),
        "lon": _first_finite(raw.get("lon"), raw.get("longitude")),
        "bbox": raw.get("bbox"),
        "boundary": raw.get("boundary"),
        "confidence": _first_finite(raw.get("confidence")),
        "timezone": raw.get("timezone"),
    }


def _building(building: dict[str, Any], index: int) -> dict[str, Any]:
    building_id = str(building.get("building_id") or building.get("id") or f"building-{index + 1}")
    name = _text(building.get("name")) or "Unnamed building"
    warnings = [str(warning) for warning in building.get("warnings") or [] if warning]

    footprint, coordinate_system = _footprint(building, warnings, name)
    height, height_estimated, height_warning = _height(building)
    if height_warning:
        warnings.append(f"{name}: {height_warning}")

    floors = _integer(building.get("floors"))
    floor_status = _text(building.get("floor_status"), "unknown").lower()
    floors_documented = floors if floors is not None and floor_status in DOCUMENTED_STATUSES else 0

    interior_documents, interior_warnings = _interior(building)
    warnings.extend(interior_warnings)

    sources = []
    for collection in (building.get("height_sources"), building.get("floor_sources")):
        for url in collection or []:
            if isinstance(url, str) and url.strip():
                sources.append({"title": "Source supplied with the geometry specification", "url": url.strip(), "type": "source"})

    status = "missing" if footprint is None else "estimated"
    if not warnings and footprint is not None and height is not None and not height_estimated and floors_documented:
        # The footprint still comes from mapped data, so the massing stays estimated.
        status = "estimated"

    adapted = {
        "id": building_id,
        "name": name,
        "geometry_status": status,
        "coordinate_system": coordinate_system,
        "footprint": footprint,
        "height_m": height,
        "height_estimated": bool(height_estimated),
        "floors_total": floors,
        "floors_documented": floors_documented,
        "floor_height_m": _default_floor_height(building),
        "roof_type": "unknown",
        "confidence": _first_finite(building.get("confidence")),
        "sources": sources,
        "warnings": warnings,
        "interior_documents": interior_documents,
        "attributes": building.get("attributes") if isinstance(building.get("attributes"), dict) else {},
    }
    if building.get("estimated_height_meters") is not None:
        adapted["estimated_height_m"] = _first_finite(building.get("estimated_height_meters"))
    if building.get("height_estimation_basis"):
        adapted["height_estimation_basis"] = str(building.get("height_estimation_basis"))
    return adapted


def _footprint(
    building: dict[str, Any], warnings: list[str], name: str
) -> tuple[dict[str, Any] | None, str]:
    geojson = building.get("footprint_geojson")
    if isinstance(geojson, dict) and geojson.get("type") in {"Polygon", "MultiPolygon"}:
        coordinates = geojson.get("coordinates")
        if isinstance(coordinates, list) and coordinates:
            return geojson, "wgs84"
        warnings.append(f"{name}: the supplied footprint has no coordinates; no geometry was invented.")
    elif geojson is not None:
        warnings.append(f"{name}: the supplied footprint is not a GeoJSON Polygon or MultiPolygon.")

    enu = building.get("footprint_enu")
    local_footprint = _local_footprint_from_enu(enu)
    if local_footprint is not None:
        return local_footprint, "local"
    if geojson is not None:
        warnings.append(f"{name}: no usable footprint was supplied, so no building geometry was invented.")
    return None, "local"


def _local_footprint_from_enu(enu: Any) -> dict[str, Any] | None:
    """Convert ``[[east, north], ...]`` (or MultiPolygon) to the local frame."""
    if not isinstance(enu, list) or not enu:
        return None
    if _is_position(enu[0]):
        # A bare ring: [[east, north], ...]
        rings = _local_rings([enu])
        return {"type": "Polygon", "coordinates": rings} if rings else None
    if _is_position(_at(enu, 0, 0)):
        # A polygon: [[[east, north], ...], ...] (outer ring + optional holes)
        rings = _local_rings(enu)
        return {"type": "Polygon", "coordinates": rings} if rings else None
    if _is_position(_at(enu, 0, 0, 0)):
        # A MultiPolygon: [[[[east, north], ...], ...], ...]
        polygons = []
        for polygon in enu:
            rings = _local_rings(polygon)
            if rings:
                polygons.append(rings)
        return {"type": "MultiPolygon", "coordinates": polygons} if polygons else None
    return None


def _at(value: Any, *path: int) -> Any:
    current = value
    for index in path:
        if not isinstance(current, list) or len(current) <= index:
            return None
        current = current[index]
    return current


def _local_rings(rings: Any) -> list[list[list[float]]]:
    output = []
    for ring in rings if isinstance(rings, list) else []:
        points = []
        for point in ring if isinstance(ring, list) else []:
            if not _is_position(point):
                continue
            east, north = float(point[0]), float(point[1])
            points.append([east, -north])
        if len(points) >= 4 or (len(points) == 3 and points[0] == points[-1]):
            output.append(points)
    return output


def _height(building: dict[str, Any]) -> tuple[float | None, bool, str | None]:
    documented = _first_finite(building.get("height_meters"), building.get("height_m"))
    status = _text(building.get("height_status"), "unknown").lower()
    if documented is not None and documented > 0:
        return documented, status not in DOCUMENTED_STATUSES, None

    estimate = _first_finite(building.get("estimated_height_meters"))
    if estimate is not None and estimate > 0:
        basis = _text(building.get("height_estimation_basis"))
        warning = (
            f"height is an explicit estimate only ({basis})."
            if basis
            else "height is an explicit estimate supplied by the research service."
        )
        return estimate, True, warning

    return (
        None,
        False,
        "no documented height or labelled estimate was supplied; the footprint is shown as a "
        "height-unknown flat placeholder.",
    )


def _interior(building: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    raw = building.get("interior")
    if not isinstance(raw, list) or not raw:
        return [], []
    name = _text(building.get("name")) or str(building.get("building_id") or "building")
    documents: list[dict[str, Any]] = []
    warnings: list[str] = []
    for document in raw:
        if not isinstance(document, dict):
            continue
        rooms = document.get("rooms") if isinstance(document.get("rooms"), list) else []
        corridors = document.get("corridors") if isinstance(document.get("corridors"), list) else []
        placement = _text(document.get("placement"), "unplaced")
        documents.append(
            {
                "document_id": document.get("document_id"),
                "filename": document.get("filename"),
                "placement": placement,
                "room_count": len(rooms),
                "corridor_count": len(corridors),
                "floor_labels": list(document.get("floor_labels") or [])[:20],
                "dimension_policy": document.get("dimension_policy"),
                "warnings": [str(warning) for warning in document.get("warnings") or [] if warning],
            }
        )
        if placement != "placed":
            warnings.append(
                f"{name}: {len(rooms)} documented interior room(s) from {document.get('filename') or 'an authorized document'} "
                "are unplaced; they are listed in metadata but no interior geometry was positioned."
            )
    return documents, warnings


def _paths(roads: Any) -> tuple[list[dict[str, Any]], list[str]]:
    paths: list[dict[str, Any]] = []
    warnings: list[str] = []
    for index, road in enumerate(roads if isinstance(roads, list) else []):
        if not isinstance(road, dict):
            continue
        geometry = road.get("geometry_geojson")
        if not isinstance(geometry, dict) or not geometry.get("coordinates"):
            geometry = _local_line_from_enu(road.get("geometry_enu"))
            local = geometry is not None
        else:
            local = False
        if not geometry:
            continue
        highway = _text(road.get("highway"), "road").lower()
        paths.append(
            {
                "id": f"road-{index + 1}",
                "name": road.get("name") or f"Road {index + 1}",
                "kind": highway,
                "geometry": geometry,
                "coordinate_system": "local" if local else "wgs84",
                "width_m": PATH_WIDTH_BY_HIGHWAY.get(highway, 3.0),
                "status": "estimated",
            }
        )
    if paths:
        warnings.append(
            "Road centre lines come from mapped context data; their rendered widths are estimated "
            "and imply no access or right of way."
        )
    return paths, warnings


def _local_line_from_enu(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, list) or not value:
        return None
    if _is_position(value[0]):
        lines = [value]
    elif isinstance(value[0], list) and value[0] and _is_position(value[0][0]):
        lines = value
    else:
        return None
    converted = []
    for line in lines:
        points = [[float(point[0]), -float(point[1])] for point in line if _is_position(point)]
        if len(points) >= 2:
            converted.append(points)
    if not converted:
        return None
    if len(converted) == 1:
        return {"type": "LineString", "coordinates": converted[0]}
    return {"type": "MultiLineString", "coordinates": converted}


def _default_floor_height(building: dict[str, Any]) -> float | None:
    explicit = _first_finite(building.get("floor_height_m"))
    if explicit is not None and explicit > 0:
        return explicit
    defaults = building.get("defaults")
    if isinstance(defaults, dict):
        value = _first_finite(defaults.get("floor_height_m"))
        if value is not None and value > 0:
            return value
    return None


def _is_position(value: Any) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) >= 2
        and not isinstance(value[0], (list, tuple, dict))
        and not isinstance(value[1], (list, tuple, dict))
        and _first_finite(value[0]) is not None
        and _first_finite(value[1]) is not None
    )


def _first_finite(*values: Any) -> float | None:
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            return number
    return None


def _integer(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number < 0 or number > 300:
        return None
    return number


def _text(value: Any, fallback: str = "") -> str:
    return value.strip() if isinstance(value, str) and value.strip() else fallback
