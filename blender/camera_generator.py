"""Suggested camera framing shared by Blender and the Three.js viewer."""
from __future__ import annotations

import math


def suggest_camera(bounds: dict) -> dict:
    center = bounds.get("center") or [0.0, 0.0, 0.0]
    width = max(1.0, float(bounds.get("width") or 1.0))
    depth = max(1.0, float(bounds.get("depth") or 1.0))
    height = max(1.0, float(bounds.get("height") or 1.0))
    radius = max(width, depth, height) * 0.5
    distance = max(28.0, radius / math.tan(math.radians(21.0)) * 1.15)
    target = [center[0], center[1] * 0.55, center[2]]
    # Approach from the south-east so the local rotation reads well.
    direction = (0.78, 0.62, 0.74)
    length = math.sqrt(sum(value * value for value in direction))
    eye = [
        target[0] + direction[0] / length * distance,
        target[1] + direction[1] / length * distance,
        target[2] + direction[2] / length * distance,
    ]
    return {
        "eye": [round(value, 2) for value in eye],
        "target": [round(value, 2) for value in target],
        "up": [0.0, 1.0, 0.0],
        "fov_deg": 42,
        "near_m": 0.2,
        "far_m": round(distance * 6.0 + radius, 1),
        "distance_m": round(distance, 2),
        "preset": "south-east aerial",
    }


def building_focus(building_meta: dict, site_bounds: dict) -> dict:
    centroid = building_meta.get("centroid") or site_bounds.get("center") or [0, 5, 0]
    height = max(4.0, float(building_meta.get("height_m") or 10.0))
    footprint = building_meta.get("bounds") or {}
    radius = max(
        8.0,
        float(footprint.get("width") or 10.0) * 0.5,
        float(footprint.get("depth") or 10.0) * 0.5,
        height * 0.5,
    )
    distance = max(20.0, radius * 3.2)
    return {
        "eye": [centroid[0] + distance * 0.7, centroid[1] + distance * 0.42, centroid[2] + distance * 0.8],
        "target": centroid,
        "distance_m": round(distance, 2),
    }
