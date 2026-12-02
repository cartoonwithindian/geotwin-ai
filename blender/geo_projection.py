"""WGS84 to campus-local ENU conversion.

Coordinate convention (shared with the frontend):
    x → east metres
    y → up metres
    z → south metres (north is -z)

Longitude/latitude are never treated as metres.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from .polygon_utils import centroid, clean_ring, finite

WGS84_RADIUS_M = 6378137.0
DEG_TO_RAD = math.pi / 180.0


@dataclass(frozen=True)
class Origin:
    lat: float
    lon: float

    def as_dict(self) -> dict[str, float]:
        return {"lat": self.lat, "lon": self.lon}


class LocalProjection:
    def __init__(self, origin: Origin | dict[str, Any]):
        if isinstance(origin, Origin):
            value = origin
        else:
            value = Origin(float(origin.get("lat", 0.0)), float(origin.get("lon", 0.0)))
        if not (math.isfinite(value.lat) and math.isfinite(value.lon)):
            value = Origin(0.0, 0.0)
        self.origin = value
        self._lon_scale = math.cos(value.lat * DEG_TO_RAD) * DEG_TO_RAD * WGS84_RADIUS_M
        self._lat_scale = DEG_TO_RAD * WGS84_RADIUS_M

    def project(self, lon: float, lat: float, elevation: float = 0.0) -> tuple[float, float, float]:
        if not (finite(lon) and finite(lat)):
            raise ValueError("projection requires finite lon/lat")
        return (
            (float(lon) - self.origin.lon) * self._lon_scale,
            float(elevation) if finite(elevation) else 0.0,
            -(float(lat) - self.origin.lat) * self._lat_scale,
        )

    def unproject(self, x: float, z: float) -> tuple[float, float]:
        return (
            self.origin.lon + float(x) / self._lon_scale,
            self.origin.lat - float(z) / self._lat_scale,
        )


def _normalise_lonlat_ring(ring: Iterable) -> list[tuple[float, float]]:
    points = []
    for point in ring or []:
        if isinstance(point, dict):
            lon, lat = point.get("lon"), point.get("lat")
        elif isinstance(point, (list, tuple)) and len(point) >= 2:
            lon, lat = point[0], point[1]
        else:
            continue
        if not (finite(lon) and finite(lat)):
            continue
        lon, lat = float(lon), float(lat)
        if abs(lon) > 180 or abs(lat) > 90:
            continue
        points.append((lon, lat))
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return points if len(points) >= 3 else []


def derive_origin(data: dict[str, Any]) -> Origin:
    origin = data.get("origin")
    if isinstance(origin, dict) and finite(origin.get("lat")) and finite(origin.get("lon")):
        return Origin(float(origin["lat"]), float(origin["lon"]))
    location = data.get("location") or {}
    if finite(location.get("lat")) and finite(location.get("lon")):
        return Origin(float(location["lat"]), float(location["lon"]))
    points: list[tuple[float, float]] = []
    for building in data.get("buildings") or []:
        footprint = building.get("footprint")
        if not footprint or building.get("coordinate_system") == "local":
            continue
        coordinates = _footprint_coordinates(footprint)
        if coordinates:
            outer = _normalise_lonlat_ring(coordinates[0][0])
            if outer:
                points.extend(outer)
    if points:
        return Origin(
            sum(point[1] for point in points) / len(points),
            sum(point[0] for point in points) / len(points),
        )
    return Origin(0.0, 0.0)


def _footprint_coordinates(footprint: dict[str, Any]) -> list[list[list]]:
    if not isinstance(footprint, dict):
        return []
    if footprint.get("type") == "Polygon" and isinstance(footprint.get("coordinates"), list):
        return [footprint["coordinates"]]
    if footprint.get("type") == "MultiPolygon" and isinstance(footprint.get("coordinates"), list):
        return footprint["coordinates"]
    return []


def footprint_to_local(
    footprint: dict[str, Any] | None,
    projection: LocalProjection,
    coordinate_system: str = "wgs84",
) -> tuple[list[list[list[tuple[float, float]]]], list[str]]:
    """Return ``[(outer_ring, hole, ...), ...]`` in local x/z metres."""
    warnings: list[str] = []
    if not footprint:
        return [], ["Footprint is missing."]
    polygons_raw = _footprint_coordinates(footprint)
    if not polygons_raw:
        return [], ["Footprint must be a GeoJSON Polygon or MultiPolygon."]
    polygons: list[list[list[tuple[float, float]]]] = []
    for polygon_index, rings_raw in enumerate(polygons_raw):
        rings: list[list[tuple[float, float]]] = []
        for ring_index, ring_raw in enumerate(rings_raw):
            if coordinate_system == "local":
                ring = []
                for point in ring_raw or []:
                    if isinstance(point, dict):
                        x, z = point.get("x"), point.get("z")
                    else:
                        x, z = point[0], point[1]
                    if finite(x) and finite(z):
                        ring.append((float(x), float(z)))
                cleaned = clean_ring(ring)
            else:
                lonlat = _normalise_lonlat_ring(ring_raw)
                projected = []
                for lon, lat in lonlat:
                    x, _, z = projection.project(lon, lat)
                    projected.append((x, z))
                cleaned = clean_ring(projected)
            if cleaned:
                rings.append(cleaned)
            elif ring_index == 0:
                warnings.append(f"Footprint part {polygon_index} has no valid outer ring.")
        if rings:
            polygons.append(rings)
        else:
            warnings.append(f"Footprint part {polygon_index} was skipped.")
    return polygons, warnings


def building_center(polygons: list[list[list[tuple[float, float]]]]) -> tuple[float, float]:
    weighted_x = weighted_z = total_area = 0.0
    for polygon in polygons:
        if not polygon:
            continue
        point = centroid(polygon[0])
        polygon_area = abs(_ring_area(polygon[0]))
        weighted_x += point[0] * polygon_area
        weighted_z += point[1] * polygon_area
        total_area += polygon_area
    if total_area <= 0:
        points = [point for polygon in polygons for point in polygon[0]] if polygons else []
        if not points:
            return 0.0, 0.0
        return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
    return weighted_x / total_area, weighted_z / total_area


def _ring_area(ring: list[tuple[float, float]]) -> float:
    total = 0.0
    for index, (x1, z1) in enumerate(ring):
        x2, z2 = ring[(index + 1) % len(ring)]
        total += x1 * z2 - x2 * z1
    return total / 2.0


def geographic_bbox(data: dict[str, Any]) -> list[float] | None:
    location = data.get("location") or {}
    bbox = location.get("bbox")
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4 and all(finite(value) for value in bbox):
        return [float(value) for value in bbox]
    points = []
    for building in data.get("buildings") or []:
        if building.get("coordinate_system") == "local":
            continue
        for polygon in _footprint_coordinates(building.get("footprint") or {}):
            outer = _normalise_lonlat_ring(polygon[0])
            points.extend(outer)
    if not points:
        return None
    return [
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    ]
