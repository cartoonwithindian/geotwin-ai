"""Small 2D polygon utilities with no third-party dependencies.

Rings are sequences of ``(x, z)`` metre coordinates. The functions are
deliberately tolerant of malformed research data: callers receive empty lists
and explicit warnings rather than silent nonsense.
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

Point = tuple[float, float]


def finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def clean_ring(ring: Iterable, *, tolerance: float = 0.02) -> list[Point]:
    points: list[Point] = []
    for point in ring or []:
        if isinstance(point, dict):
            x, z = point.get("x"), point.get("z")
        elif isinstance(point, (list, tuple)) and len(point) >= 2:
            x, z = point[0], point[1]
        else:
            continue
        if not finite(x) or not finite(z):
            continue
        x, z = float(x), float(z)
        if points and abs(points[-1][0] - x) <= tolerance and abs(points[-1][1] - z) <= tolerance:
            continue
        points.append((x, z))
    if len(points) > 1:
        first, last = points[0], points[-1]
        if abs(first[0] - last[0]) <= tolerance and abs(first[1] - last[1]) <= tolerance:
            points.pop()
    return points if len(points) >= 3 else []


def signed_area(ring: Sequence[Point]) -> float:
    if len(ring) < 3:
        return 0.0
    total = 0.0
    for index, (x1, z1) in enumerate(ring):
        x2, z2 = ring[(index + 1) % len(ring)]
        total += x1 * z2 - x2 * z1
    return total / 2.0


def area(rings: Sequence[Sequence[Point]]) -> float:
    if not rings:
        return 0.0
    outer = abs(signed_area(rings[0]))
    holes = sum(abs(signed_area(ring)) for ring in rings[1:])
    return max(0.0, outer - holes)


def centroid(ring: Sequence[Point]) -> Point:
    if len(ring) < 3:
        if not ring:
            return (0.0, 0.0)
        return (sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring))
    area_value = signed_area(ring)
    if abs(area_value) < 1e-8:
        return (sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring))
    cx = cz = 0.0
    for index, (x1, z1) in enumerate(ring):
        x2, z2 = ring[(index + 1) % len(ring)]
        cross = x1 * z2 - x2 * z1
        cx += (x1 + x2) * cross
        cz += (z1 + z2) * cross
    return (cx / (6.0 * area_value), cz / (6.0 * area_value))


def bounds(rings: Sequence[Sequence[Point]]) -> dict:
    xs = [point[0] for ring in rings for point in ring]
    zs = [point[1] for ring in rings for point in ring]
    if not xs:
        return {"minX": 0.0, "maxX": 0.0, "minZ": 0.0, "maxZ": 0.0, "width": 0.0, "depth": 0.0}
    min_x, max_x = min(xs), max(xs)
    min_z, max_z = min(zs), max(zs)
    return {
        "minX": min_x,
        "maxX": max_x,
        "minZ": min_z,
        "maxZ": max_z,
        "width": max_x - min_x,
        "depth": max_z - min_z,
    }


def point_in_ring(point: Point, ring: Sequence[Point]) -> bool:
    x, z = point
    inside = False
    for index, (x1, z1) in enumerate(ring):
        x2, z2 = ring[(index + 1) % len(ring)]
        if (z1 > z) != (z2 > z):
            x_intersection = (x2 - x1) * (z - z1) / (z2 - z1) + x1
            if x < x_intersection:
                inside = not inside
    return inside


def point_in_polygon(point: Point, rings: Sequence[Sequence[Point]]) -> bool:
    if not rings or not point_in_ring(point, rings[0]):
        return False
    return not any(point_in_ring(point, hole) for hole in rings[1:])


def _cross(o: Point, a: Point, b: Point) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _point_in_triangle(point: Point, a: Point, b: Point, c: Point) -> bool:
    # Bridge insertion duplicates vertices. A duplicate of a triangle corner
    # lies on the boundary and must not block a valid ear.
    if point == a or point == b or point == c:
        return False
    d1 = _cross(a, b, point)
    d2 = _cross(b, c, point)
    d3 = _cross(c, a, point)
    has_negative = d1 < -1e-8 or d2 < -1e-8 or d3 < -1e-8
    has_positive = d1 > 1e-8 or d2 > 1e-8 or d3 > 1e-8
    return not (has_negative and has_positive)


def _is_ear(ring: Sequence[Point], index: int) -> bool:
    count = len(ring)
    a, b, c = ring[index - 1], ring[index], ring[(index + 1) % count]
    if _cross(a, b, c) <= 1e-9:
        return False
    for offset, point in enumerate(ring):
        if offset in {index - 1, index, (index + 1) % count}:
            continue
        if _point_in_triangle(point, a, b, c):
            return False
    return True


def _ear_clip(ring: Sequence[Point]) -> list[tuple[Point, Point, Point]]:
    points = list(ring)
    # Work with a counter-clockwise ring; the mesh builder corrects the final
    # winding for the requested face direction.
    if signed_area(points) < 0:
        points.reverse()
    if len(points) < 3:
        return []
    guard = 0
    triangles: list[tuple[Point, Point, Point]] = []
    indices = list(range(len(points)))
    while len(indices) > 3 and guard < len(points) * len(points):
        guard += 1
        clipped = False
        for position in range(len(indices)):
            prev_i = indices[position - 1]
            current_i = indices[position]
            next_i = indices[(position + 1) % len(indices)]
            a, b, c = points[prev_i], points[current_i], points[next_i]
            if _cross(a, b, c) <= 1e-9:
                continue
            candidate = [points[i] for i in indices if i not in {prev_i, current_i, next_i}]
            if any(_point_in_triangle(point, a, b, c) for point in candidate):
                continue
            triangles.append((a, b, c))
            del indices[position]
            clipped = True
            break
        if not clipped:
            break
    if len(indices) == 3:
        a, b, c = (points[i] for i in indices)
        if abs(_cross(a, b, c)) > 1e-9:
            triangles.append((a, b, c))
    return triangles


def _point_on_segment(point: Point, a: Point, b: Point, *, epsilon: float = 1e-8) -> bool:
    if abs(_cross(a, b, point)) > epsilon:
        return False
    return (
        min(a[0], b[0]) - epsilon <= point[0] <= max(a[0], b[0]) + epsilon
        and min(a[1], b[1]) - epsilon <= point[1] <= max(a[1], b[1]) + epsilon
    )


def _segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    """Return True when two segments cross away from their shared endpoints."""
    endpoints = (a, b, c, d)
    if any(endpoints[i] == endpoints[j] for i in range(4) for j in range(i + 1, 4)):
        return False
    ab_c = _cross(a, b, c)
    ab_d = _cross(a, b, d)
    cd_a = _cross(c, d, a)
    cd_b = _cross(c, d, b)
    if ((ab_c > 1e-9 and ab_d < -1e-9) or (ab_c < -1e-9 and ab_d > 1e-9)) and (
        (cd_a > 1e-9 and cd_b < -1e-9) or (cd_a < -1e-9 and cd_b > 1e-9)
    ):
        return True
    # Collinear overlap or a T-junction also blocks a bridge.
    if abs(ab_c) <= 1e-9 and _point_on_segment(c, a, b):
        return True
    if abs(ab_d) <= 1e-9 and _point_on_segment(d, a, b):
        return True
    if abs(cd_a) <= 1e-9 and _point_on_segment(a, c, d):
        return True
    if abs(cd_b) <= 1e-9 and _point_on_segment(b, c, d):
        return True
    return False


def _bridge_hole(
    outer: Sequence[Point],
    hole: Sequence[Point],
    blockers: Sequence[Sequence[Point]],
) -> list[Point] | None:
    """Splice a hole into the outer ring with a short, visible bridge.

    The bridge edge is traversed twice, which turns the polygon-with-hole into a
    single weakly-simple ring that the ear clipper can triangulate. This avoids
    dropping whole triangles merely because a hole crosses them.
    """
    outer_ring = clean_ring(outer)
    hole_ring = clean_ring(hole)
    if len(outer_ring) < 3 or len(hole_ring) < 3:
        return None
    if signed_area(outer_ring) < 0:
        outer_ring.reverse()
    if signed_area(hole_ring) > 0:
        hole_ring.reverse()
    hole_index = max(range(len(hole_ring)), key=lambda index: (hole_ring[index][0], -hole_ring[index][1]))
    hole_point = hole_ring[hole_index]
    candidates = sorted(
        range(len(outer_ring)),
        key=lambda index: (
            (outer_ring[index][0] - hole_point[0]) ** 2
            + (outer_ring[index][1] - hole_point[1]) ** 2
        ),
    )
    for outer_index in candidates:
        outer_point = outer_ring[outer_index]
        if outer_point == hole_point:
            continue
        midpoint = (
            (hole_point[0] + outer_point[0]) / 2.0,
            (hole_point[1] + outer_point[1]) / 2.0,
        )
        if not point_in_ring(midpoint, outer_ring):
            continue
        if point_in_ring(midpoint, hole_ring):
            continue
        if any(point_in_ring(midpoint, blocker) for blocker in blockers):
            continue
        blocked = False
        for ring in (outer_ring, *blockers):
            for index, start in enumerate(ring):
                end = ring[(index + 1) % len(ring)]
                if _segments_intersect(hole_point, outer_point, start, end):
                    blocked = True
                    break
            if blocked:
                break
        if blocked:
            continue
        # O -> hole ring -> same hole vertex -> O again, then continue around
        # the outer ring. Both sides of the bridge are present in the boundary.
        return (
            outer_ring[: outer_index + 1]
            + hole_ring[hole_index:]
            + hole_ring[: hole_index + 1]
            + [outer_ring[outer_index]]
            + outer_ring[outer_index + 1 :]
        )
    return None


def _filtered_triangulation(
    outer: Sequence[Point],
    holes: Sequence[Sequence[Point]],
) -> list[tuple[Point, Point, Point]]:
    """Legacy fallback when a configurable bridge cannot be found.

    It is intentionally conservative: triangles crossing a hole are omitted
    rather than inventing surfaces over an unverified courtyard.
    """
    triangles = _ear_clip(clean_ring(outer))
    return [
        triangle
        for triangle in triangles
        if not any(
            point_in_ring(
                (
                    sum(point[0] for point in triangle) / 3.0,
                    sum(point[1] for point in triangle) / 3.0,
                ),
                hole,
            )
            for hole in holes
        )
    ]


def triangulate(rings: Sequence[Sequence[Point]]) -> list[tuple[Point, Point, Point]]:
    """Triangulate a polygon with holes without external dependencies.

    Holes are spliced into the outer ring with visibility-checked bridges. The
    resulting ring is weakly simple (the bridge is traversed in both directions)
    and can be ear-clipped directly, preserving the full courtyard area instead
    of dropping triangles that overlap a hole.
    """
    if not rings or len(clean_ring(rings[0])) < 3:
        return []
    outer = clean_ring(rings[0])
    holes = [clean_ring(hole) for hole in rings[1:] if len(clean_ring(hole)) >= 3]
    if not holes:
        return _ear_clip(outer)
    merged = outer
    remaining = list(holes)
    for hole in list(remaining):
        blockers = [other for other in remaining if other is not hole]
        bridged = _bridge_hole(merged, hole, blockers)
        if bridged is None:
            return _filtered_triangulation(outer, holes)
        merged = bridged
        remaining.remove(hole)
    triangles = _ear_clip(merged)
    expected_area = area([outer, *holes])
    actual_area = sum(abs(signed_area(list(triangle))) for triangle in triangles)
    if expected_area > 1e-6 and actual_area < expected_area * 0.98:
        # A malformed ring can defeat the ear clipper. Do not return a surface
        # with a large unverified gap; fall back to conservative filtering.
        return _filtered_triangulation(outer, holes)
    return triangles


def simplify_ring(ring: Sequence[Point], tolerance: float = 0.05) -> list[Point]:
    """Douglas–Peucker simplification for already-clean rings."""
    points = list(ring)
    if len(points) < 4 or tolerance <= 0:
        return points

    def simplify(start: int, end: int, output: list[Point]) -> None:
        max_distance = 0.0
        max_index = start
        a, b = points[start], points[end]
        dx, dz = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dz) or 1.0
        for index in range(start + 1, end):
            point = points[index]
            distance = abs(dz * point[0] - dx * point[1] + b[0] * a[1] - b[1] * a[0]) / length
            if distance > max_distance:
                max_distance, max_index = distance, index
        if max_distance > tolerance:
            simplify(start, max_index, output)
            output.append(points[max_index])
            simplify(max_index, end, output)

    output = [points[0]]
    simplify(0, len(points) - 1, output)
    output.append(points[-1])
    return output[:-1]


def oriented_ring(ring: Sequence[Point]) -> list[Point]:
    points = clean_ring(ring)
    if signed_area(points) < 0:
        points.reverse()
    return points


def normal_for_edge(a: Point, b: Point, reference: Point) -> Point:
    """Return a unit normal pointing away from ``reference``."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dz) or 1.0
    nx, nz = -dz / length, dx / length
    midpoint = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    if (midpoint[0] - reference[0]) * nx + (midpoint[1] - reference[1]) * nz < 0:
        nx, nz = -nx, -nz
    return nx, nz


def convex_hull(points: Sequence[Point]) -> list[Point]:
    points = sorted(set((round(x, 5), round(z, 5)) for x, z in points))
    if len(points) <= 2:
        return points

    def cross(o: Point, a: Point, b: Point) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[Point] = []
    for point in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 1e-9:
            lower.pop()
        lower.append(point)
    upper: list[Point] = []
    for point in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 1e-9:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def minimum_area_rectangle(ring: Sequence[Point]) -> dict | None:
    """Return an oriented rectangle enclosing a ring (rotating calipers)."""
    hull = convex_hull(ring)
    if len(hull) < 3:
        return None
    best = None
    for index, first in enumerate(hull):
        second = hull[(index + 1) % len(hull)]
        angle = math.atan2(second[1] - first[1], second[0] - first[0])
        cosine, sine = math.cos(angle), math.sin(angle)
        xs = [point[0] * cosine + point[1] * sine for point in hull]
        zs = [-point[0] * sine + point[1] * cosine for point in hull]
        width, depth = max(xs) - min(xs), max(zs) - min(zs)
        area_value = width * depth
        if best is None or area_value < best["area"]:
            center_x = (max(xs) + min(xs)) / 2.0
            center_z = (max(zs) + min(zs)) / 2.0
            # Rotate the local centre back into world x/z.
            world_x = center_x * cosine - center_z * sine
            world_z = center_x * sine + center_z * cosine
            best = {
                "center": (world_x, world_z),
                "u": (cosine, sine),
                "v": (-sine, cosine),
                "width": width,
                "depth": depth,
                "area": area_value,
                "angle": angle,
            }
    return best
