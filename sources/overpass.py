"""OpenStreetMap Overpass adapter and geometry parsing.

Data © OpenStreetMap contributors, ODbL 1.0. Raw OSM tags are mapped into the
domain model; missing height/floor tags remain ``None``.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

from core.config import Settings
from core.domain import GeospatialResult, MapBuilding, MapRoad
from core.errors import SourceUnavailableError
from core.geo import (
    geometry_area_m2,
    geometry_centroid,
    linestring_from_points,
    normalize_footprint,
)
from core.rate_limit import OVERPASS_LIMITER
from core.text import parse_floors, parse_height_m
from sources.http import SafeHttpClient

logger = logging.getLogger(__name__)

_RELEVANT_TAG_PREFIXES = (
    "addr:",
    "building",
    "height",
    "min_height",
    "roof:",
    "wikidata",
    "wikipedia",
    "architect",
    "start_date",
    "opening_date",
    "operator",
    "amenity",
    "tourism",
    "office",
    "name",
    "levels",
    "floors",
    "heritage",
)
_ROAD_EXCLUDE = {"footway", "path", "steps", "cycleway", "track", "service", "bridleway"}


def build_query(latitude: float, longitude: float, radius_m: int) -> str:
    """Build a single bounded Overpass query for buildings and public roads."""
    around = f"around:{int(radius_m)},{latitude:.7f},{longitude:.7f}"
    return (
        "[out:json][timeout:40];\n"
        "(\n"
        f'  way["building"]({around});\n'
        f'  relation["building"]({around});\n'
        f'  way["highway"]["highway"!~"^({"|".join(sorted(_ROAD_EXCLUDE))})$"]({around});\n'
        ");\n"
        "out geom;\n"
    )


class OverpassClient:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    async def collect(
        self, latitude: float, longitude: float, *, radius_m: int | None = None
    ) -> GeospatialResult:
        radius = radius_m or self.settings.research_radius_m
        query = build_query(latitude, longitude, radius)
        response = await self.http.request(
            "POST",
            self.settings.overpass_url,
            data=urlencode({"data": query}),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            limiter=OVERPASS_LIMITER,
            max_bytes=40 * 1024 * 1024,
            retries=2,
        )
        if response.status_code >= 400:
            raise SourceUnavailableError(
                f"Overpass returned HTTP {response.status_code}. "
                "The public instance may be rate-limited; retry later."
            )
        payload = response.json()
        elements = payload.get("elements") if isinstance(payload, dict) else None
        if not isinstance(elements, list):
            raise SourceUnavailableError("Overpass returned an unexpected response shape.")
        return parse_overpass_elements(
            elements,
            center=(latitude, longitude),
            max_buildings=self.settings.max_buildings,
        )


def parse_overpass_elements(
    elements: list[dict[str, Any]],
    *,
    center: tuple[float, float],
    max_buildings: int = 500,
) -> GeospatialResult:
    """Convert Overpass elements into validated building/road domain objects."""
    buildings: list[MapBuilding] = []
    roads: list[MapRoad] = []
    warnings: list[str] = []
    for element in elements:
        kind = element.get("type")
        tags = element.get("tags") or {}
        osm_id = element.get("id")
        if not isinstance(osm_id, int):
            continue
        if "building" in tags:
            building = _building_from_element(str(kind), osm_id, element, tags)
            if building is not None:
                buildings.append(building)
        elif "highway" in tags and kind == "way":
            geometry = element.get("geometry") or []
            line = linestring_from_points(
                [[point.get("lon"), point.get("lat")] for point in geometry if point]
            )
            if line is not None:
                roads.append(
                    MapRoad(
                        osm_id=osm_id,
                        name=tags.get("name"),
                        highway=tags.get("highway"),
                        geometry=line,
                    )
                )

    buildings.sort(key=lambda item: geometry_area_m2(item.footprint), reverse=True)
    truncated = len(buildings) > max_buildings
    if truncated:
        warnings.append(
            f"Building result truncated from {len(buildings)} to {max_buildings} "
            "(largest footprints kept)."
        )
        buildings = buildings[:max_buildings]
    return GeospatialResult(
        buildings=buildings, roads=roads, warnings=warnings, truncated=truncated
    )


def _building_from_element(
    kind: str, osm_id: int, element: dict[str, Any], tags: dict[str, Any]
) -> MapBuilding | None:
    warnings: list[str] = []
    if kind == "way":
        raw_geometry = {
            "type": "Polygon",
            "coordinates": [
                [
                    [point.get("lon"), point.get("lat")]
                    for point in element.get("geometry") or []
                    if point
                ]
            ],
        }
    elif kind == "relation":
        raw_geometry = _relation_geometry(element, warnings)
    else:
        return None
    footprint, geometry_warnings = normalize_footprint(raw_geometry)
    warnings.extend(geometry_warnings)
    if footprint is None:
        return None
    centroid = geometry_centroid(footprint)
    floors, floor_note = parse_floors(tags.get("building:levels") or tags.get("levels"))
    if floor_note:
        warnings.append(floor_note)
    height, height_note = parse_height_m(tags.get("height"))
    if height_note:
        warnings.append(height_note)
    if floors is None and tags.get("building:levels") is None:
        warnings.append("Floor count is not mapped in OSM.")
    if height is None:
        warnings.append("Height is not mapped in OSM.")

    address = {
        key.split(":", 1)[1]: str(value)
        for key, value in tags.items()
        if key.startswith("addr:") and ":" in key
    }
    osm_ref = f"{kind}/{osm_id}"
    return MapBuilding(
        osm_type=kind,
        osm_id=osm_id,
        osm_ref=osm_ref,
        name=str(tags["name"])[:300] if tags.get("name") else None,
        building_type=str(tags.get("building")) if tags.get("building") else None,
        footprint=footprint,
        centroid=(
            {"latitude": centroid[0], "longitude": centroid[1], "crs": "EPSG:4326"}
            if centroid
            else None
        ),
        floors=floors,
        height_meters=height,
        address=address,
        tags=_safe_tags(tags),
        warnings=warnings,
    )


def _relation_geometry(element: dict[str, Any], warnings: list[str]) -> dict[str, Any] | None:
    outers: list[list[list[float]]] = []
    inners: list[list[list[float]]] = []
    for member in element.get("members") or []:
        if not isinstance(member, dict) or member.get("type") != "way":
            continue
        geometry = member.get("geometry") or []
        ring = [
            [point.get("lon"), point.get("lat")]
            for point in geometry
            if isinstance(point, dict)
            and point.get("lat") is not None
            and point.get("lon") is not None
        ]
        if len(ring) < 3:
            continue
        role = member.get("role") or "outer"
        (inners if role == "inner" else outers).append(ring)
    if not outers:
        warnings.append("Building relation has no usable outer ring; footprint skipped.")
        return None
    if len(outers) == 1:
        return {"type": "Polygon", "coordinates": [outers[0], *inners]}
    # Assign inner rings to the first outer ring that contains their first vertex.
    from core.geo import point_in_ring

    parts: list[list[list[list[float]]]] = [[outer] for outer in outers]
    for inner in inners:
        for part in parts:
            outer = part[0]
            if point_in_ring(inner[0][1], inner[0][0], outer):
                part.append(inner)
                break
    return {"type": "MultiPolygon", "coordinates": parts}


def _safe_tags(tags: dict[str, Any]) -> dict[str, str]:
    """Keep relevant tags with bounded values (provenance, not bulk storage)."""
    safe: dict[str, str] = {}
    for key, value in tags.items():
        if len(safe) >= 60:
            break
        if any(key == prefix or key.startswith(prefix) for prefix in _RELEVANT_TAG_PREFIXES):
            text = str(value)
            if len(text) <= 500:
                safe[key] = text
    return safe
