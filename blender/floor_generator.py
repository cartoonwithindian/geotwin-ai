"""Floor-plan normalization and floor slabs.

Interior data is only accepted when the building carries an explicit
authorization record *and* a document reference. Floor levels themselves can be
shown as unknown/unauthorized without exposing room geometry.
"""
from __future__ import annotations

import math
from typing import Any, Sequence

from .geo_projection import LocalProjection, footprint_to_local
from .mesh_builder import MeshPart
from .polygon_utils import Point, clean_ring, point_in_polygon

VALID_AUTHORIZATION_STATUSES = {"authorized", "documented"}
SENSITIVE_TERMS = {
    "security", "cctv", "server", "data centre", "data center", "vault",
    "armory", "armoury", "custodial", "holding cell", "medical", "private",
}


def authorization_record(building: dict) -> dict | None:
    record = building.get("interior_authorization")
    if not isinstance(record, dict):
        return None
    if record.get("authorized") is not True:
        return None
    document = record.get("document_ref") or record.get("document_url") or record.get("document")
    if not document:
        return None
    return record


def prepare_floors(
    building: dict,
    projection: LocalProjection,
    *,
    height: float,
    floor_height: float,
) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    building_id = str(building.get("id", "building"))
    name = building.get("name", building_id)
    authorization = authorization_record(building)
    raw_floors = building.get("floors")
    plans: list[dict] = []
    ignored_rooms = False

    if isinstance(raw_floors, list) and raw_floors:
        for index, raw_floor in enumerate(raw_floors):
            if not isinstance(raw_floor, dict):
                continue
            level = _as_int(raw_floor.get("level", raw_floor.get("index")), index)
            level_height = _as_float(raw_floor.get("height_m"), floor_height, minimum=2.0, maximum=9.0)
            elevation = _as_float(
                raw_floor.get("elevation_m"),
                level * floor_height,
                minimum=-20.0,
                maximum=max(20.0, height + 20.0),
            )
            plan_status = str(raw_floor.get("plan_status") or "unknown").lower()
            rooms, room_warnings = _parse_rooms(
                raw_floor.get("rooms") or [],
                projection,
                building=building,
                floor_level=level,
                floor_elevation=elevation,
                authorization=authorization,
                plan_status=plan_status,
            )
            warnings.extend(room_warnings)
            corridors, corridor_warnings = _parse_rooms(
                raw_floor.get("corridors") or [],
                projection,
                building=building,
                floor_level=level,
                floor_elevation=elevation,
                authorization=authorization,
                plan_status=plan_status,
                corridor=True,
            )
            warnings.extend(corridor_warnings)
            has_raw_interiors = bool(raw_floor.get("rooms") or raw_floor.get("corridors"))
            authorized = bool(
                authorization
                and plan_status in VALID_AUTHORIZATION_STATUSES
                and (rooms or corridors)
            )
            if has_raw_interiors and not authorized:
                ignored_rooms = True
            floors_meta = {
                "id": raw_floor.get("id") or f"{building_id}-floor-{level}",
                "level": level,
                "name": str(raw_floor.get("name") or f"Level {level}"),
                "elevation_m": round(elevation, 3),
                "height_m": round(level_height, 3),
                "plan_status": "unauthorized" if has_raw_interiors and not authorization else plan_status,
                "authorized": authorized,
                "confidence": _as_float(raw_floor.get("confidence"), 0.0, minimum=0.0, maximum=1.0),
                "document_ref": authorization.get("document_ref") if authorization else None,
                "authorized_by": authorization.get("authorized_by") if authorization else None,
                "rooms": rooms if authorized else [],
                "corridors": corridors if authorized else [],
                "room_count": len(rooms) if authorized else 0,
            }
            plans.append(floors_meta)
    else:
        documented = _as_int(building.get("floors_documented") or building.get("floors_total"), 0)
        documented = max(0, min(60, documented))
        for level in range(documented):
            plans.append({
                "id": f"{building_id}-level-{level}",
                "level": level,
                "name": f"Level {level}",
                "elevation_m": round(level * floor_height, 3),
                "height_m": round(floor_height, 3),
                "plan_status": "unknown",
                "authorized": False,
                "confidence": 0.0,
                "document_ref": None,
                "authorized_by": None,
                "rooms": [],
                "corridors": [],
                "room_count": 0,
            })
    if ignored_rooms:
        warnings.append(
            f"{name}: interior room data was ignored because no explicit authorization with a document reference was supplied."
        )
    return plans, warnings


def generate_floor_slabs(
    building: dict,
    polygons: Sequence[Sequence[Sequence[Point]]],
    floors: Sequence[dict],
    *,
    base_y: float,
    material: str = "floor_slab",
) -> list[MeshPart]:
    building_id = str(building.get("id", "building"))
    parts: list[MeshPart] = []
    for floor in floors:
        if not floor.get("authorized"):
            continue
        elevation = base_y + float(floor.get("elevation_m") or 0.0)
        part = MeshPart(
            name=f"FloorSlab_{building_id}_L{floor['level']}",
            layer="interiors",
            material=material,
            building_id=building_id,
            floor_level=int(floor["level"]),
            extras={"floor_level": floor["level"], "plan_status": floor.get("plan_status")},
        )
        top = elevation + 0.03
        part.add_horizontal_rings(polygons, top, up=True)
        part.add_horizontal_rings(polygons, top - 0.16, up=False)
        for polygon in polygons:
            for ring in polygon:
                for index, a in enumerate(ring):
                    b = ring[(index + 1) % len(ring)]
                    part.add_quad(
                        (a[0], top - 0.16, a[1]),
                        (b[0], top - 0.16, b[1]),
                        (b[0], top, b[1]),
                        (a[0], top, a[1]),
                    )
        if part.triangles:
            parts.append(part)
    return parts


def _parse_rooms(
    raw_rooms: Any,
    projection: LocalProjection,
    *,
    building: dict,
    floor_level: int,
    floor_elevation: float,
    authorization: dict | None,
    plan_status: str,
    corridor: bool = False,
) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    rooms: list[dict] = []
    if not isinstance(raw_rooms, list):
        return rooms, warnings
    can_expose = bool(authorization and plan_status in VALID_AUTHORIZATION_STATUSES)
    if not can_expose:
        return rooms, warnings
    for index, raw_room in enumerate(raw_rooms):
        if not isinstance(raw_room, dict):
            continue
        name = str(raw_room.get("name") or raw_room.get("label") or f"{'Corridor' if corridor else 'Room'} {index + 1}")
        room_type = str(raw_room.get("type") or ("corridor" if corridor else "room")).lower()
        if _is_sensitive(name, room_type):
            warnings.append(f"{building.get('name', building.get('id'))}: a sensitive interior space was omitted from geometry.")
            continue
        polygon = raw_room.get("polygon") or raw_room.get("geometry") or raw_room.get("rings")
        if not polygon:
            warnings.append(f"{name}: room polygon is missing and was skipped.")
            continue
        coordinate_system = str(
            raw_room.get("coordinate_system")
            or building.get("coordinate_system")
            or "wgs84"
        ).lower()
        if isinstance(polygon, dict) and polygon.get("type"):
            footprint = polygon
        else:
            rings = _ring_list(polygon)
            footprint = {"type": "Polygon", "coordinates": rings}
        polygons, foot_warnings = footprint_to_local(footprint, projection, coordinate_system)
        warnings.extend(f"{name}: {warning}" for warning in foot_warnings)
        if not polygons:
            continue
        rings = polygons[0]
        # GeoJSON winding order is not reliable across providers. Use
        # absolute areas so clockwise room rings are still accepted.
        area_value = abs(_ring_area(rings[0])) - sum(abs(_ring_area(ring)) for ring in rings[1:])
        if area_value <= 0.2 or len(rings[0]) < 3:
            warnings.append(f"{name}: room polygon has no usable area and was skipped.")
            continue
        centroid = _centroid(rings[0])
        floor_rooms = {
            "id": str(raw_room.get("id") or f"{building.get('id', 'building')}-{floor_level}-{room_type}-{index}"),
            "name": name,
            "type": room_type,
            "label": str(raw_room.get("label") or name),
            "level": floor_level,
            "elevation_m": round(floor_elevation, 3),
            "area_m2": round(area_value, 2),
            "centroid_local": [round(centroid[0], 3), round(centroid[1], 3)],
            "confidence": _as_float(raw_room.get("confidence"), 0.75, minimum=0.0, maximum=1.0),
            "plan_status": plan_status,
            "corridor": corridor,
            "rings": rings,
        }
        rooms.append(floor_rooms)
    return rooms, warnings


def _ring_list(polygon) -> list:
    if not isinstance(polygon, list) or not polygon:
        return []
    first = polygon[0]
    if isinstance(first, dict):
        return [[[point.get("x"), point.get("z")] for point in ring] for ring in polygon if isinstance(ring, list)]
    if isinstance(first, (list, tuple)) and len(first) >= 2 and all(isinstance(value, (int, float)) for value in first[:2]):
        return [polygon]
    if isinstance(first, list):
        return polygon
    return []


def _ring_area(ring: Sequence[Point]) -> float:
    total = 0.0
    for index, (x1, z1) in enumerate(ring):
        x2, z2 = ring[(index + 1) % len(ring)]
        total += x1 * z2 - x2 * z1
    return total / 2.0


def _centroid(ring: Sequence[Point]) -> Point:
    area_value = _ring_area(ring)
    if abs(area_value) < 1e-8:
        return (
            sum(point[0] for point in ring) / max(1, len(ring)),
            sum(point[1] for point in ring) / max(1, len(ring)),
        )
    cx = cz = 0.0
    for index, (x1, z1) in enumerate(ring):
        x2, z2 = ring[(index + 1) % len(ring)]
        cross = x1 * z2 - x2 * z1
        cx += (x1 + x2) * cross
        cz += (z1 + z2) * cross
    return cx / (3.0 * area_value), cz / (3.0 * area_value)


def _is_sensitive(name: str, room_type: str) -> bool:
    haystack = f"{name} {room_type}".lower()
    return any(term in haystack for term in SENSITIVE_TERMS)


def _as_float(value, fallback: float, *, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = fallback
    if not math.isfinite(number):
        number = fallback
    return max(minimum, min(maximum, number))


def _as_int(value, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback
