"""Authorized interior room floors, corridors and partition walls."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

from .mesh_builder import MeshPart
from .polygon_utils import Point, centroid


@dataclass
class RoomResult:
    parts: list[MeshPart] = field(default_factory=list)
    metadata: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def generate_rooms(
    building: dict,
    floors: Sequence[dict],
    *,
    base_y: float,
    floor_finish_material: str = "interior_floor",
    corridor_material: str = "corridor_floor",
    wall_material: str = "interior_wall",
) -> RoomResult:
    result = RoomResult()
    building_id = str(building.get("id", "building"))
    for floor in floors:
        if not floor.get("authorized"):
            continue
        level = int(floor.get("level", 0))
        elevation = base_y + float(floor.get("elevation_m") or 0.0)
        floor_height = max(2.4, float(floor.get("height_m") or 3.2))
        floor_part = MeshPart(
            name=f"Rooms_{building_id}_L{level}",
            layer="interiors",
            material=floor_finish_material,
            building_id=building_id,
            floor_level=level,
            extras={"floor_level": level, "plan_status": floor.get("plan_status")},
        )
        corridor_part = MeshPart(
            name=f"Corridors_{building_id}_L{level}",
            layer="interiors",
            material=corridor_material,
            building_id=building_id,
            floor_level=level,
            extras={"floor_level": level, "plan_status": floor.get("plan_status")},
        )
        wall_part = MeshPart(
            name=f"Partitions_{building_id}_L{level}",
            layer="interiors",
            material=wall_material,
            building_id=building_id,
            floor_level=level,
            extras={"floor_level": level, "plan_status": floor.get("plan_status"), "wall_height_estimated": True},
        )
        seen_edges: set[tuple] = set()
        floor_rooms = list(floor.get("rooms") or []) + list(floor.get("corridors") or [])
        for room in floor_rooms:
            rings = room.get("rings") or []
            if not rings:
                continue
            target = corridor_part if room.get("corridor") else floor_part
            target.add_horizontal_rings(rings, elevation + 0.085, up=True)
            if not room.get("corridor"):
                _add_room_walls(
                    wall_part,
                    rings,
                    base_y=elevation + 0.06,
                    height=max(2.0, min(2.8, floor_height - 0.35)),
                    seen_edges=seen_edges,
                )
            result.metadata.append({
                "id": room.get("id"),
                "name": room.get("name"),
                "label": room.get("label") or room.get("name"),
                "type": room.get("type"),
                "level": level,
                "area_m2": room.get("area_m2"),
                "confidence": room.get("confidence"),
                "plan_status": floor.get("plan_status"),
                "corridor": bool(room.get("corridor")),
                "polygon_local": [
                    [[round(point[0], 3), round(point[1], 3)] for point in ring]
                    for ring in rings
                ],
                "centroid": [
                    round(centroid(rings[0])[0], 3),
                    round(elevation + 0.1, 3),
                    round(centroid(rings[0])[1], 3),
                ],
            })
        for part in (floor_part, corridor_part, wall_part):
            if part.triangles:
                result.parts.append(part)
    return result


def _add_room_walls(
    part: MeshPart,
    rings: Sequence[Sequence[Point]],
    *,
    base_y: float,
    height: float,
    seen_edges: set[tuple],
) -> None:
    thickness = 0.12
    for ring in rings:
        for index, a in enumerate(ring):
            b = ring[(index + 1) % len(ring)]
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if length < 0.35:
                continue
            key = (
                min(round(a[0], 1), round(b[0], 1)),
                max(round(a[0], 1), round(b[0], 1)),
                min(round(a[1], 1), round(b[1], 1)),
                max(round(a[1], 1), round(b[1], 1)),
            )
            if key in seen_edges:
                continue
            seen_edges.add(key)
            tangent = (b[0] - a[0], 0.0, b[1] - a[1])
            normal = (-(b[1] - a[1]) / length, 0.0, (b[0] - a[0]) / length)
            center = ((a[0] + b[0]) / 2.0, base_y + height / 2.0, (a[1] + b[1]) / 2.0)
            part.add_oriented_box(
                center=center,
                size=(length, height, thickness),
                tangent=tangent,
                up=(0.0, 1.0, 0.0),
                normal=normal,
            )
