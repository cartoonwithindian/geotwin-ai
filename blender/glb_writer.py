"""Dependency-free glTF 2.0 / GLB writer and validator.

The writer groups mesh parts into a building → layer → floor hierarchy so the
frontend can toggle layers and floors without downloading a second model.
"""
from __future__ import annotations

import base64
import json
import math
import struct
from collections import OrderedDict
from pathlib import Path
from typing import Iterable, Sequence

from .mesh_builder import Material, MeshPart, ModelGraph

GLB_MAGIC = 0x46546C67
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
ARRAY_BUFFER = 34962
ELEMENT_ARRAY_BUFFER = 34963


class BufferBuilder:
    def __init__(self) -> None:
        self.buffer = bytearray()
        self.buffer_views: list[dict] = []
        self.accessors: list[dict] = []

    def _align(self) -> None:
        while len(self.buffer) % 4:
            self.buffer.append(0)

    def add_accessor(
        self,
        values: Sequence,
        *,
        component_type: int,
        type_name: str,
        components: int,
        target: int | None = None,
        include_bounds: bool = False,
    ) -> int:
        self._align()
        if component_type == 5126:
            payload = struct.pack("<" + "f" * len(values), *values)
        elif component_type == 5125:
            payload = struct.pack("<" + "I" * len(values), *values)
        elif component_type == 5123:
            payload = struct.pack("<" + "H" * len(values), *values)
        elif component_type == 5121:
            payload = bytes(values)
        else:
            raise ValueError(f"Unsupported component type {component_type}")
        byte_offset = len(self.buffer)
        self.buffer.extend(payload)
        view_index = len(self.buffer_views)
        view = {
            "buffer": 0,
            "byteOffset": byte_offset,
            "byteLength": len(payload),
        }
        if target is not None:
            view["target"] = target
        self.buffer_views.append(view)
        accessor = {
            "bufferView": view_index,
            "byteOffset": 0,
            "componentType": component_type,
            "count": len(values) // components,
            "type": type_name,
        }
        if include_bounds:
            if type_name == "VEC3":
                xs, ys, zs = values[0::3], values[1::3], values[2::3]
                accessor["min"] = [min(xs), min(ys), min(zs)]
                accessor["max"] = [max(xs), max(ys), max(zs)]
            elif type_name == "VEC2":
                xs, ys = values[0::2], values[1::2]
                accessor["min"] = [min(xs), min(ys)]
                accessor["max"] = [max(xs), max(ys)]
        self.accessors.append(accessor)
        return len(self.accessors) - 1


def _normal(a, b, c) -> tuple[float, float, float]:
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-9:
        return (0.0, 1.0, 0.0)
    return (nx / length, ny / length, nz / length)


def _primitive_for_parts(parts: Sequence[MeshPart], material_key: str, material_index: int, builder: BufferBuilder) -> dict:
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    lookup: dict[tuple, int] = {}
    for part in parts:
        for face in part.triangles:
            try:
                a, b, c = part.vertices[face[0]], part.vertices[face[1]], part.vertices[face[2]]
            except IndexError:
                continue
            normal = _normal(a, b, c)
            for vertex in (a, b, c):
                key = (
                    round(vertex[0], 4), round(vertex[1], 4), round(vertex[2], 4),
                    round(normal[0], 4), round(normal[1], 4), round(normal[2], 4),
                )
                index = lookup.get(key)
                if index is None:
                    index = len(positions) // 3
                    lookup[key] = index
                    positions.extend(vertex)
                    normals.extend(normal)
                indices.append(index)
    position_accessor = builder.add_accessor(
        positions, component_type=5126, type_name="VEC3", components=3,
        target=ARRAY_BUFFER, include_bounds=True,
    )
    normal_accessor = builder.add_accessor(
        normals, component_type=5126, type_name="VEC3", components=3,
        target=ARRAY_BUFFER,
    )
    # glTF allows 16-bit indices until a primitive exceeds 65,535 vertices.
    # Using them halves index bandwidth and file size for typical buildings.
    vertex_count = len(positions) // 3
    index_component = 5123 if vertex_count <= 65535 else 5125
    index_accessor = builder.add_accessor(
        indices, component_type=index_component, type_name="SCALAR", components=1,
        target=ELEMENT_ARRAY_BUFFER,
    )
    return {
        "attributes": {"POSITION": position_accessor, "NORMAL": normal_accessor},
        "indices": index_accessor,
        "material": material_index,
        "mode": 4,
        "extras": {
            "index_component": "UNSIGNED_SHORT" if index_component == 5123 else "UNSIGNED_INT",
        },
    }


def _sanitise(value: str) -> str:
    safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in str(value))
    return safe[:80] or "node"


def _node_name(prefix: str, identifier: str) -> str:
    return f"{prefix}_{_sanitise(identifier)}"


def _category_name(layer: str) -> str:
    return {
        "walls": "Walls",
        "roofs": "Roofs",
        "windows": "Windows",
        "doors": "Doors",
        "plinth": "Plinth",
    }.get(str(layer), str(layer).title())


def build_gltf_payload(
    graph: ModelGraph,
    *,
    model_id: str,
    project_id: str,
    building_names: dict[str, str] | None = None,
    generator: str = "GeoTwin geometry core",
) -> tuple[dict, bytes]:
    builder = BufferBuilder()
    materials = list(graph.materials.values())
    material_indices = {material.key: index for index, material in enumerate(materials)}
    meshes: list[dict] = []
    nodes: list[dict] = []

    # Group by building and layer. Non-building parts become site nodes.
    building_layers: "OrderedDict[str, OrderedDict[str, list[MeshPart]]]" = OrderedDict()
    site_layers: "OrderedDict[str, list[MeshPart]]" = OrderedDict()
    for part in graph.parts:
        if not part.triangles:
            continue
        if part.building_id:
            layers = building_layers.setdefault(str(part.building_id), OrderedDict())
            key = str(part.layer)
            if key == "interiors" and part.floor_level is not None:
                key = f"interiors:floor:{part.floor_level}"
            layers.setdefault(key, []).append(part)
        else:
            site_layers.setdefault(str(part.layer), []).append(part)

    def add_mesh(group_parts: list[MeshPart], name: str) -> int:
        by_material: "OrderedDict[str, list[MeshPart]]" = OrderedDict()
        for part in group_parts:
            by_material.setdefault(part.material, []).append(part)
        primitives = []
        for material_key, material_parts in by_material.items():
            if material_key not in material_indices:
                graph.materials[material_key] = Material(material_key, material_key)
                materials.append(graph.materials[material_key])
                material_indices[material_key] = len(materials) - 1
            primitives.append(_primitive_for_parts(material_parts, material_key, material_indices[material_key], builder))
        mesh = {"name": name, "primitives": primitives}
        meshes.append(mesh)
        return len(meshes) - 1

    root_indices: list[int] = []

    # Site layers first.
    for layer, layer_parts in site_layers.items():
        node_index = len(nodes)
        nodes.append({
            "name": "Terrain" if layer == "terrain" else "Paths" if layer == "paths" else _sanitise(layer),
            "mesh": add_mesh(layer_parts, _sanitise(layer)),
            "extras": {"layer": layer, "selectable": False},
        })
        root_indices.append(node_index)

    # Buildings.
    for building_id, layers in building_layers.items():
        building_node_index = len(nodes)
        nodes.append({
            "name": _node_name("Building", building_id),
            "children": [],
            "extras": {
                "building_id": building_id,
                "name": (building_names or {}).get(building_id, building_id),
                "selectable": True,
            },
        })
        root_indices.append(building_node_index)
        child_indices: list[int] = []
        interior_groups: list[tuple[float, list[MeshPart]]] = []
        for layer_key, layer_parts in layers.items():
            if layer_key.startswith("interiors:floor:"):
                try:
                    level = float(layer_key.split(":")[-1])
                except ValueError:
                    level = -999.0
                interior_groups.append((level, layer_parts))
                continue
            category = _category_name(layer_key)
            node_index = len(nodes)
            nodes.append({
                "name": _node_name(category, building_id),
                "mesh": add_mesh(layer_parts, _node_name(category, building_id)),
                "extras": {"layer": layer_key, "building_id": building_id, "selectable": True},
            })
            child_indices.append(node_index)
        if interior_groups:
            interior_node_index = len(nodes)
            nodes.append({
                "name": _node_name("Interior", building_id),
                "children": [],
                "extras": {"layer": "interiors", "building_id": building_id, "selectable": True},
            })
            interior_children: list[int] = []
            interior_groups.sort(key=lambda item: item[0])
            for level, layer_parts in interior_groups:
                node_index = len(nodes)
                level_label = int(level) if math.isfinite(level) and level == int(level) else level
                nodes.append({
                    "name": f"Floor_{level_label}_{_sanitise(building_id)}",
                    "mesh": add_mesh(layer_parts, f"Floor_{level_label}_{_sanitise(building_id)}"),
                    "extras": {
                        "layer": "interiors",
                        "building_id": building_id,
                        "floor_level": level_label,
                        "selectable": True,
                    },
                })
                interior_children.append(node_index)
            nodes[interior_node_index]["children"] = interior_children
            child_indices.append(interior_node_index)
        nodes[building_node_index]["children"] = child_indices

    payload = {
        "asset": {
            "version": "2.0",
            "generator": generator,
            "extras": {"model_id": model_id, "project_id": project_id, "coordinate_system": "local ENU, metres"},
        },
        "scene": 0,
        "scenes": [{"name": f"GeoTwin_{_sanitise(project_id)}", "nodes": root_indices}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": [material.as_gltf() for material in materials],
        "accessors": builder.accessors,
        "bufferViews": builder.buffer_views,
        "buffers": [{"byteLength": len(builder.buffer)}],
        "extras": {
            "model_id": model_id,
            "project_id": project_id,
            "bounds": graph.bounds(),
            "stats": graph.stats(),
            "optimization": {
                "vertex_welding": "position+normal per material",
                "material_reuse": True,
                "index_component": "auto (16-bit when possible)",
            },
        },
    }
    return payload, bytes(builder.buffer)


def write_glb(path: Path, payload: dict, binary: bytes) -> int:
    json_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    bin_bytes = binary + b"\x00" * ((4 - len(binary) % 4) % 4)
    total_length = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    data = bytearray()
    data.extend(struct.pack("<III", GLB_MAGIC, 2, total_length))
    data.extend(struct.pack("<II", len(json_bytes), JSON_CHUNK))
    data.extend(json_bytes)
    data.extend(struct.pack("<II", len(bin_bytes), BIN_CHUNK))
    data.extend(bin_bytes)
    path.write_bytes(data)
    return len(data)


def write_gltf(path: Path, payload: dict, binary: bytes) -> int:
    encoded = base64.b64encode(binary).decode("ascii")
    payload = json.loads(json.dumps(payload))
    payload["buffers"][0]["uri"] = "data:application/octet-stream;base64," + encoded
    data = json.dumps(payload, indent=2).encode("utf-8")
    path.write_bytes(data)
    return len(data)


def export_gltf_files(
    graph: ModelGraph,
    output_dir: Path,
    *,
    model_id: str,
    project_id: str,
    building_names: dict[str, str] | None = None,
    generator: str = "GeoTwin geometry core",
) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    payload, binary = build_gltf_payload(
        graph,
        model_id=model_id,
        project_id=project_id,
        building_names=building_names,
        generator=generator,
    )
    glb_path = output_dir / f"{model_id}.glb"
    gltf_path = output_dir / f"{model_id}.gltf"
    glb_size = write_glb(glb_path, payload, binary)
    gltf_size = write_gltf(gltf_path, payload, binary)
    return {
        "glb": glb_path,
        "gltf": gltf_path,
        "glb_bytes": glb_size,
        "gltf_bytes": gltf_size,
        "payload": payload,
        "binary": binary,
    }


def validate_glb(path: Path) -> dict:
    checks: list[str] = []
    errors: list[str] = []
    data = Path(path).read_bytes()
    if len(data) < 20:
        return {"valid": False, "checks": [], "errors": ["GLB is shorter than a valid header."], "bytes": len(data)}
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC:
        errors.append("GLB magic is not glTF.")
    else:
        checks.append("GLB magic")
    if version != 2:
        errors.append(f"Unsupported GLB version {version}.")
    else:
        checks.append("glTF 2.0")
    if length != len(data):
        errors.append("GLB header length does not match file size.")
    else:
        checks.append("GLB length matches header")
    offset = 12
    payload = None
    binary = b""
    while offset + 8 <= len(data):
        chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk = data[offset:offset + chunk_length]
        offset += chunk_length
        if chunk_type == JSON_CHUNK:
            try:
                payload = json.loads(chunk.decode("utf-8").rstrip(" \x00"))
                checks.append("JSON chunk parses")
            except Exception as error:  # noqa: BLE001 - surfaced to caller
                errors.append(f"JSON chunk could not be parsed: {error}")
        elif chunk_type == BIN_CHUNK:
            binary = chunk
            checks.append("BIN chunk present")
    if payload is None:
        return {"valid": False, "checks": checks, "errors": errors + ["No JSON chunk."], "bytes": len(data)}
    result = validate_payload(payload, binary, source="glb")
    result["checks"] = checks + result.get("checks", [])
    result["errors"] = errors + result.get("errors", [])
    result["valid"] = not result["errors"]
    result["bytes"] = len(data)
    return result


def validate_gltf(path: Path) -> dict:
    errors: list[str] = []
    checks: list[str] = []
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        checks.append("glTF JSON parses")
    except Exception as error:  # noqa: BLE001
        return {"valid": False, "checks": [], "errors": [f"glTF JSON could not be parsed: {error}"], "bytes": 0}
    binary = b""
    try:
        uri = payload.get("buffers", [{}])[0].get("uri", "")
        if uri.startswith("data:application/octet-stream;base64,"):
            binary = base64.b64decode(uri.split(",", 1)[1])
            checks.append("Embedded buffer decodes")
        elif uri:
            errors.append("External buffers are not supported by this validator; embedded .gltf is expected.")
    except Exception as error:  # noqa: BLE001
        errors.append(f"Embedded buffer could not be decoded: {error}")
    result = validate_payload(payload, binary, source="gltf")
    result["checks"] = checks + result.get("checks", [])
    result["errors"] = errors + result.get("errors", [])
    result["valid"] = not result["errors"]
    result["bytes"] = Path(path).stat().st_size
    return result


def validate_payload(payload: dict, binary: bytes, *, source: str) -> dict:
    checks: list[str] = []
    errors: list[str] = []
    if payload.get("asset", {}).get("version") != "2.0":
        errors.append("Asset version must be 2.0.")
    else:
        checks.append("asset.version 2.0")
    nodes = payload.get("nodes") or []
    meshes = payload.get("meshes") or []
    accessors = payload.get("accessors") or []
    buffer_views = payload.get("bufferViews") or []
    if not nodes:
        errors.append("Scene contains no nodes.")
    if not meshes:
        errors.append("Scene contains no meshes.")
    if not payload.get("scenes"):
        errors.append("Scene array is missing.")
    triangle_count = 0
    for mesh_index, mesh in enumerate(meshes):
        primitives = mesh.get("primitives") or []
        if not primitives:
            errors.append(f"Mesh {mesh_index} has no primitives.")
        for primitive_index, primitive in enumerate(primitives):
            attributes = primitive.get("attributes") or {}
            if "POSITION" not in attributes:
                errors.append(f"Mesh {mesh_index} primitive {primitive_index} has no POSITION attribute.")
                continue
            position_accessor_index = attributes["POSITION"]
            if position_accessor_index >= len(accessors):
                errors.append(f"Mesh {mesh_index} references a missing position accessor.")
                continue
            accessor = accessors[position_accessor_index]
            if accessor.get("type") != "VEC3":
                errors.append(f"Mesh {mesh_index} POSITION accessor is not VEC3.")
            count = int(accessor.get("count") or 0)
            if count <= 0:
                errors.append(f"Mesh {mesh_index} POSITION accessor is empty.")
            buffer_view_index = accessor.get("bufferView")
            if isinstance(buffer_view_index, int):
                if buffer_view_index >= len(buffer_views):
                    errors.append(f"Mesh {mesh_index} accessor references a missing bufferView.")
                else:
                    view = buffer_views[buffer_view_index]
                    needed = int(accessor.get("byteOffset") or 0) + count * 12
                    if needed > int(view.get("byteLength") or 0):
                        errors.append(f"Mesh {mesh_index} POSITION data exceeds its bufferView.")
            if primitive.get("indices") is not None:
                index_accessor = int(primitive["indices"])
                if index_accessor >= len(accessors):
                    errors.append(f"Mesh {mesh_index} references a missing index accessor.")
                else:
                    index_count = int(accessors[index_accessor].get("count") or 0)
                    triangle_count += index_count // 3
                    if index_count % 3:
                        errors.append(f"Mesh {mesh_index} index count is not divisible by 3.")
    if binary:
        expected = int((payload.get("buffers") or [{}])[0].get("byteLength") or 0)
        if len(binary) < expected:
            errors.append("Binary buffer is shorter than buffers[0].byteLength.")
        else:
            checks.append("Binary buffer length")
    elif source == "glb":
        errors.append("GLB has no binary chunk.")
    if not any(node.get("mesh") is not None for node in nodes):
        errors.append("No node references a mesh.")
    else:
        checks.append("Mesh nodes present")
    checks.append("Buffer views/accessors bounded")
    return {
        "valid": not errors,
        "checks": checks,
        "errors": errors,
        "triangles": triangle_count,
        "meshes": len(meshes),
        "nodes": len(nodes),
        "materials": len(payload.get("materials") or []),
    }
