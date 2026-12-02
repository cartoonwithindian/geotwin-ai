"""Mesh-part and material primitives shared by the geometry generators."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from .polygon_utils import Point, triangulate


@dataclass
class Material:
    key: str
    name: str
    base_color: tuple[float, float, float, float] = (0.6, 0.6, 0.6, 1.0)
    metallic: float = 0.0
    roughness: float = 0.8
    double_sided: bool = True
    alpha_mode: str = "OPAQUE"
    emissive: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def as_gltf(self) -> dict:
        pbr = {
            "baseColorFactor": list(self.base_color),
            "metallicFactor": max(0.0, min(1.0, float(self.metallic))),
            "roughnessFactor": max(0.0, min(1.0, float(self.roughness))),
        }
        material = {
            "name": self.name,
            "pbrMetallicRoughness": pbr,
            "doubleSided": bool(self.double_sided),
        }
        if self.alpha_mode in {"BLEND", "MASK"}:
            material["alphaMode"] = self.alpha_mode
            if self.alpha_mode == "MASK":
                material["alphaCutoff"] = 0.45
        if any(value > 0 for value in self.emissive):
            material["emissiveFactor"] = list(self.emissive)
        return material


@dataclass
class MeshPart:
    name: str
    layer: str
    material: str
    building_id: str | None = None
    floor_level: int | None = None
    extras: dict = field(default_factory=dict)
    vertices: list[tuple[float, float, float]] = field(default_factory=list)
    triangles: list[tuple[int, int, int]] = field(default_factory=list)
    _lookup: dict[tuple[float, float, float], int] = field(default_factory=dict, repr=False)

    def add_vertex(self, point: Sequence[float]) -> int:
        x, y, z = (float(point[0]), float(point[1]), float(point[2]))
        key = (round(x, 5), round(y, 5), round(z, 5))
        index = self._lookup.get(key)
        if index is None:
            index = len(self.vertices)
            self.vertices.append((x, y, z))
            self._lookup[key] = index
        return index

    def add_triangle(self, a: Sequence[float], b: Sequence[float], c: Sequence[float]) -> None:
        ia, ib, ic = self.add_vertex(a), self.add_vertex(b), self.add_vertex(c)
        if ia == ib or ib == ic or ia == ic:
            return
        self.triangles.append((ia, ib, ic))

    def add_quad(self, a, b, c, d) -> None:
        self.add_triangle(a, b, c)
        self.add_triangle(a, c, d)

    def add_horizontal_rings(self, rings: Sequence[Sequence[Point]], y: float, *, up: bool = True) -> None:
        for triangle in triangulate(rings):
            points = [(point[0], float(y), point[1]) for point in triangle]
            if up:
                self.add_triangle(points[0], points[2], points[1])
            else:
                self.add_triangle(points[0], points[1], points[2])

    def add_corners(self, corners: Sequence[Sequence[float]]) -> None:
        """Add a six-sided box from eight corners in this order.

        0..3 form the bottom ring, 4..7 the corresponding top ring.
        Winding is intentionally double-sided in the generated materials.
        """
        c = [tuple(float(v) for v in corner) for corner in corners]
        self.add_quad(c[0], c[3], c[2], c[1])
        self.add_quad(c[4], c[5], c[6], c[7])
        self.add_quad(c[0], c[1], c[5], c[4])
        self.add_quad(c[1], c[2], c[6], c[5])
        self.add_quad(c[2], c[3], c[7], c[6])
        self.add_quad(c[3], c[0], c[4], c[7])

    def add_oriented_box(
        self,
        center: Sequence[float],
        size: Sequence[float],
        tangent: Sequence[float] = (1.0, 0.0, 0.0),
        up: Sequence[float] = (0.0, 1.0, 0.0),
        normal: Sequence[float] = (0.0, 0.0, 1.0),
        *,
        skew: float = 0.0,
    ) -> None:
        cx, cy, cz = center
        sx, sy, sz = size
        tx, ty, tz = _normalise(tangent)
        ux, uy, uz = _normalise(up)
        nx, ny, nz = _normalise(normal)
        corners = []
        for along in (-1, 1):
            for up_sign in (-1, 1):
                for along_normal in (-1, 1):
                    x = cx + tx * (along * sx / 2.0) + ux * (up_sign * sy / 2.0) + nx * (along_normal * sz / 2.0)
                    y = cy + ty * (along * sx / 2.0) + uy * (up_sign * sy / 2.0) + ny * (along_normal * sz / 2.0)
                    z = cz + tz * (along * sx / 2.0) + uz * (up_sign * sy / 2.0) + nz * (along_normal * sz / 2.0)
                    corners.append((x, y, z))
        # Reorder into a bottom ring (up=-1) followed by the matching top ring
        # (up=+1), which is what ``add_corners`` expects.
        ordered = [
            corners[0], corners[4], corners[5], corners[1],
            corners[2], corners[6], corners[7], corners[3],
        ]
        self.add_corners(ordered)

    def bounds(self) -> dict:
        if not self.vertices:
            return {"minX": 0.0, "maxX": 0.0, "minY": 0.0, "maxY": 0.0, "minZ": 0.0, "maxZ": 0.0}
        xs, ys, zs = zip(*self.vertices)
        return {
            "minX": min(xs), "maxX": max(xs),
            "minY": min(ys), "maxY": max(ys),
            "minZ": min(zs), "maxZ": max(zs),
        }


def _normalise(vector: Sequence[float]) -> tuple[float, float, float]:
    x, y, z = float(vector[0]), float(vector[1]), float(vector[2])
    length = math.sqrt(x * x + y * y + z * z) or 1.0
    return x / length, y / length, z / length


def material_library() -> dict[str, Material]:
    return {
        "wall": Material("wall", "Warm sandstone facade", (0.54, 0.48, 0.40, 1.0), 0.0, 0.88),
        "wall_secondary": Material("wall_secondary", "Secondary facade", (0.42, 0.45, 0.44, 1.0), 0.0, 0.9),
        "wall_documented": Material("wall_documented", "Documented facade", (0.63, 0.58, 0.50, 1.0), 0.0, 0.82),
        "roof": Material("roof", "Roof membrane", (0.20, 0.23, 0.23, 1.0), 0.0, 0.95),
        "roof_unknown": Material("roof_unknown", "Unknown roof marker", (0.28, 0.26, 0.22, 1.0), 0.0, 1.0),
        "window_glass": Material("window_glass", "Estimated glazing", (0.20, 0.40, 0.46, 0.48), 0.12, 0.18, True, "BLEND"),
        "window_frame": Material("window_frame", "Window frames", (0.09, 0.12, 0.13, 1.0), 0.35, 0.45),
        "door": Material("door", "Door leaf", (0.16, 0.19, 0.18, 1.0), 0.12, 0.62),
        "door_frame": Material("door_frame", "Door frame", (0.09, 0.11, 0.11, 1.0), 0.25, 0.5),
        "interior_floor": Material("interior_floor", "Documented floor finish", (0.28, 0.35, 0.34, 1.0), 0.0, 0.92),
        "corridor_floor": Material("corridor_floor", "Corridor finish", (0.36, 0.39, 0.35, 1.0), 0.0, 0.94),
        "interior_wall": Material("interior_wall", "Interior partitions", (0.56, 0.54, 0.48, 1.0), 0.0, 0.9),
        "floor_slab": Material("floor_slab", "Floor slab", (0.32, 0.32, 0.30, 1.0), 0.0, 1.0),
        "terrain": Material("terrain", "Terrain", (0.15, 0.20, 0.17, 1.0), 0.0, 1.0),
        "path": Material("path", "Campus footway", (0.36, 0.35, 0.30, 1.0), 0.0, 0.98),
        "service_path": Material("service_path", "Service lane", (0.24, 0.25, 0.24, 1.0), 0.0, 0.98),
        "plinth": Material("plinth", "Building plinth", (0.28, 0.27, 0.24, 1.0), 0.0, 1.0),
    }


@dataclass
class ModelGraph:
    parts: list[MeshPart] = field(default_factory=list)
    materials: dict[str, Material] = field(default_factory=material_library)
    warnings: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    def add(self, part: MeshPart) -> None:
        if part.triangles:
            self.parts.append(part)

    def add_warning(self, warning: str) -> None:
        if warning not in self.warnings:
            self.warnings.append(warning)

    def bounds(self) -> dict:
        vertices = [vertex for part in self.parts for vertex in part.vertices]
        if not vertices:
            return {
                "minX": -10.0, "maxX": 10.0, "minY": 0.0, "maxY": 10.0,
                "minZ": -10.0, "maxZ": 10.0, "width": 20.0, "depth": 20.0, "height": 10.0,
                "center": [0.0, 5.0, 0.0],
            }
        xs, ys, zs = zip(*vertices)
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        min_z, max_z = min(zs), max(zs)
        return {
            "minX": min_x, "maxX": max_x,
            "minY": min_y, "maxY": max_y,
            "minZ": min_z, "maxZ": max_z,
            "width": max_x - min_x, "height": max_y - min_y, "depth": max_z - min_z,
            "center": [(min_x + max_x) / 2.0, (min_y + max_y) / 2.0, (min_z + max_z) / 2.0],
        }

    def stats(self) -> dict:
        return {
            "parts": len(self.parts),
            "vertices": sum(len(part.vertices) for part in self.parts),
            "triangles": sum(len(part.triangles) for part in self.parts),
            "materials": len(self.materials),
        }
