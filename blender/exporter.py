"""Write validated GLB, glTF, metadata and geometry exports."""
from __future__ import annotations

import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .camera_generator import suggest_camera
from .glb_writer import export_gltf_files, validate_glb, validate_gltf


class ExportError(RuntimeError):
    pass


def export_scene(scene, output_dir: Path, *, engine: str = "core") -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    model_id = scene.model_id
    engine_key = str(engine or "core").lower()
    files_written: dict[str, Path] = {}
    validation: dict[str, Any] = {}
    generator = "GeoTwin geometry core"
    if engine_key == "blender":
        glb_path, gltf_path, blender_version = _export_with_blender(scene, output_dir, model_id)
        files_written["glb"] = glb_path
        files_written["gltf"] = gltf_path
        generator = f"Blender {blender_version} · GeoTwin"
    else:
        export = export_gltf_files(
            scene.graph,
            output_dir,
            model_id=model_id,
            project_id=scene.project_id,
            building_names={building["id"]: building["name"] for building in scene.buildings},
            generator=generator,
        )
        files_written["glb"] = export["glb"]
        files_written["gltf"] = export["gltf"]

    geometry_path = output_dir / "geometry.json"
    geometry = _geometry_document(scene)
    geometry_path.write_text(json.dumps(geometry, indent=2) + "\n", encoding="utf-8")
    files_written["geometry"] = geometry_path
    files_written["metadata"] = output_dir / "metadata.json"

    glb_validation = validate_glb(files_written["glb"])
    gltf_validation = validate_gltf(files_written["gltf"])
    geometry_validation = validate_geometry_document(geometry, scene)
    valid = all(result.get("valid") for result in (glb_validation, gltf_validation, geometry_validation))
    validation = {
        "valid": valid,
        "checks": [
            "GLB structure: " + ("pass" if glb_validation.get("valid") else "fail"),
            "glTF structure: " + ("pass" if gltf_validation.get("valid") else "fail"),
            "Geometry document: " + ("pass" if geometry_validation.get("valid") else "fail"),
        ],
        "glb": glb_validation,
        "gltf": gltf_validation,
        "geometry": geometry_validation,
    }
    metadata = _metadata_document(scene, files_written, validation, generator)
    metadata_validation = validate_metadata_document(metadata)
    validation["metadata"] = metadata_validation
    validation["valid"] = bool(validation["valid"] and metadata_validation["valid"])
    metadata["validation"] = validation
    files_written["metadata"].write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    if not validation["valid"]:
        errors = []
        for result in (glb_validation, gltf_validation, metadata_validation):
            errors.extend(result.get("errors") or [])
            if result is metadata_validation:
                errors.extend(result.get("warnings") or [])
        raise ExportError("Export validation failed: " + "; ".join(errors[:8]))
    return {
        "metadata": metadata,
        "geometry": geometry,
        "files": {key: str(path) for key, path in files_written.items()},
        "validation": validation,
        "bytes": {key: path.stat().st_size for key, path in files_written.items()},
    }


def _coordinate_system(scene) -> dict:
    origin = scene.origin if isinstance(scene.origin, dict) else scene.origin.as_dict()
    return {
        "type": "local-enu",
        "origin": {"lat": float(origin.get("lat", 0.0)), "lon": float(origin.get("lon", 0.0))},
        "axes": {"x": "east", "y": "up", "z": "south"},
        "units": "metres",
        "up_axis": "Y",
        "north_axis": "-Z",
        "note": "Longitude/latitude are converted to metres; degrees are never used as distances.",
    }


def _metadata_document(scene, files_written: dict[str, Path], validation: dict, generator: str) -> dict:
    bounds = scene.graph.bounds()
    included_layers = sorted({part.layer for part in scene.graph.parts if part.triangles})
    camera = suggest_camera(bounds)
    buildings = [building for building in scene.buildings]
    files = {
        "glb": files_written["glb"].name,
        "gltf": files_written["gltf"].name,
        "metadata": files_written["metadata"].name,
        "geometry": files_written["geometry"].name,
    }
    samples = sum(1 for building in buildings if scene.dataset.get("is_sample") or building.get("warnings"))
    return {
        "schema_version": "1.0",
        "model_id": scene.model_id,
        "project_id": scene.project_id,
        "generated_at": scene.generated_at,
        "engine": generator,
        "coordinate_system": _coordinate_system(scene),
        "files": files,
        "bounds": bounds,
        "included_layers": included_layers,
        "camera": camera,
        "buildings": buildings,
        "building_count": len(buildings),
        "buildings_with_geometry": sum(1 for building in buildings if building.get("has_geometry")),
        "floors_documented": sum(int(building.get("floors_documented") or 0) for building in buildings),
        "terrain": scene.terrain_meta,
        "paths": scene.paths_meta,
        "sources": scene.sources,
        "warnings": scene.warnings,
        "dataset": scene.dataset,
        "location": scene.location,
        "capabilities": {
            "select_buildings": True,
            "toggle_layers": included_layers,
            "switch_documented_floors": any(
                any(floor.get("authorized") for floor in building.get("floors", []))
                for building in buildings
            ),
            "authorized_interiors": any(
                building.get("interior", {}).get("authorized") for building in buildings
            ),
            "day_night": "client-rendered",
        },
        "stats": {
            **scene.graph.stats(),
            "export_bytes": {
                key: path.stat().st_size for key, path in files_written.items() if path.exists()
            },
        },
        "unknowns": [warning for warning in scene.warnings if warning],
        "validation": validation,
    }


def _geometry_document(scene) -> dict:
    buildings = []
    for building in scene.buildings:
        floors = []
        for floor in building.get("floors") or []:
            floors.append({
                "id": floor.get("id"),
                "level": floor.get("level"),
                "name": floor.get("name"),
                "elevation_m": floor.get("elevation_m"),
                "height_m": floor.get("height_m"),
                "plan_status": floor.get("plan_status"),
                "authorized": bool(floor.get("authorized")),
                "rooms": [
                    {
                        "id": room.get("id"),
                        "name": room.get("name"),
                        "type": room.get("type"),
                        "level": room.get("level"),
                        "area_m2": room.get("area_m2"),
                        "confidence": room.get("confidence"),
                        "centroid": room.get("centroid"),
                        "polygon_local": room.get("polygon_local") or [],
                    }
                    for room in floor.get("rooms") or []
                ] if floor.get("authorized") else [],
                "corridors": [
                    {
                        "id": room.get("id"),
                        "name": room.get("name"),
                        "centroid": room.get("centroid"),
                        "polygon_local": room.get("polygon_local") or [],
                    }
                    for room in floor.get("corridors") or []
                ] if floor.get("authorized") else [],
            })
        buildings.append({
            "id": building.get("id"),
            "name": building.get("name"),
            "geometry_status": building.get("geometry_status"),
            "confidence": building.get("confidence"),
            "height_m": building.get("height_m"),
            "height_estimated": building.get("height_estimated"),
            "floors_documented": building.get("floors_documented"),
            "floors_total": building.get("floors_total"),
            "floor_height_m": building.get("floor_height_m"),
            "elevation_m": building.get("elevation_m"),
            "footprint": building.get("footprint"),
            "footprint_local": building.get("footprint_local") or [],
            "coordinate_system": building.get("coordinate_system") or "wgs84",
            "has_geometry": building.get("has_geometry"),
            "floors": floors,
        })
    return {
        "schema_version": "1.0",
        "model_id": scene.model_id,
        "project_id": scene.project_id,
        "coordinate_system": _coordinate_system(scene),
        "bounds": scene.graph.bounds(),
        "buildings": buildings,
        "terrain": scene.terrain_meta,
        "paths": scene.paths_meta,
        "included_layers": sorted({part.layer for part in scene.graph.parts if part.triangles}),
        "sources": scene.sources,
        "warnings": scene.warnings,
        "dataset": scene.dataset,
    }


def validate_metadata_document(metadata: dict) -> dict:
    checks: list[str] = []
    errors: list[str] = []
    warnings: list[str] = []
    required = {
        "schema_version", "model_id", "project_id", "coordinate_system", "files",
        "bounds", "included_layers", "buildings", "sources", "warnings",
    }
    missing = sorted(required - set(metadata))
    if missing:
        errors.append(f"Metadata is missing required fields: {', '.join(missing)}")
    else:
        checks.append("Required metadata fields present")
    origin = metadata.get("coordinate_system", {}).get("origin", {})
    if not all(_finite(origin.get(key)) for key in ("lat", "lon")):
        errors.append("Coordinate-system origin is invalid.")
    else:
        checks.append("Origin is finite")
    if metadata.get("coordinate_system", {}).get("units") != "metres":
        errors.append("Coordinate system must use metres.")
    bounds = metadata.get("bounds") or {}
    if not all(_finite(bounds.get(key)) for key in ("minX", "maxX", "minY", "maxY", "minZ", "maxZ")):
        errors.append("Model bounds are not finite.")
    else:
        checks.append("Bounds are finite")
    for building in metadata.get("buildings") or []:
        if not building.get("id"):
            errors.append("A building is missing an id.")
        if building.get("interior", {}).get("authorized"):
            authorized_floors = [floor for floor in building.get("floors") or [] if floor.get("authorized")]
            if not authorized_floors:
                errors.append(f"{building.get('id')}: interior authorization claimed without an authorized floor.")
            for floor in authorized_floors:
                if not floor.get("document_ref"):
                    errors.append(f"{building.get('id')}: authorized floor has no document reference.")
                if floor.get("plan_status") not in {"authorized", "documented"}:
                    errors.append(f"{building.get('id')}: authorized floor has invalid plan status.")
        if building.get("geometry_status") in {"missing", "unknown"} and building.get("has_geometry"):
            warnings.append(f"{building.get('id')}: geometry is present for an unknown/missing footprint status; review provenance.")
    files = metadata.get("files") or {}
    for key in ("glb", "gltf", "metadata", "geometry"):
        if not files.get(key):
            errors.append(f"Metadata files.{key} is missing.")
    if not errors:
        checks.append("Building provenance rules")
    if metadata.get("warnings") is None:
        errors.append("Warnings must be a list (it may be empty).")
    return {"valid": not errors, "checks": checks, "errors": errors, "warnings": warnings}


def validate_geometry_document(geometry: dict, scene) -> dict:
    errors: list[str] = []
    checks: list[str] = []
    if not isinstance(geometry.get("buildings"), list):
        errors.append("Geometry buildings must be a list.")
    else:
        checks.append("Buildings list present")
    ids = set()
    for building in geometry.get("buildings") or []:
        building_id = building.get("id")
        if not building_id or building_id in ids:
            errors.append(f"Missing or duplicate building id: {building_id!r}")
        ids.add(building_id)
        footprint = building.get("footprint")
        if footprint is not None:
            if footprint.get("type") not in {"Polygon", "MultiPolygon"}:
                errors.append(f"{building_id}: footprint is not valid GeoJSON.")
            else:
                for polygon in footprint.get("coordinates") or []:
                    rings = polygon if footprint.get("type") == "MultiPolygon" else [polygon]
                    if not rings or len(rings[0]) < 4:
                        errors.append(f"{building_id}: footprint outer ring has fewer than 4 positions.")
        if building.get("floors") and any(floor.get("authorized") for floor in building["floors"]):
            checks.append(f"{building_id}: authorized floor metadata")
    if not errors:
        checks.append("Geometry footprints structurally valid")
    return {"valid": not errors, "checks": checks, "errors": errors}


def _finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


# ----------------------------------------------------------------- Blender


def _export_with_blender(scene, output_dir: Path, model_id: str) -> tuple[Path, Path, str]:
    try:
        import bpy  # noqa: F401
    except ImportError as error:  # pragma: no cover - exercised only in Blender
        raise ExportError(
            "Blender export was requested but bpy is unavailable. Install Blender or use the core exporter."
        ) from error
    glb_path = output_dir / f"{model_id}.glb"
    gltf_path = output_dir / f"{model_id}.gltf"
    blender_version = _create_blender_scene(scene)
    import bpy  # noqa: PLC0415

    common = {
        "filepath": str(glb_path),
        "export_format": "GLB",
        "export_apply": True,
        "export_extras": True,
        "export_yup": True,
        "export_cameras": False,
        "export_lights": False,
        "use_selection": False,
    }
    try:
        bpy.ops.export_scene.gltf(**common)
    except TypeError:
        bpy.ops.export_scene.gltf(filepath=str(glb_path), export_format="GLB")
    common["filepath"] = str(gltf_path)
    common["export_format"] = "GLTF_EMBEDDED"
    try:
        bpy.ops.export_scene.gltf(**common)
    except TypeError:
        bpy.ops.export_scene.gltf(filepath=str(gltf_path), export_format="GLTF_EMBEDDED")
    if not glb_path.exists() or glb_path.stat().st_size < 20:
        raise ExportError("Blender did not produce a GLB export.")
    return glb_path, gltf_path, blender_version


def _create_blender_scene(scene) -> str:  # pragma: no cover - requires Blender
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    world = bpy.data.worlds.new("GeoTwinWorld")
    world.use_nodes = True
    bpy.context.scene.world = world
    scene_settings = bpy.context.scene
    scene_settings.unit_settings.system = "METRIC"
    scene_settings.unit_settings.scale_length = 1.0
    materials = {}
    for key, material in scene.graph.materials.items():
        mat = bpy.data.materials.new(name=material.name)
        mat.use_nodes = True
        mat.diffuse_color = material.base_color
        mat.use_backface_culling = not material.double_sided
        if material.alpha_mode == "BLEND":
            mat.blend_method = "BLEND"
        nodes = mat.node_tree.nodes
        principled = nodes.get("Principled BSDF")
        if principled:
            inputs = principled.inputs
            if "Base Color" in inputs:
                inputs["Base Color"].default_value = material.base_color
            if "Metallic" in inputs:
                inputs["Metallic"].default_value = material.metallic
            if "Roughness" in inputs:
                inputs["Roughness"].default_value = material.roughness
            if "Alpha" in inputs:
                inputs["Alpha"].default_value = material.base_color[3]
            for emission_name in ("Emission Color", "Emission"):
                if emission_name in inputs:
                    inputs[emission_name].default_value = (*material.emissive, 1.0)
                    break
        materials[key] = mat

    def empty(name, parent=None, **properties):
        obj = bpy.data.objects.new(name, None)
        bpy.context.collection.objects.link(obj)
        if parent:
            obj.parent = parent
        for key, value in properties.items():
            obj[key] = value
        return obj

    building_nodes = {}
    layer_nodes = {}
    for building in scene.buildings:
        building_nodes[building["id"]] = empty(
            f"Building_{building['id']}",
            building_id=building["id"],
            name=building["name"],
            selectable=True,
        )
    for part in scene.graph.parts:
        if not part.triangles:
            continue
        mesh = bpy.data.meshes.new(part.name)
        mesh.from_pydata(part.vertices, [], part.triangles)
        mesh.update()
        if mesh.validate(verbose=False):
            # validate returns True if corrections were made; those are safe.
            pass
        obj = bpy.data.objects.new(part.name, mesh)
        bpy.context.collection.objects.link(obj)
        obj["building_id"] = part.building_id
        obj["layer"] = part.layer
        if part.floor_level is not None:
            obj["floor_level"] = part.floor_level
        material = materials.get(part.material)
        if material:
            mesh.materials.append(material)
        if part.building_id and part.building_id in building_nodes:
            building_root = building_nodes[part.building_id]
            if part.layer == "interiors" and part.floor_level is not None:
                key = (part.building_id, "interiors")
                if key not in layer_nodes:
                    interior = empty(f"Interior_{part.building_id}", parent=building_root, layer="interiors", building_id=part.building_id)
                    layer_nodes[key] = interior
                floor_key = (part.building_id, "floor", part.floor_level)
                if floor_key not in layer_nodes:
                    layer_nodes[floor_key] = empty(
                        f"Floor_{part.floor_level}_{part.building_id}",
                        parent=layer_nodes[key],
                        layer="interiors",
                        floor_level=part.floor_level,
                        building_id=part.building_id,
                    )
                obj.parent = layer_nodes[floor_key]
            else:
                key = (part.building_id, part.layer)
                if key not in layer_nodes:
                    layer_nodes[key] = empty(
                        f"{part.layer.title()}_{part.building_id}",
                        parent=building_root,
                        layer=part.layer,
                        building_id=part.building_id,
                    )
                obj.parent = layer_nodes[key]
    camera = bpy.data.cameras.new("GeoTwinCamera")
    camera.lens = 32
    camera_obj = bpy.data.objects.new("GeoTwinCamera", camera)
    bpy.context.collection.objects.link(camera_obj)
    suggested = suggest_camera(scene.graph.bounds())
    camera_obj.location = suggested["eye"]
    direction = (
        suggested["target"][0] - suggested["eye"][0],
        suggested["target"][1] - suggested["eye"][1],
        suggested["target"][2] - suggested["eye"][2],
    )
    import mathutils

    camera_obj.rotation_euler = mathutils.Vector(direction).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.camera = camera_obj
    return str(bpy.app.version_string)
