"""Door generation with explicit estimated/documented status."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .mesh_builder import MeshPart
from .wall_generator import WallSurface, add_facade_panel


@dataclass
class DoorPlacement:
    wall_index: int
    fraction: float
    width: float
    height: float
    center: tuple[float, float, float]


@dataclass
class DoorResult:
    parts: list[MeshPart] = field(default_factory=list)
    placements: list[DoorPlacement] = field(default_factory=list)
    estimated: bool = False
    warnings: list[str] = field(default_factory=list)


def generate_doors(
    building: dict,
    surfaces: list[WallSurface],
    *,
    base_y: float,
    wall_height: float,
    floor_height: float,
    frame_material: str = "door_frame",
    door_material: str = "door",
) -> DoorResult:
    if not surfaces:
        return DoorResult()
    building_id = str(building.get("id", "building"))
    status = str(building.get("geometry_status") or "estimated").lower()
    raw_doors = building.get("doors")
    result = DoorResult()
    requests: list[dict] = []
    if isinstance(raw_doors, dict):
        if raw_doors.get("enabled") is False:
            return result
        entrance = raw_doors.get("entrance")
        if isinstance(entrance, dict):
            requests.append(entrance)
        for item in raw_doors.get("items") or raw_doors.get("entrances") or []:
            if isinstance(item, dict):
                requests.append(item)
    if not requests:
        if status in {"documented", "surveyed", "verified"}:
            return result
        # Choose the longest outer facade for an explicitly estimated entrance.
        candidate = max(surfaces, key=lambda surface: surface.length)
        requests.append({"wall_index": candidate.wall_index, "position": 0.5})
        result.estimated = True
        result.warnings.append(
            f"{building.get('name', building_id)}: entrance location and door size are estimated because no door survey was supplied."
        )

    doors = MeshPart(
        name=f"Doors_{building_id}",
        layer="doors",
        material=door_material,
        building_id=building_id,
        extras={"estimated": result.estimated or status not in {"documented", "surveyed", "verified"}},
    )
    frames = MeshPart(
        name=f"DoorFrames_{building_id}",
        layer="doors",
        material=frame_material,
        building_id=building_id,
        extras={"estimated": result.estimated or status not in {"documented", "surveyed", "verified"}},
    )
    floor_height = max(2.2, float(floor_height))
    for request in requests:
        wanted_wall = _safe_int(request.get("wall_index"), 0)
        candidates = [surface for surface in surfaces if surface.wall_index == wanted_wall]
        if not candidates:
            candidates = [max(surfaces, key=lambda surface: surface.length)]
        surface = candidates[0]
        fraction = _safe_float(request.get("position", request.get("fraction")), 0.5)
        width = min(max(_safe_float(request.get("width_m", request.get("width")), 1.8), 0.8), surface.length * 0.7)
        height = min(max(_safe_float(request.get("height_m", request.get("height")), 2.3), 1.8), floor_height * 0.85, wall_height * 0.85)
        if surface.length < 1.5:
            continue
        center_along = fraction * surface.length
        center_x = surface.a[0] + (surface.b[0] - surface.a[0]) * fraction + surface.normal[0] * 0.03
        center_z = surface.a[1] + (surface.b[1] - surface.a[1]) * fraction + surface.normal[1] * 0.03
        center_y = base_y + height / 2.0
        # Dark frame sits just behind a slightly proud door leaf.
        add_facade_panel(
            frames, surface, fraction, center_y, width + 0.18, height + 0.14, 0.11,
            outward_offset=0.015,
        )
        add_facade_panel(
            doors, surface, fraction, center_y, width, height, 0.07,
            outward_offset=0.075,
        )
        # Small threshold/step mark, still exterior geometry.
        threshold = MeshPart(
            name=f"Threshold_{building_id}_{wanted_wall}",
            layer="doors",
            material=frame_material,
            building_id=building_id,
            extras={"estimated": True},
        )
        tangent = (surface.b[0] - surface.a[0], 0.0, surface.b[1] - surface.a[1])
        threshold.add_oriented_box(
            center=(center_x + surface.normal[0] * 0.35, base_y + 0.045, center_z + surface.normal[1] * 0.35),
            size=(width + 0.45, 0.09, 0.7),
            tangent=tangent,
            up=(0.0, 1.0, 0.0),
            normal=(surface.normal[0], 0.0, surface.normal[1]),
        )
        result.parts.append(threshold)
        result.placements.append(
            DoorPlacement(
                wall_index=wanted_wall,
                fraction=fraction,
                width=width,
                height=height,
                center=(center_x, center_y, center_z),
            )
        )
    if frames.triangles:
        result.parts.append(frames)
    if doors.triangles:
        result.parts.append(doors)
    return result


def _safe_float(value, fallback: float) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else fallback
    except (TypeError, ValueError):
        return fallback


def _safe_int(value, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback
