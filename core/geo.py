"""Geospatial math and GeoJSON helpers.

Coordinate convention: EPSG:4326, positions are [longitude, latitude] per RFC
7946. Distances are metres. Local ENU coordinates are used only for geometry
specifications, not for persisted source data.
"""

from __future__ import annotations

import math
from typing import Any

EARTH_RADIUS_M = 6_378_137.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 points in metres."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def local_enu(
    latitude: float, longitude: float, origin_lat: float, origin_lon: float
) -> tuple[float, float]:
    """Approximate local east/north metres relative to an origin.

    Equirectangular projection is accurate to well under a metre over a campus
    (a few kilometres). The model contract documents this approximation.
    """
    east = (
        math.radians(longitude - origin_lon) * math.cos(math.radians(origin_lat)) * EARTH_RADIUS_M
    )
    north = math.radians(latitude - origin_lat) * EARTH_RADIUS_M
    return east, north


def bbox_around(
    latitude: float, longitude: float, radius_m: float
) -> tuple[float, float, float, float]:
    """Return (south, west, north, east) for a radius around a point."""
    dlat = radius_m / EARTH_RADIUS_M * 180.0 / math.pi
    dlon = dlat / max(0.1, math.cos(math.radians(latitude)))
    return (
        max(-90.0, latitude - dlat),
        max(-180.0, longitude - dlon),
        min(90.0, latitude + dlat),
        min(180.0, longitude + dlon),
    )


def close_ring(ring: list[list[float]]) -> list[list[float]]:
    """Close a linear ring if needed; returns a new list."""
    if not ring:
        return ring
    cleaned = [[float(p[0]), float(p[1])] for p in ring if len(p) >= 2]
    if cleaned and cleaned[0] != cleaned[-1]:
        cleaned.append(list(cleaned[0]))
    return cleaned


def ring_area_m2(ring: list[list[float]]) -> float:
    """Absolute area of a lon/lat ring in square metres (local projection)."""
    if len(ring) < 4:
        return 0.0
    lat0 = sum(p[1] for p in ring) / len(ring)
    lon0 = sum(p[0] for p in ring) / len(ring)
    xy = [local_enu(p[1], p[0], lat0, lon0) for p in ring]
    area = 0.0
    for index in range(len(xy) - 1):
        x1, y1 = xy[index]
        x2, y2 = xy[index + 1]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def ring_centroid(ring: list[list[float]]) -> tuple[float, float] | None:
    """Area-weighted centroid of a ring, falling back to the mean of vertices."""
    if len(ring) < 3:
        return None
    lat0 = sum(p[1] for p in ring) / len(ring)
    lon0 = sum(p[0] for p in ring) / len(ring)
    xy = [local_enu(p[1], p[0], lat0, lon0) for p in ring]
    area2 = 0.0
    cx = cy = 0.0
    for index in range(len(xy) - 1):
        x1, y1 = xy[index]
        x2, y2 = xy[index + 1]
        cross = x1 * y2 - x2 * y1
        area2 += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if abs(area2) < 1e-9:
        return (sum(p[1] for p in ring) / len(ring), sum(p[0] for p in ring) / len(ring))
    cx /= 3.0 * area2
    cy /= 3.0 * area2
    # Invert the local projection around the ring mean.
    latitude = lat0 + math.degrees(cy / EARTH_RADIUS_M)
    longitude = lon0 + math.degrees(cx / (EARTH_RADIUS_M * math.cos(math.radians(lat0)) or 1.0))
    return (latitude, longitude)


def geometry_centroid(geometry: dict[str, Any] | None) -> tuple[float, float] | None:
    if not geometry:
        return None
    if geometry.get("type") == "Polygon":
        rings = geometry.get("coordinates") or []
        return ring_centroid(rings[0]) if rings else None
    if geometry.get("type") == "MultiPolygon":
        polygons = geometry.get("coordinates") or []
        if not polygons:
            return None
        best = max(polygons, key=lambda rings: ring_area_m2(rings[0]) if rings else 0.0)
        return ring_centroid(best[0]) if best else None
    return None


def geometry_area_m2(geometry: dict[str, Any] | None) -> float:
    if not geometry:
        return 0.0
    if geometry.get("type") == "Polygon":
        rings = geometry.get("coordinates") or []
        if not rings:
            return 0.0
        return max(0.0, ring_area_m2(rings[0]) - sum(ring_area_m2(r) for r in rings[1:]))
    if geometry.get("type") == "MultiPolygon":
        return sum(
            geometry_area_m2({"type": "Polygon", "coordinates": poly})
            for poly in geometry.get("coordinates") or []
        )
    return 0.0


def normalize_footprint(geometry: dict[str, Any] | None) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate/normalise a Polygon or MultiPolygon footprint.

    Malformed rings are dropped. The returned geometry uses closed rings and
    only [lon, lat] positions. Never invents missing vertices.
    """
    warnings: list[str] = []
    if not isinstance(geometry, dict):
        return None, ["Footprint is missing or not an object."]
    kind = geometry.get("type")
    if kind not in {"Polygon", "MultiPolygon"}:
        return None, [f"Unsupported footprint geometry type: {kind!r}."]

    def clean_ring(raw: Any) -> list[list[float]] | None:
        if not isinstance(raw, list):
            return None
        points = []
        for position in raw:
            if (
                isinstance(position, (list, tuple))
                and len(position) >= 2
                and isinstance(position[0], (int, float))
                and isinstance(position[1], (int, float))
                and -180 <= position[0] <= 180
                and -90 <= position[1] <= 90
            ):
                points.append([float(position[0]), float(position[1])])
        deduped: list[list[float]] = []
        for point in points:
            if not deduped or deduped[-1] != point:
                deduped.append(point)
        if len(deduped) >= 2 and deduped[0] == deduped[-1]:
            distinct = {tuple(point) for point in deduped[:-1]}
        else:
            distinct = {tuple(point) for point in deduped}
        if len(distinct) < 3:
            return None
        closed = close_ring(deduped)
        if ring_area_m2(closed) <= 0:
            return None
        return closed

    if kind == "Polygon":
        rings = []
        for index, raw in enumerate(geometry.get("coordinates") or []):
            ring = clean_ring(raw)
            if ring is None:
                warnings.append(f"Dropped invalid polygon ring {index}.")
                continue
            rings.append(ring)
        if not rings:
            return None, warnings + ["Polygon has no valid rings."]
        return {"type": "Polygon", "coordinates": rings}, warnings

    polygons: list[list[list[list[float]]]] = []
    for poly_index, raw_poly in enumerate(geometry.get("coordinates") or []):
        rings = []
        for raw_ring in raw_poly or []:
            ring = clean_ring(raw_ring)
            if ring is not None:
                rings.append(ring)
        if rings:
            polygons.append(rings)
        else:
            warnings.append(f"Dropped invalid multipolygon part {poly_index}.")
    if not polygons:
        return None, warnings + ["MultiPolygon has no valid parts."]
    return {"type": "MultiPolygon", "coordinates": polygons}, warnings


def point_in_ring(latitude: float, longitude: float, ring: list[list[float]]) -> bool:
    """Ray casting point-in-ring test (boundary points are unspecified)."""
    inside = False
    count = len(ring)
    if count < 3:
        return False
    x, y = longitude, latitude
    for index in range(count):
        x1, y1 = ring[index][0], ring[index][1]
        x2, y2 = ring[(index + 1) % count][0], ring[(index + 1) % count][1]
        if (y1 > y) != (y2 > y):
            x_intersection = (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1
            if x < x_intersection:
                inside = not inside
    return inside


def linestring_from_points(points: list[list[float]]) -> dict[str, Any] | None:
    coords = [[float(p[0]), float(p[1])] for p in points if len(p) >= 2]
    if len(coords) < 2:
        return None
    return {"type": "LineString", "coordinates": coords}
