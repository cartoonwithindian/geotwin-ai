"""Prepare geometry specifications for Agent 2's 3D reconstruction pipeline.

The spec preserves source coordinates (EPSG:4326) and adds local ENU metres
(+X east, +Y north, +Z up) around a declared origin. No height is invented:
documented/mapped heights stay in ``height_meters``; an explicitly labelled
estimate may be supplied separately for extrusion previews.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.config import Settings
from core.domain import ResolvedLocation
from core.geo import geometry_area_m2, local_enu
from core.time import isoformat_utc

logger = logging.getLogger(__name__)

FLOOR_HEIGHT_ESTIMATE_M = 3.2


@dataclass
class GeometryPreparation:
    spec: dict[str, Any]
    spec_path: str | None
    geojson_path: str
    spec_url: str | None
    geojson_url: str
    warnings: list[str] = field(default_factory=list)
    building_count: int = 0
    estimated_height_count: int = 0


class GeometryAgent:
    name = "geometry"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def prepare(
        self,
        *,
        project_id: str,
        location: ResolvedLocation,
        buildings: list[dict[str, Any]],
        documents: list[dict[str, Any]] | None = None,
        model_id: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> GeometryPreparation:
        documents = documents or []
        warnings: list[str] = []
        origin = {
            "latitude": location.latitude,
            "longitude": location.longitude,
            "altitude_meters": 0.0,
        }
        spec_buildings: list[dict[str, Any]] = []
        estimated_count = 0
        interior_by_building: dict[str, list[dict[str, Any]]] = {}
        for document in documents:
            building_id = document.get("building_id")
            facts = document.get("facts") or {}
            interior = facts.get("interior_spec")
            if building_id and interior:
                interior_by_building.setdefault(building_id, []).append(interior)

        for building in buildings:
            footprint = building.get("footprint")
            enu_geometry = _to_enu_geometry(footprint, location.latitude, location.longitude)
            floor_info = building.get("floor_information") or {}
            height_info = building.get("height_information") or {}
            floors = building.get("floors")
            height = building.get("height_meters")
            floor_status = floor_info.get("status", "unknown")
            height_status = height_info.get("status", "unknown")
            estimated_height = None
            estimation_basis = None
            if (
                height is None
                and isinstance(floors, int)
                and floors > 0
                and floor_status in {"verified", "estimated"}
            ):
                estimated_height = round(floors * FLOOR_HEIGHT_ESTIMATE_M, 2)
                estimation_basis = (
                    f"ESTIMATE ONLY: {floors} storeys × {FLOOR_HEIGHT_ESTIMATE_M} m/storey. "
                    "The height is not documented and must be displayed as estimated."
                )
                estimated_count += 1
            if height is None and estimated_height is None:
                warnings.append(
                    f"Building {building.get('name') or building.get('building_id')} has no "
                    "documented height or floor count; no height was fabricated."
                )
            spec_buildings.append(
                {
                    "building_id": building["building_id"],
                    "name": building.get("name"),
                    "building_type": building.get("building_type"),
                    "footprint_geojson": footprint,
                    "footprint_enu": enu_geometry,
                    "footprint_area_m2": round(geometry_area_m2(footprint), 2),
                    "floors": floors,
                    "floor_status": floor_status,
                    "floor_sources": floor_info.get("sources", []),
                    "height_meters": height,
                    "height_status": height_status,
                    "height_sources": height_info.get("sources", []),
                    "estimated_height_meters": estimated_height,
                    "height_estimation_basis": estimation_basis,
                    "confidence": building.get("confidence", 0.0),
                    "attributes": building.get("attributes", {}),
                    "interior": interior_by_building.get(building["building_id"], []),
                }
            )

        roads = [
            {
                "name": road.get("name"),
                "highway": road.get("highway"),
                "geometry_geojson": road.get("geometry"),
                "geometry_enu": _to_enu_line(
                    road.get("geometry"), location.latitude, location.longitude
                ),
            }
            for road in (location.roads or [])
        ]
        if not buildings:
            warnings.append("No buildings are available; a model cannot be reconstructed.")

        spec = {
            "schema_version": "1.0.0",
            "model_id": model_id,
            "project_id": project_id,
            "created_at": isoformat_utc(),
            "units": "meters",
            "crs": {
                "source": "EPSG:4326",
                "model": "local-ENU",
                "origin": origin,
                "convention": "+X east, +Y north, +Z up; positions are [east, north] metres.",
                "projection": "Equirectangular approximation around the origin.",
            },
            "location": {
                "name": location.name,
                "display_name": location.display_name,
                "latitude": location.latitude,
                "longitude": location.longitude,
                "boundary": location.boundary,
                "confidence": location.confidence,
            },
            "buildings": spec_buildings,
            "roads": roads,
            "interior_policy": (
                "Only explicitly dimensioned authorized-document rooms are included. "
                "Rooms are unplaced unless a verified layout provides coordinates. "
                "Corridors and security-sensitive layouts are not inferred."
            ),
            "defaults": {
                "floor_height_m": FLOOR_HEIGHT_ESTIMATE_M,
                "floor_height_is_estimate": True,
                "missing_height_policy": "Do not extrude a fabricated height without an estimated label.",
            },
            "options": options or {},
            "warnings": warnings,
        }

        project_dir = self.settings.projects_dir / project_id / "geojson"
        project_dir.mkdir(parents=True, exist_ok=True)
        geojson_path = project_dir / "location.geojson"
        geojson = _feature_collection(location, buildings, warnings)
        await asyncio.to_thread(_write_json, geojson_path, geojson)

        spec_path: Path | None = None
        if model_id:
            job_dir = self.settings.model_jobs_dir / model_id
            job_dir.mkdir(parents=True, exist_ok=True)
            spec_path = job_dir / "geometry.json"
            await asyncio.to_thread(_write_json, spec_path, spec)
            manifest = {
                "schema_version": "1.0.0",
                "model_id": model_id,
                "project_id": project_id,
                "created_at": spec["created_at"],
                "geometry_spec": "geometry.json",
                "units": "meters",
                "source_crs": "EPSG:4326",
                "model_crs": "local-ENU",
                "building_count": len(spec_buildings),
                "expected_output": "model.glb (glTF 2.0 binary)",
                "contract_version": "1.0.0",
            }
            await asyncio.to_thread(_write_json, job_dir / "manifest.json", manifest)

        base = self.settings.public_base_url.rstrip("/")
        return GeometryPreparation(
            spec=spec,
            spec_path=str(spec_path) if spec_path else None,
            geojson_path=str(geojson_path),
            spec_url=(f"{base}/files/model_jobs/{model_id}/geometry.json" if model_id else None),
            geojson_url=f"{base}/files/projects/{project_id}/geojson/location.geojson",
            warnings=warnings,
            building_count=len(spec_buildings),
            estimated_height_count=estimated_count,
        )


def _to_enu_geometry(footprint: dict[str, Any] | None, origin_lat: float, origin_lon: float) -> Any:
    if not footprint:
        return None
    kind = footprint.get("type")
    if kind == "Polygon":
        return [
            [
                [round(x, 3), round(y, 3)]
                for x, y in [
                    local_enu(position[1], position[0], origin_lat, origin_lon) for position in ring
                ]
            ]
            for ring in footprint.get("coordinates") or []
        ]
    if kind == "MultiPolygon":
        return [
            [
                [
                    [round(x, 3), round(y, 3)]
                    for x, y in [
                        local_enu(position[1], position[0], origin_lat, origin_lon)
                        for position in ring
                    ]
                ]
                for ring in polygon
            ]
            for polygon in footprint.get("coordinates") or []
        ]
    return None


def _to_enu_line(
    geometry: dict[str, Any] | None, origin_lat: float, origin_lon: float
) -> list[list[float]] | None:
    if not geometry or geometry.get("type") != "LineString":
        return None
    points = []
    for position in geometry.get("coordinates") or []:
        if len(position) >= 2:
            east, north = local_enu(position[1], position[0], origin_lat, origin_lon)
            points.append([round(east, 3), round(north, 3)])
    return points or None


def _feature_collection(
    location: ResolvedLocation, buildings: list[dict[str, Any]], warnings: list[str]
) -> dict[str, Any]:
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "id": "location",
            "geometry": {"type": "Point", "coordinates": [location.longitude, location.latitude]},
            "properties": {
                "name": location.name,
                "display_name": location.display_name,
                "kind": "location",
            },
        }
    ]
    if location.boundary:
        features.append(
            {
                "type": "Feature",
                "id": "boundary",
                "geometry": location.boundary,
                "properties": {"name": location.name, "kind": "boundary"},
            }
        )
    for building in buildings:
        if not building.get("footprint"):
            continue
        features.append(
            {
                "type": "Feature",
                "id": building["building_id"],
                "geometry": building["footprint"],
                "properties": {
                    "kind": "building",
                    "building_id": building["building_id"],
                    "name": building.get("name"),
                    "floors": building.get("floors"),
                    "height_meters": building.get("height_meters"),
                    "confidence": building.get("confidence"),
                },
            }
        )
    for road in location.roads or []:
        geometry = road.get("geometry")
        if geometry:
            features.append(
                {
                    "type": "Feature",
                    "id": f"road/{road.get('osm_id')}",
                    "geometry": geometry,
                    "properties": {
                        "kind": "road",
                        "name": road.get("name"),
                        "highway": road.get("highway"),
                    },
                }
            )
    return {
        "type": "FeatureCollection",
        "name": f"GeoTwin research export: {location.name}",
        "features": features,
        "attribution": ["© OpenStreetMap contributors"],
        "warnings": warnings,
        "crs_note": "GeoJSON coordinates are [longitude, latitude] in EPSG:4326.",
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
