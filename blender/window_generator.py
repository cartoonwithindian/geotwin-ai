"""Facade window generation.

Windows are applied as recessed-looking frame and glass panels. They are never
cut into walls with destructive booleans. The caller stores whether the pattern
was supplied or inferred so the UI can label it honestly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .door_generator import DoorPlacement
from .mesh_builder import MeshPart
from .wall_generator import WallSurface, add_facade_panel

DOCUMENTED = {"documented", "surveyed", "verified"}


@dataclass
class WindowResult:
    parts: list[MeshPart] = field(default_factory=list)
    count: int = 0
    estimated: bool = False
    warnings: list[str] = field(default_factory=list)


def generate_windows(
    building: dict,
    surfaces: list[WallSurface],
    doors: list[DoorPlacement],
    *,
    base_y: float,
    wall_height: float,
    frame_material: str = "window_frame",
    glass_material: str = "window_glass",
) -> WindowResult:
    if not surfaces or wall_height < 3.0:
        return WindowResult()
    building_id = str(building.get("id", "building"))
    status = str(building.get("geometry_status") or "estimated").lower()
    raw = building.get("windows")
    if raw is None:
        if status in DOCUMENTED:
            return WindowResult()
        raw = {}
        estimated = True
    elif not isinstance(raw, dict):
        return WindowResult()
    else:
        estimated = str(raw.get("status") or "").lower() not in DOCUMENTED
        if raw.get("enabled") is False:
            return WindowResult()
        if raw.get("style") in {"none", "unknown"}:
            return WindowResult()

    result = WindowResult(estimated=estimated)
    spacing = _positive(raw.get("spacing_m"), 4.2, minimum=1.6, maximum=18.0)
    width = _positive(raw.get("width_m"), 1.35, minimum=0.4, maximum=6.0)
    height = _positive(raw.get("height_m"), 1.45, minimum=0.4, maximum=4.5)
    sill = _positive(raw.get("sill_height_m"), 1.15, minimum=0.0, maximum=3.0)
    floors_total = building.get("floors_total") or building.get("floors_documented")
    try:
        floors = int(floors_total)
    except (TypeError, ValueError):
        floors = 0
    floor_height = _positive(building.get("floor_height_m"), max(3.0, wall_height / max(1, floors or 1)), minimum=2.2, maximum=8.0)
    if floors <= 0:
        floors = max(1, int(round(wall_height / floor_height)))
    frames = MeshPart(
        name=f"WindowFrames_{building_id}",
        layer="windows",
        material=frame_material,
        building_id=building_id,
        extras={"status": "estimated" if estimated else "documented", "pattern": raw.get("style", "punched")},
    )
    glass = MeshPart(
        name=f"Windows_{building_id}",
        layer="windows",
        material=glass_material,
        building_id=building_id,
        extras={"status": "estimated" if estimated else "documented", "pattern": raw.get("style", "punched")},
    )
    if estimated:
        result.warnings.append(
            f"{building.get('name', building_id)}: window spacing and dimensions are estimated, not surveyed openings."
        )

    margin = max(0.9, width * 0.6)
    for level in range(floors):
        floor_bottom = level * floor_height
        center_y = base_y + floor_bottom + sill + height / 2.0
        if center_y + height / 2.0 > base_y + wall_height - 0.35:
            continue
        for surface in surfaces:
            if surface.length < (margin * 2.0 + width):
                continue
            usable = surface.length - margin * 2.0
            count = max(1, int(math.floor(usable / spacing)) or 1)
            # Always leave facade margins. With one window it is centred.
            for index in range(count):
                fraction = (margin + usable * (index + 0.5) / count) / surface.length
                center_along = fraction * surface.length
                if _door_conflict(surface, center_along, doors, width):
                    continue
                add_facade_panel(
                    frames, surface, fraction, center_y, width + 0.15, height + 0.15, 0.10,
                    outward_offset=0.018,
                )
                add_facade_panel(
                    glass, surface, fraction, center_y, width, height, 0.055,
                    outward_offset=0.075,
                )
                result.count += 1
    if glass.triangles:
        result.parts.append(glass)
    if frames.triangles:
        result.parts.append(frames)
    return result


def _door_conflict(
    surface: WallSurface,
    window_along: float,
    doors: list[DoorPlacement],
    window_width: float,
) -> bool:
    for door in doors:
        if door.wall_index != surface.wall_index:
            continue
        door_along = door.fraction * surface.length
        if abs(window_along - door_along) < (door.width + window_width) / 2.0 + 0.35:
            return True
    return False


def _positive(value, fallback: float, *, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = fallback
    if not math.isfinite(number) or number <= 0:
        number = fallback
    return max(minimum, min(maximum, number))
