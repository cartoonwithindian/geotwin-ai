"""Terrain grid and campus path ribbons derived from supplied samples."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

from .geo_projection import LocalProjection
from .mesh_builder import MeshPart
from .polygon_utils import finite

MAX_GRID_CELLS = 52


@dataclass
class TerrainResult:
    parts: list[MeshPart] = field(default_factory=list)
    terrain_meta: dict = field(default_factory=dict)
    paths_meta: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def prepare_samples(data: dict, projection: LocalProjection) -> list[tuple[float, float, float]]:
    terrain = data.get("terrain") or {}
    samples = terrain.get("samples") or []
    local: list[tuple[float, float, float]] = []
    coordinate_system = str(terrain.get("coordinate_system") or data.get("coordinate_system") or "wgs84").lower()
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        elevation = sample.get("elevation_m", sample.get("elevation", 0.0))
        if not finite(elevation):
            elevation = 0.0
        if coordinate_system == "local" or "x" in sample or "z" in sample:
            x, z = sample.get("x"), sample.get("z")
        else:
            lon, lat = sample.get("lon"), sample.get("lat")
            if finite(lon) and finite(lat):
                x, _, z = projection.project(float(lon), float(lat), 0.0)
            else:
                x = z = None
        if finite(x) and finite(z):
            local.append((float(x), float(z), float(elevation)))
    return local


def elevation_at(samples: Sequence[tuple[float, float, float]], x: float, z: float) -> float:
    if not samples:
        return 0.0
    best_distance = float("inf")
    best_elevation = 0.0
    weighted = 0.0
    weight_total = 0.0
    for sx, sz, se in samples:
        dx, dz = x - sx, z - sz
        distance_sq = dx * dx + dz * dz
        if distance_sq < 0.04:
            return se
        if distance_sq < best_distance:
            best_distance = distance_sq
            best_elevation = se
        weight = 1.0 / (distance_sq + 1.0)
        weighted += se * weight
        weight_total += weight
    if weight_total <= 0:
        return best_elevation
    return weighted / weight_total


def generate_terrain(
    data: dict,
    projection: LocalProjection,
    extent: dict,
    samples: Sequence[tuple[float, float, float]],
    *,
    margin: float = 28.0,
    material: str = "terrain",
) -> tuple[MeshPart | None, dict, list[str]]:
    warnings: list[str] = []
    width = max(40.0, float(extent.get("width") or 40.0))
    depth = max(40.0, float(extent.get("depth") or 40.0))
    min_x = float(extent.get("minX") or 0.0) - margin
    max_x = float(extent.get("maxX") or width) + margin
    min_z = float(extent.get("minZ") or 0.0) - margin
    max_z = float(extent.get("maxZ") or depth) + margin
    span_x, span_z = max_x - min_x, max_z - min_z
    # Limit cell count so giant study areas do not create runaway geometry.
    cells_x = min(MAX_GRID_CELLS, max(8, int(span_x / 8.0)))
    cells_z = min(MAX_GRID_CELLS, max(8, int(span_z / 8.0)))
    step_x, step_z = span_x / cells_x, span_z / cells_z
    part = MeshPart(
        name="Terrain",
        layer="terrain",
        material=material,
        extras={"sample_count": len(samples), "status": (data.get("terrain") or {}).get("status", "unknown")},
    )
    heights: list[list[float]] = []
    for iz in range(cells_z + 1):
        row = []
        z = min_z + step_z * iz
        for ix in range(cells_x + 1):
            x = min_x + step_x * ix
            row.append(elevation_at(samples, x, z))
        heights.append(row)

    min_height = min(min(row) for row in heights)
    for iz in range(cells_z):
        z0 = min_z + step_z * iz
        z1 = z0 + step_z
        for ix in range(cells_x):
            x0 = min_x + step_x * ix
            x1 = x0 + step_x
            h00, h10 = heights[iz][ix], heights[iz][ix + 1]
            h01, h11 = heights[iz + 1][ix], heights[iz + 1][ix + 1]
            part.add_quad(
                (x0, h00, z0),
                (x0, h01, z1),
                (x1, h11, z1),
                (x1, h10, z0),
            )
    # A thin skirt hides the terrain edge when the camera is low.
    skirt_bottom = min_height - 2.5
    boundary = [
        (min_x, min_z), (max_x, min_z), (max_x, max_z), (min_x, max_z),
    ]
    for index, (x, z) in enumerate(boundary):
        nx, nz = boundary[(index + 1) % len(boundary)]
        part.add_quad(
            (x, skirt_bottom, z), (nx, skirt_bottom, nz), (nx, min_height, nz), (x, min_height, z),
        )
    if not samples:
        warnings.append("No terrain elevation samples were supplied; terrain is a flat placeholder at y=0.")
    meta = {
        "status": (data.get("terrain") or {}).get("status", "estimated" if samples else "unknown"),
        "grid": {"cellsX": cells_x, "cellsZ": cells_z},
        "bbox": {
            "minX": min_x, "maxX": max_x, "minZ": min_z, "maxZ": max_z,
            "width": span_x, "depth": span_z,
        },
        "samples": [
            {"x": round(x, 3), "z": round(z, 3), "elevation_m": round(e, 3)}
            for x, z, e in samples
        ],
        "source": "supplied elevation samples" if samples else "flat fallback",
    }
    return part, meta, warnings


def generate_paths(
    data: dict,
    projection: LocalProjection,
    samples: Sequence[tuple[float, float, float]],
) -> tuple[list[MeshPart], list[dict], list[str]]:
    warnings: list[str] = []
    parts: list[MeshPart] = []
    metadata: list[dict] = []
    raw_paths = data.get("paths")
    if not isinstance(raw_paths, list):
        return parts, metadata, warnings
    for index, raw_path in enumerate(raw_paths):
        if not isinstance(raw_path, dict):
            continue
        path_id = str(raw_path.get("id") or f"path-{index + 1}")
        geometry = raw_path.get("geometry") or {}
        lines = _line_sequences(geometry, projection, raw_path.get("coordinate_system") or data.get("coordinate_system") or "wgs84")
        width = _clamp(raw_path.get("width_m"), 3.0, 0.8, 30.0)
        if not lines:
            warnings.append(f"Path {path_id} has no usable line geometry and was skipped.")
            continue
        kind = str(raw_path.get("kind") or "footway").lower()
        material = "service_path" if kind in {"service", "road"} else "path"
        part = MeshPart(
            name=f"Path_{path_id}",
            layer="paths",
            material=material,
            extras={"path_id": path_id, "kind": kind, "status": raw_path.get("status", "unknown")},
        )
        total_length = 0.0
        local_lines = []
        for line in lines:
            local_line = []
            for point_index, a in enumerate(line):
                if point_index == 0:
                    local_line.append((round(a[0], 3), round(a[1], 3)))
                if point_index == len(line) - 1:
                    continue
                b = line[point_index + 1]
                dx, dz = b[0] - a[0], b[1] - a[1]
                length = math.hypot(dx, dz)
                if length < 0.1:
                    continue
                total_length += length
                nx, nz = -dz / length * width / 2.0, dx / length * width / 2.0
                y_a = elevation_at(samples, a[0], a[1]) + 0.07
                y_b = elevation_at(samples, b[0], b[1]) + 0.07
                part.add_quad(
                    (a[0] - nx, y_a, a[1] - nz),
                    (a[0] + nx, y_a, a[1] + nz),
                    (b[0] + nx, y_b, b[1] + nz),
                    (b[0] - nx, y_b, b[1] - nz),
                )
                # Thin side faces keep the ribbon readable at grazing angles.
                part.add_quad(
                    (a[0] - nx, y_a - 0.07, a[1] - nz),
                    (b[0] - nx, y_b - 0.07, b[1] - nz),
                    (b[0] - nx, y_b, b[1] - nz),
                    (a[0] - nx, y_a, a[1] - nz),
                )
                part.add_quad(
                    (a[0] + nx, y_a, a[1] + nz),
                    (b[0] + nx, y_b, b[1] + nz),
                    (b[0] + nx, y_b - 0.07, b[1] + nz),
                    (a[0] + nx, y_a - 0.07, a[1] + nz),
                )
                if point_index + 1 < len(line):
                    local_line.append((round(b[0], 3), round(b[1], 3)))
            local_lines.append(local_line)
        if part.triangles:
            parts.append(part)
            metadata.append({
                "id": path_id,
                "name": raw_path.get("name") or path_id,
                "kind": kind,
                "width_m": width,
                "length_m": round(total_length, 1),
                "status": raw_path.get("status", "unknown"),
                "lines": local_lines,
            })
    return parts, metadata, warnings


def _line_sequences(geometry, projection: LocalProjection, coordinate_system: str) -> list[list[tuple[float, float]]]:
    if not isinstance(geometry, dict):
        return []
    geo_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    sequences = []
    if geo_type == "LineString":
        sequences = [coordinates]
    elif geo_type == "MultiLineString":
        sequences = coordinates or []
    elif geo_type in {"Polygon", "MultiPolygon"}:
        polygons = [coordinates] if geo_type == "Polygon" else coordinates or []
        sequences = [polygon[0] for polygon in polygons if polygon]
    local_lines: list[list[tuple[float, float]]] = []
    for sequence in sequences:
        line = []
        for point in sequence or []:
            if isinstance(point, dict):
                x, z = point.get("x"), point.get("z")
                local = True
            elif isinstance(point, (list, tuple)) and len(point) >= 2:
                x, z = point[0], point[1]
                local = coordinate_system == "local"
            else:
                continue
            if not (finite(x) and finite(z)):
                continue
            if local:
                line.append((float(x), float(z)))
            else:
                if abs(float(x)) > 180 or abs(float(z)) > 90:
                    continue
                px, _, pz = projection.project(float(x), float(z), 0.0)
                line.append((px, pz))
        if len(line) >= 2:
            local_lines.append(line)
    return local_lines


def _clamp(value, fallback: float, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = fallback
    if not math.isfinite(number):
        number = fallback
    return max(minimum, min(maximum, number))
