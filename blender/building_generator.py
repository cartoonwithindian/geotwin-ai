"""Per-building geometry orchestration."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

from .door_generator import generate_doors
from .floor_generator import generate_floor_slabs, prepare_floors
from .geo_projection import LocalProjection, building_center, footprint_to_local
from .mesh_builder import MeshPart
from .polygon_utils import area, bounds, finite
from .roof_generator import generate_flat_roof, generate_roof, plan_roof
from .room_generator import generate_rooms
from .terrain_generator import elevation_at
from .wall_generator import generate_walls
from .window_generator import generate_windows

DOCUMENTED = {"documented", "surveyed", "verified"}
DEFAULT_FLOOR_HEIGHT = 3.2


@dataclass
class BuildingResult:
    parts: list[MeshPart] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    has_geometry: bool = False


def generate_building(
    building: dict,
    index: int,
    projection: LocalProjection,
    terrain_samples: Sequence[tuple[float, float, float]],
) -> BuildingResult:
    building_id = str(building.get("id") or f"building-{index + 1}")
    name = str(building.get("name") or building_id)
    status = str(building.get("geometry_status") or "unknown").lower()
    warnings: list[str] = []
    for warning in building.get("warnings") or []:
        if warning:
            warnings.append(str(warning))

    coordinate_system = str(building.get("coordinate_system") or "wgs84").lower()
    polygons, footprint_warnings = footprint_to_local(
        building.get("footprint"),
        projection,
        coordinate_system,
    )
    warnings.extend(f"{name}: {warning}" for warning in footprint_warnings)
    if not polygons:
        warning = f"{name}: no usable footprint was supplied, so no building geometry was invented."
        warnings.append(warning)
        return BuildingResult(
            metadata=_metadata_without_geometry(building, building_id, name, status, warnings),
            warnings=warnings,
            has_geometry=False,
        )

    height, height_estimated, height_warning = _resolve_height(building, status)
    if height_warning:
        warnings.append(f"{name}: {height_warning}")
    floor_height = _positive_float(building.get("floor_height_m"), DEFAULT_FLOOR_HEIGHT, minimum=2.2, maximum=8.0)
    floors_documented = max(0, min(80, _as_int(building.get("floors_documented", building.get("floors_total")), 0)))
    floors_total = _as_optional_int(building.get("floors_total"))
    if floors_total is None:
        floors_total = floors_documented or None
    else:
        floors_total = max(floors_documented, floors_total)

    center_x, center_z = building_center(polygons)
    if finite(building.get("elevation_m")):
        base_y = float(building["elevation_m"])
    elif terrain_samples:
        base_y = elevation_at(terrain_samples, center_x, center_z)
    else:
        base_y = 0.0
        if status in DOCUMENTED:
            warnings.append(f"{name}: no elevation sample supplied; the building is placed at y=0.")

    if height is None:
        # The integration contract forbids inventing a height. Render an
        # explicitly height-unknown flat footprint placeholder instead.
        warnings.append(
            f"{name}: height unknown; the footprint is rendered as a flat slab placeholder and no "
            "height, roof, floor, window or door geometry was invented."
        )
        slab = generate_flat_roof(
            polygons,
            building_id=building_id,
            base_y=base_y,
            top_y=base_y + 0.12,
            material="floor_slab",
            thickness=0.12,
        )
        for part in slab:
            part.building_id = building_id
        slab = [part for part in slab if part.triangles]
        all_bounds = bounds([inner_ring for polygon in polygons for inner_ring in polygon])
        metadata = {
            "id": building_id,
            "name": name,
            "geometry_status": status,
            "confidence": _confidence(building.get("confidence"), status),
            "height_m": None,
            "height_estimated": False,
            "height_unknown": True,
            "floors_documented": floors_documented,
            "floors_total": floors_total,
            "floor_height_m": round(floor_height, 2),
            "elevation_m": round(base_y, 3),
            "roof_type": "unknown",
            "roof_type_supplied": building.get("roof_type"),
            "roof_estimated": False,
            "area_m2": round(sum(area(polygon) for polygon in polygons), 1),
            "centroid": [round(center_x, 2), round(base_y, 2), round(center_z, 2)],
            "ground_centroid": [round(center_x, 2), round(base_y, 2), round(center_z, 2)],
            "bounds": {
                "minX": round(all_bounds["minX"], 2), "maxX": round(all_bounds["maxX"], 2),
                "minZ": round(all_bounds["minZ"], 2), "maxZ": round(all_bounds["maxZ"], 2),
                "width": round(all_bounds["width"], 2), "depth": round(all_bounds["depth"], 2),
            },
            "footprint": building.get("footprint"),
            "footprint_local": [[[list(point) for point in ring] for ring in polygon] for polygon in polygons],
            "coordinate_system": coordinate_system,
            "floors": [],
            "windows": {"count": 0, "status": "unknown", "estimated": False, "note": "Height unknown; no facade was generated."},
            "doors": {"count": 0, "estimated": False},
            "interior": {"authorized": False, "authorized_floors": [], "room_count": 0},
            "interior_documents": building.get("interior_documents") or [],
            "sources": building.get("sources") or [],
            "warnings": warnings,
            "has_geometry": bool(slab),
            "mesh_part_count": len(slab),
        }
        return BuildingResult(parts=slab, metadata=metadata, warnings=warnings, has_geometry=bool(slab))

    roof_plan = plan_roof(building, polygons, height)
    if roof_plan.get("warning"):
        warnings.append(f"{name}: {roof_plan['warning']}")
    wall_height = float(roof_plan.get("wall_height_m") or height)
    material = _wall_material(status)
    walls = generate_walls(
        building,
        polygons,
        base_y=base_y,
        height=wall_height,
        material=material,
        thickness=0.24,
    )
    parts: list[MeshPart] = list(walls.parts)

    if roof_plan.get("geometry"):
        if roof_plan["type"] in {"flat", "flat_approximation"}:
            parts.extend(generate_flat_roof(
                polygons,
                building_id=building_id,
                base_y=base_y,
                top_y=base_y + height,
                material="roof",
                thickness=0.22,
            ))
        else:
            parts.extend(generate_roof(
                roof_plan,
                building_id=building_id,
                base_y=base_y,
                roof_material="roof",
                wall_material=material,
            ))
    else:
        warnings.append(f"{name}: roof type is unknown; no roof geometry was generated.")

    if floors_total is None:
        # Floors may be null; do not substitute a typical storey count.
        pass

    floors, floor_warnings = prepare_floors(
        building,
        projection,
        height=height,
        floor_height=floor_height,
    )
    warnings.extend(floor_warnings)

    door_result = generate_doors(
        building,
        walls.surfaces,
        base_y=base_y,
        wall_height=wall_height,
        floor_height=floor_height,
    )
    parts.extend(door_result.parts)
    warnings.extend(door_result.warnings)

    window_result = generate_windows(
        building,
        walls.surfaces,
        door_result.placements,
        base_y=base_y,
        wall_height=wall_height,
    )
    parts.extend(window_result.parts)
    warnings.extend(window_result.warnings)

    parts.extend(generate_floor_slabs(
        building,
        polygons,
        floors,
        base_y=base_y,
    ))
    room_result = generate_rooms(building, floors, base_y=base_y)
    parts.extend(room_result.parts)
    warnings.extend(room_result.warnings)

    for part in parts:
        part.building_id = building_id
    parts = [part for part in parts if part.triangles]

    floor_metadata = _merge_floor_metadata(floors, room_result.metadata)
    all_bounds = bounds([ring for polygon in polygons for ring in polygon])
    metadata = {
        "id": building_id,
        "name": name,
        "geometry_status": status,
        "confidence": _confidence(building.get("confidence"), status),
        "height_m": round(height, 2),
        "height_estimated": bool(height_estimated or status not in DOCUMENTED or height_warning is not None),
        "floors_documented": floors_documented,
        "floors_total": floors_total,
        "floor_height_m": round(floor_height, 2),
        "elevation_m": round(base_y, 3),
        "roof_type": roof_plan.get("type"),
        "roof_type_supplied": roof_plan.get("requested_type"),
        "roof_estimated": bool(roof_plan.get("approximate")) or status not in DOCUMENTED,
        "area_m2": round(sum(area(polygon) for polygon in polygons), 1),
        "centroid": [round(center_x, 2), round(base_y + height / 2.0, 2), round(center_z, 2)],
        "ground_centroid": [round(center_x, 2), round(base_y, 2), round(center_z, 2)],
        "bounds": {
            "minX": round(all_bounds["minX"], 2), "maxX": round(all_bounds["maxX"], 2),
            "minZ": round(all_bounds["minZ"], 2), "maxZ": round(all_bounds["maxZ"], 2),
            "width": round(all_bounds["width"], 2), "depth": round(all_bounds["depth"], 2),
        },
        "footprint": building.get("footprint"),
        "footprint_local": [[[list(point) for point in ring] for ring in polygon] for polygon in polygons],
        "coordinate_system": coordinate_system,
        "floors": floor_metadata,
        "windows": {
            "count": window_result.count,
            "status": "estimated" if window_result.estimated else ("documented" if window_result.count else "unknown"),
            "estimated": window_result.estimated,
            "note": "Applied facade panels; wall openings are not cut." if window_result.count else "No window pattern supplied.",
        },
        "doors": {
            "count": len(door_result.placements),
            "estimated": door_result.estimated or status not in DOCUMENTED,
        },
        "interior": {
            "authorized": any(floor.get("authorized") for floor in floors),
            "authorized_floors": [floor["level"] for floor in floors if floor.get("authorized")],
            "room_count": len(room_result.metadata),
        },
        "interior_documents": building.get("interior_documents") or [],
        "sources": building.get("sources") or [],
        "warnings": warnings,
        "has_geometry": bool(parts),
        "mesh_part_count": len(parts),
    }
    return BuildingResult(parts=parts, metadata=metadata, warnings=warnings, has_geometry=bool(parts))


def _metadata_without_geometry(building: dict, building_id: str, name: str, status: str, warnings: list[str]) -> dict:
    return {
        "id": building_id,
        "name": name,
        "geometry_status": status,
        "confidence": _confidence(building.get("confidence"), status),
        "height_m": building.get("height_m"),
        "height_estimated": True,
        "floors_documented": building.get("floors_documented"),
        "floors_total": building.get("floors_total"),
        "elevation_m": building.get("elevation_m"),
        "roof_type": building.get("roof_type") or "unknown",
        "area_m2": None,
        "centroid": None,
        "bounds": None,
        "footprint": building.get("footprint"),
        "footprint_local": [],
        "coordinate_system": building.get("coordinate_system") or "wgs84",
        "floors": [],
        "windows": {"count": 0, "status": "unknown", "estimated": False, "note": "Missing footprint."},
        "doors": {"count": 0, "estimated": False},
        "interior": {"authorized": False, "authorized_floors": [], "room_count": 0},
        "interior_documents": building.get("interior_documents") or [],
        "sources": building.get("sources") or [],
        "warnings": warnings,
        "has_geometry": False,
        "mesh_part_count": 0,
    }


def _resolve_height(building: dict, status: str) -> tuple[float | None, bool, str | None]:
    supplied = building.get("height_m")
    if finite(supplied) and float(supplied) >= 2.0:
        return min(350.0, float(supplied)), bool(building.get("height_estimated")), None
    # A pre-labelled estimate from the research service may be extruded because it
    # is explicitly marked as an estimate in the metadata.
    estimate = building.get("estimated_height_m")
    if finite(estimate) and float(estimate) >= 2.0:
        basis = str(building.get("height_estimation_basis") or "")
        warning = f"height is an estimate only. {basis}".strip()
        return min(350.0, float(estimate)), True, warning
    # Legacy fixtures may carry a documented floor count and floor height without
    # an explicit height. The resulting massing is labelled estimated.
    floors = _floor_count(building)
    floor_height = _positive_float(building.get("floor_height_m"), DEFAULT_FLOOR_HEIGHT, minimum=2.2, maximum=8.0)
    if floors > 0:
        return max(3.0, floors * floor_height), True, "height was not supplied; it is estimated from the documented floor count and a nominal floor height."
    return None, False, None


def _floor_count(building: dict) -> int:
    return max(
        _as_int(building.get("floors_total"), 0),
        _as_int(building.get("floors_documented"), 0),
        len(building.get("floors") or []) if isinstance(building.get("floors"), list) else 0,
    )


def _wall_material(status: str) -> str:
    if status in DOCUMENTED:
        return "wall_documented"
    if status == "incomplete":
        return "wall_secondary"
    return "wall"


def _confidence(value, status: str) -> float:
    if finite(value):
        return max(0.0, min(1.0, float(value)))
    return 0.55 if status in DOCUMENTED else 0.25


def _merge_floor_metadata(floors: Sequence[dict], room_metadata: Sequence[dict]) -> list[dict]:
    by_level: dict[int, list[dict]] = {}
    for room in room_metadata:
        by_level.setdefault(int(room.get("level", 0)), []).append(room)
    output = []
    for floor in floors:
        rooms = [room for room in by_level.get(int(floor["level"]), []) if not room.get("corridor")]
        corridors = [room for room in by_level.get(int(floor["level"]), []) if room.get("corridor")]
        output.append({
            "id": floor.get("id"),
            "level": floor.get("level"),
            "name": floor.get("name"),
            "elevation_m": floor.get("elevation_m"),
            "height_m": floor.get("height_m"),
            "plan_status": floor.get("plan_status"),
            "authorized": floor.get("authorized", False),
            "confidence": floor.get("confidence"),
            "document_ref": floor.get("document_ref"),
            "authorized_by": floor.get("authorized_by"),
            "room_count": len(rooms),
            "rooms": rooms,
            "corridors": corridors,
        })
    return output


def _positive_float(value, fallback: float, *, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = fallback
    if not math.isfinite(number) or number <= 0:
        number = fallback
    return max(minimum, min(maximum, number))


def _as_int(value, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _as_optional_int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number < 0 or number > 300:
        return None
    return number
