"""Roof planning and generation.

Flat roofs follow the actual footprint. Gable and hipped roofs are only
generated when the footprint is reasonably rectangular; otherwise the model
falls back to a flat cap with an explicit warning instead of pretending the
unknown roof shape is known.
"""
from __future__ import annotations

import math
from typing import Sequence

from .mesh_builder import MeshPart
from .polygon_utils import Point, area, minimum_area_rectangle


def plan_roof(building: dict, polygons: Sequence[Sequence[Sequence[Point]]], height: float) -> dict:
    requested = str(building.get("roof_type") or "unknown").lower()
    total_height = max(2.5, float(height))
    plan = {
        "requested_type": requested,
        "type": requested,
        "total_height_m": total_height,
        "wall_height_m": total_height,
        "rise_m": 0.0,
        "approximate": False,
        "rect": None,
        "geometry": requested == "flat",
        "warning": None,
    }
    if requested == "flat":
        return plan
    if requested not in {"gable", "hip", "hipped"}:
        plan.update({"type": "unknown", "geometry": False})
        return plan
    if len(polygons) != 1 or len(polygons[0]) != 1:
        plan.update(
            type="flat_approximation",
            geometry=True,
            approximate=True,
            warning="Roof shape could not be inferred for a footprint with courtyards or multiple parts; a flat cap is shown as an estimate.",
        )
        return plan
    ring = polygons[0][0]
    rectangle = minimum_area_rectangle(ring)
    if not rectangle:
        plan.update(type="unknown", geometry=False, warning="Roof type was supplied but the footprint could not be interpreted.")
        return plan
    ring_area = abs(area([ring]))
    if ring_area <= 0 or rectangle["area"] <= 0 or ring_area / rectangle["area"] < 0.88:
        plan.update(
            type="flat_approximation",
            geometry=True,
            approximate=True,
            warning="The supplied roof shape does not match this non-rectangular footprint; a flat cap is shown as an estimate.",
        )
        return plan
    long_side = max(rectangle["width"], rectangle["depth"])
    short_side = min(rectangle["width"], rectangle["depth"])
    if short_side < 2.0:
        plan.update(type="flat_approximation", geometry=True, approximate=True)
        return plan
    # Keep the overall supplied height as the ridge top. The roof rise is
    # bounded so the eaves remain above half the building height.
    rise = min(short_side * 0.33, total_height * 0.34)
    rise = max(rise, min(short_side * 0.15, total_height * 0.12))
    eave = max(total_height * 0.55, total_height - rise)
    plan.update(
        type="hip" if requested in {"hip", "hipped"} else "gable",
        wall_height_m=eave,
        rise_m=total_height - eave,
        approximate=True,
        rect=rectangle,
        geometry=True,
    )
    return plan


def generate_roof(
    plan: dict,
    *,
    building_id: str,
    base_y: float,
    roof_material: str,
    wall_material: str,
) -> list[MeshPart]:
    if not plan.get("geometry"):
        return []
    if plan["type"] == "flat" or plan["type"] == "flat_approximation":
        return _flat_roof(plan, building_id=building_id, base_y=base_y, material=roof_material)
    if plan["type"] in {"gable", "hip"}:
        return _pitched_roof(
            plan,
            building_id=building_id,
            base_y=base_y,
            roof_material=roof_material,
            wall_material=wall_material,
        )
    return []


def _flat_roof(plan: dict, *, building_id: str, base_y: float, material: str) -> list[MeshPart]:
    # The roof plan stores polygons in ``rect`` only for pitched roofs. Flat
    # generation is completed by the scene builder so it can pass the true
    # footprint rings; this function is kept for API symmetry.
    return []


def generate_flat_roof(
    polygons: Sequence[Sequence[Sequence[Point]]],
    *,
    building_id: str,
    base_y: float,
    top_y: float,
    material: str,
    thickness: float = 0.22,
) -> list[MeshPart]:
    parts: list[MeshPart] = []
    for polygon_index, polygon in enumerate(polygons):
        if not polygon:
            continue
        part = MeshPart(
            name=f"Roof_{building_id}" + (f"_{polygon_index}" if polygon_index else ""),
            layer="roofs",
            material=material,
            building_id=building_id,
            extras={"roof_type": "flat", "status": "estimated or documented from input"},
        )
        part.add_horizontal_rings(polygon, top_y, up=True)
        part.add_horizontal_rings(polygon, top_y - thickness, up=False)
        for ring in polygon:
            for index, a in enumerate(ring):
                b = ring[(index + 1) % len(ring)]
                part.add_quad(
                    (a[0], top_y - thickness, a[1]),
                    (b[0], top_y - thickness, b[1]),
                    (b[0], top_y, b[1]),
                    (a[0], top_y, a[1]),
                )
        parts.append(part)
    return parts


def _pitched_roof(
    plan: dict,
    *,
    building_id: str,
    base_y: float,
    roof_material: str,
    wall_material: str,
) -> list[MeshPart]:
    rectangle = plan["rect"]
    if not rectangle:
        return []
    center = rectangle["center"]
    u = rectangle["u"]
    v = rectangle["v"]
    width, depth = rectangle["width"], rectangle["depth"]
    if width >= depth:
        long_axis, long_len = u, width
        short_axis, short_len = v, depth
    else:
        long_axis, long_len = v, depth
        short_axis, short_len = u, width
    eave = base_y + plan["wall_height_m"]
    ridge = base_y + plan["total_height_m"]
    half_long = long_len / 2.0
    half_short = short_len / 2.0

    def world(long_offset: float, short_offset: float, y: float) -> tuple[float, float, float]:
        x = center[0] + long_axis[0] * long_offset + short_axis[0] * short_offset
        z = center[1] + long_axis[1] * long_offset + short_axis[1] * short_offset
        return (x, y, z)

    roof = MeshPart(
        name=f"Roof_{building_id}",
        layer="roofs",
        material=roof_material,
        building_id=building_id,
        extras={
            "roof_type": plan["type"],
            "approximate": True,
            "roof_is_estimated": True,
            "eave_height_m": round(plan["wall_height_m"], 3),
            "ridge_height_m": round(plan["total_height_m"], 3),
        },
    )
    gables = MeshPart(
        name=f"GableWalls_{building_id}",
        layer="walls",
        material=wall_material,
        building_id=building_id,
        extras={"geometry_status": "estimated", "note": "Gable end walls inferred from roof profile."},
    )

    # Corners in (long, short) local coordinates.
    front_left = world(-half_long, -half_short, eave)
    front_right = world(half_long, -half_short, eave)
    back_right = world(half_long, half_short, eave)
    back_left = world(-half_long, half_short, eave)

    if plan["type"] == "gable":
        ridge_left = world(-half_long, 0.0, ridge)
        ridge_right = world(half_long, 0.0, ridge)
        roof.add_quad(front_left, front_right, ridge_right, ridge_left)
        roof.add_quad(back_right, back_left, ridge_left, ridge_right)
        roof.add_triangle(front_left, ridge_left, back_left)
        roof.add_triangle(front_right, back_right, ridge_right)
        # Close the triangular gable ends with wall material.
        gables.add_triangle(front_left, back_left, ridge_left)
        gables.add_triangle(front_right, ridge_right, back_right)
    else:
        if long_len > short_len * 1.35:
            inset = half_short * 0.9
            ridge_left = world(-half_long + inset, 0.0, ridge)
            ridge_right = world(half_long - inset, 0.0, ridge)
            roof.add_quad(front_left, front_right, ridge_right, ridge_left)
            roof.add_quad(back_right, back_left, ridge_left, ridge_right)
            roof.add_triangle(front_left, ridge_left, back_left)
            roof.add_triangle(front_right, back_right, ridge_right)
        else:
            apex = world(0.0, 0.0, ridge)
            roof.add_triangle(front_left, front_right, apex)
            roof.add_triangle(front_right, back_right, apex)
            roof.add_triangle(back_right, back_left, apex)
            roof.add_triangle(back_left, front_left, apex)

    parts = [roof]
    if gables.triangles:
        parts.append(gables)
    return parts
