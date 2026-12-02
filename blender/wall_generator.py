"""Extrude footprint rings into watertight-ish facade bands."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .mesh_builder import MeshPart
from .polygon_utils import Point, centroid, normal_for_edge


@dataclass
class WallSurface:
    polygon_index: int
    wall_index: int
    a: Point
    b: Point
    normal: Point
    length: float

    def point_at(self, fraction: float) -> Point:
        return (
            self.a[0] + (self.b[0] - self.a[0]) * fraction,
            self.a[1] + (self.b[1] - self.a[1]) * fraction,
        )


@dataclass
class WallResult:
    parts: list[MeshPart] = field(default_factory=list)
    surfaces: list[WallSurface] = field(default_factory=list)


def generate_walls(
    building: dict,
    polygons: Sequence[Sequence[Sequence[Point]]],
    *,
    base_y: float,
    height: float,
    material: str,
    thickness: float = 0.24,
) -> WallResult:
    if not polygons:
        return WallResult()
    building_id = str(building.get("id", "building"))
    part = MeshPart(
        name=f"Walls_{building_id}",
        layer="walls",
        material=material,
        building_id=building_id,
        extras={"geometry_status": building.get("geometry_status"), "wall_thickness_m": thickness},
    )
    surfaces: list[WallSurface] = []
    for polygon_index, polygon in enumerate(polygons):
        if not polygon:
            continue
        reference = centroid(polygon[0])
        for ring_index, ring in enumerate(polygon):
            if len(ring) < 3:
                continue
            for edge_index, a in enumerate(ring):
                b = ring[(edge_index + 1) % len(ring)]
                dx, dz = b[0] - a[0], b[1] - a[1]
                length = (dx * dx + dz * dz) ** 0.5
                if length < 0.08:
                    continue
                normal = normal_for_edge(a, b, reference)
                # For the outer ring the solid is behind the outward normal.
                # For a hole the solid is on the outward-normal side.
                solid_direction = (-normal[0], -normal[1]) if ring_index == 0 else normal
                ia = (a[0] + solid_direction[0] * thickness, a[1] + solid_direction[1] * thickness)
                ib = (b[0] + solid_direction[0] * thickness, b[1] + solid_direction[1] * thickness)
                bottom = float(base_y)
                top = float(base_y) + float(height)
                a0 = (a[0], bottom, a[1])
                b0 = (b[0], bottom, b[1])
                a1 = (a[0], top, a[1])
                b1 = (b[0], top, b[1])
                ia0 = (ia[0], bottom, ia[1])
                ib0 = (ib[0], bottom, ib[1])
                ia1 = (ia[0], top, ia[1])
                ib1 = (ib[0], top, ib[1])
                part.add_quad(a0, b0, b1, a1)          # outside face
                part.add_quad(ib0, ia0, ia1, ib1)      # inside face
                part.add_quad(a1, b1, ib1, ia1)        # top band
                part.add_quad(a0, ia0, ia1, a1)        # start return
                part.add_quad(b0, b1, ib1, ib0)        # end return
                if ring_index == 0:
                    outward = (-solid_direction[0], -solid_direction[1])
                    surfaces.append(
                        WallSurface(
                            polygon_index=polygon_index,
                            wall_index=edge_index,
                            a=a,
                            b=b,
                            normal=outward,
                            length=length,
                        )
                    )
    if not part.triangles:
        return WallResult()
    return WallResult(parts=[part], surfaces=surfaces)


def add_facade_panel(
    part: MeshPart,
    surface: WallSurface,
    fraction: float,
    y_center: float,
    width: float,
    height: float,
    depth: float,
    *,
    outward_offset: float = 0.025,
) -> None:
    """Place an oriented panel on a wall surface (windows, doors, signs)."""
    fraction = max(0.0, min(1.0, float(fraction)))
    half_width = min(width, surface.length * 0.96) / 2.0
    along = max(0.0, min(surface.length - half_width, fraction * surface.length))
    along = max(half_width, along)
    cx = surface.a[0] + (surface.b[0] - surface.a[0]) * (along / surface.length)
    cz = surface.a[1] + (surface.b[1] - surface.a[1]) * (along / surface.length)
    nx, nz = surface.normal
    cx += nx * outward_offset
    cz += nz * outward_offset
    tangent = (surface.b[0] - surface.a[0], 0.0, surface.b[1] - surface.a[1])
    normal = (nx, 0.0, nz)
    part.add_oriented_box(
        center=(cx, y_center, cz),
        size=(min(width, surface.length * 0.96), height, depth),
        tangent=tangent,
        up=(0.0, 1.0, 0.0),
        normal=normal,
    )
