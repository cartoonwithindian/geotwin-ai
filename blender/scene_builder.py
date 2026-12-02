"""Build the shared geometry graph from researched GeoJSON + provenance."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .building_generator import generate_building
from .camera_generator import suggest_camera
from .geo_projection import LocalProjection, derive_origin
from .mesh_builder import ModelGraph
from .polygon_utils import bounds
from .spec_adapter import adapt_geometry_spec, looks_like_geometry_spec
from .terrain_generator import generate_paths, generate_terrain, prepare_samples


@dataclass
class SceneResult:
    graph: ModelGraph
    project_id: str
    model_id: str
    location: dict
    origin: dict
    buildings: list[dict]
    terrain_meta: dict
    paths_meta: list[dict]
    sources: list[dict]
    warnings: list[str]
    dataset: dict
    generated_at: str
    raw_input: dict = field(default_factory=dict)


def load_input(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Input must be a JSON object.")
    if "buildings" not in data and isinstance(data.get("project"), dict):
        data = data["project"]
    return data


def build_scene(
    data: dict,
    *,
    project_id: str | None = None,
    model_id: str | None = None,
) -> SceneResult:
    if not isinstance(data, dict):
        raise ValueError("Geometry input must be a JSON object.")
    if looks_like_geometry_spec(data):
        # Agent 1's geometry handoff document: adapt documented field names and
        # the ENU convention without fabricating unknown values.
        data = adapt_geometry_spec(data)
    origin = derive_origin(data)
    projection = LocalProjection(origin)
    graph = ModelGraph()
    samples = prepare_samples(data, projection)
    buildings: list[dict] = []
    warnings: list[str] = []

    for index, building in enumerate(data.get("buildings") or []):
        if not isinstance(building, dict):
            continue
        result = generate_building(building, index, projection, samples)
        buildings.append(result.metadata)
        for part in result.parts:
            graph.add(part)
        for warning in result.warnings:
            graph.add_warning(warning)
    warnings.extend(graph.warnings)

    path_parts, paths_meta, path_warnings = generate_paths(data, projection, samples)
    warnings.extend(path_warnings)
    for part in path_parts:
        graph.add(part)

    extent = _scene_extent(buildings, path_parts)
    terrain_part, terrain_meta, terrain_warnings = generate_terrain(
        data, projection, extent, samples,
    )
    warnings.extend(terrain_warnings)
    if terrain_part is not None:
        graph.add(terrain_part)

    data_warnings = [str(warning) for warning in data.get("warnings") or [] if warning]
    warnings = _dedupe(warnings + data_warnings)
    dataset = data.get("dataset") if isinstance(data.get("dataset"), dict) else {}
    if dataset.get("is_sample") and not any("synthetic" in warning.lower() for warning in warnings):
        warnings.append("Synthetic sample dataset: geometry is illustrative and must not be treated as a survey.")
    graph.warnings = _dedupe(graph.warnings + warnings)
    graph.metadata = {
        "project_id": project_id or data.get("project_id") or "project",
        "buildings": buildings,
        "terrain": terrain_meta,
        "paths": paths_meta,
    }

    location = _normalise_location(data, origin)
    sources = _normalise_sources(
        data.get("sources") or [],
        [source for building in data.get("buildings") or [] for source in (building.get("sources") or [])],
    )
    project_identifier = str(project_id or data.get("project_id") or data.get("id") or "geotwin-project")
    model_identifier = _safe_model_id(model_id or data.get("model_id") or project_identifier)
    return SceneResult(
        graph=graph,
        project_id=project_identifier,
        model_id=model_identifier,
        location=location,
        origin=projection.origin.as_dict(),
        buildings=buildings,
        terrain_meta=terrain_meta,
        paths_meta=paths_meta,
        sources=sources,
        warnings=warnings,
        dataset=dataset,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        raw_input=data,
    )


def _scene_extent(buildings: Sequence[dict], path_parts: Sequence) -> dict:
    combined = None
    for building in buildings:
        local = building.get("footprint_local") or []
        if not local:
            continue
        rings = [ring for polygon in local for ring in polygon]
        bounds_value = bounds([[tuple(point) for point in ring] for ring in rings])
        combined = _union_extent(combined, bounds_value)
    for part in path_parts:
        if part.vertices:
            xs = [vertex[0] for vertex in part.vertices]
            zs = [vertex[2] for vertex in part.vertices]
            value = {
                "minX": min(xs), "maxX": max(xs), "minZ": min(zs), "maxZ": max(zs),
                "width": max(xs) - min(xs), "depth": max(zs) - min(zs),
            }
            combined = _union_extent(combined, value)
    if not combined or combined["width"] < 2 or combined["depth"] < 2:
        return {"minX": -45.0, "maxX": 45.0, "minZ": -45.0, "maxZ": 45.0, "width": 90.0, "depth": 90.0}
    return combined


def _union_extent(first: dict | None, second: dict) -> dict:
    if not first:
        return dict(second)
    min_x = min(first["minX"], second["minX"])
    max_x = max(first["maxX"], second["maxX"])
    min_z = min(first["minZ"], second["minZ"])
    max_z = max(first["maxZ"], second["maxZ"])
    return {
        "minX": min_x, "maxX": max_x, "minZ": min_z, "maxZ": max_z,
        "width": max_x - min_x, "depth": max_z - min_z,
    }


def _normalise_location(data: dict, origin) -> dict:
    raw = data.get("location") if isinstance(data.get("location"), dict) else {}
    return {
        "name": str(raw.get("name") or raw.get("display_name") or "Unnamed location"),
        "display_name": str(raw.get("display_name") or ""),
        "address": str(raw.get("address") or ""),
        "lat": _finite_or(raw.get("lat"), origin.lat),
        "lon": _finite_or(raw.get("lon"), origin.lon),
        "elevation_m": _finite_or(raw.get("elevation_m"), 0.0),
        "bbox": raw.get("bbox"),
        "country": raw.get("country"),
        "timezone": raw.get("timezone"),
    }


def _normalise_sources(*collections) -> list[dict]:
    sources: list[dict] = []
    seen: set[str] = set()
    for source in [item for collection in collections for item in collection or []]:
        if not isinstance(source, dict):
            if isinstance(source, str) and source.strip():
                source = {"title": source.strip(), "type": "source"}
            else:
                continue
        identifier = str(source.get("id") or source.get("url") or source.get("title") or "")
        if not identifier or identifier in seen:
            continue
        seen.add(identifier)
        sources.append({
            "id": identifier,
            "title": str(source.get("title") or "Untitled source"),
            "type": str(source.get("type") or "source"),
            "url": source.get("url") or None,
            "provider": source.get("provider"),
            "retrieved_at": source.get("retrieved_at"),
            "license": source.get("license"),
            "confidence": _finite_or(source.get("confidence"), None),
        })
    return sources


def _safe_model_id(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value).strip()).strip("-._")
    return cleaned[:80] or "geotwin-model"


def _finite_or(value, fallback):
    try:
        number = float(value)
        return number if math.isfinite(number) else fallback
    except (TypeError, ValueError):
        return fallback


def _dedupe(values: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))
