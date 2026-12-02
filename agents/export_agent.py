"""GLB validation and export management.

The validator checks the binary container and the structural parts of the glTF
JSON that are cheap and meaningful to verify (meshes, accessors, buffers). It
cannot prove visual correctness; Agent 2 is responsible for reconstruction
quality.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.config import Settings
from core.errors import InvalidInputError

logger = logging.getLogger(__name__)

_GLB_MAGIC = b"glTF"
_JSON_CHUNK = 0x4E4F534A
_BIN_CHUNK = 0x004E4942
_COMPONENT_TYPES = {5120, 5121, 5122, 5123, 5125, 5126}
_ACCESSOR_TYPES = {"SCALAR", "VEC2", "VEC3", "VEC4", "MAT2", "MAT3", "MAT4"}
_MAX_JSON_BYTES = 32 * 1024 * 1024


@dataclass
class GlbValidation:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": self.errors,
            "warnings": self.warnings,
            "metadata": self.metadata,
        }


@dataclass
class ExportedModel:
    path: str
    url: str
    size_bytes: int
    sha256: str
    validation: GlbValidation


class ExportAgent:
    name = "export"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def validate_file(self, path: Path) -> GlbValidation:
        data = await asyncio.to_thread(path.read_bytes)
        return self.validate_bytes(data)

    def validate_bytes(self, data: bytes) -> GlbValidation:
        validation = GlbValidation(valid=False)
        if len(data) < 20:
            validation.errors.append("File is too small to be a valid GLB.")
            return validation
        try:
            magic, version, declared_length = struct.unpack_from("<4sII", data, 0)
        except struct.error:
            validation.errors.append("GLB header is truncated.")
            return validation
        if magic != _GLB_MAGIC:
            validation.errors.append("Invalid GLB magic; expected 'glTF'.")
            return validation
        if version != 2:
            validation.errors.append(f"Unsupported glTF container version {version}; expected 2.")
            return validation
        if declared_length != len(data):
            validation.errors.append(
                f"Declared GLB length ({declared_length}) does not match file size ({len(data)})."
            )
            return validation
        offset = 12
        json_payload: bytes | None = None
        bin_length = 0
        chunk_count = 0
        while offset < len(data):
            if offset + 8 > len(data):
                validation.errors.append("Truncated GLB chunk header.")
                return validation
            chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
            offset += 8
            if chunk_length > len(data) - offset:
                validation.errors.append("GLB chunk extends beyond the file.")
                return validation
            payload = data[offset : offset + chunk_length]
            offset += chunk_length
            chunk_count += 1
            if chunk_type == _JSON_CHUNK and json_payload is None:
                json_payload = payload
            elif chunk_type == _BIN_CHUNK and bin_length == 0:
                bin_length = chunk_length
        if json_payload is None:
            validation.errors.append("GLB has no JSON chunk.")
            return validation
        if len(json_payload) > _MAX_JSON_BYTES:
            validation.errors.append("GLB JSON chunk exceeds the safety limit.")
            return validation
        try:
            document = json.loads(json_payload.decode("utf-8").rstrip(" \t\r\n\x00"))
        except (UnicodeDecodeError, ValueError) as exc:
            validation.errors.append(f"GLB JSON chunk is invalid: {exc}")
            return validation
        if not isinstance(document, dict):
            validation.errors.append("GLB root JSON must be an object.")
            return validation

        asset = document.get("asset") or {}
        asset_version = str(asset.get("version") or "")
        if not asset_version.startswith("2."):
            validation.errors.append(f"glTF asset.version must be 2.x, got {asset_version!r}.")

        buffers = document.get("buffers") or []
        if not isinstance(buffers, list) or not buffers:
            validation.errors.append("glTF has no buffers.")
        else:
            for index, buffer in enumerate(buffers):
                if not isinstance(buffer, dict):
                    validation.errors.append(f"Buffer {index} is not an object.")
                    continue
                if buffer.get("uri"):
                    validation.errors.append(
                        f"Buffer {index} uses an external URI; a self-contained GLB is required."
                    )
                length = buffer.get("byteLength")
                if not isinstance(length, int) or length <= 0:
                    validation.errors.append(f"Buffer {index} has an invalid byteLength.")
                elif index == 0 and bin_length and length > bin_length:
                    validation.errors.append(
                        f"Buffer 0 byteLength ({length}) exceeds the embedded BIN chunk ({bin_length})."
                    )
        if (
            not bin_length
            and buffers
            and any(not buffer.get("uri") for buffer in buffers if isinstance(buffer, dict))
        ):
            validation.warnings.append("GLB declares an embedded buffer but has no BIN chunk.")

        buffer_views = document.get("bufferViews") or []
        for index, view in enumerate(buffer_views):
            if not isinstance(view, dict):
                validation.errors.append(f"bufferView {index} is not an object.")
                continue
            buffer_index = view.get("buffer")
            if not isinstance(buffer_index, int) or not (0 <= buffer_index < len(buffers)):
                validation.errors.append(f"bufferView {index} references an invalid buffer.")
            length = view.get("byteLength")
            if not isinstance(length, int) or length <= 0:
                validation.errors.append(f"bufferView {index} has an invalid byteLength.")
            byte_offset = view.get("byteOffset", 0)
            if not isinstance(byte_offset, int) or byte_offset < 0:
                validation.errors.append(f"bufferView {index} has an invalid byteOffset.")

        accessors = document.get("accessors") or []
        vertex_count = 0
        for index, accessor in enumerate(accessors):
            if not isinstance(accessor, dict):
                validation.errors.append(f"Accessor {index} is not an object.")
                continue
            if accessor.get("componentType") not in _COMPONENT_TYPES:
                validation.errors.append(f"Accessor {index} has an invalid componentType.")
            if accessor.get("type") not in _ACCESSOR_TYPES:
                validation.errors.append(f"Accessor {index} has an invalid type.")
            count = accessor.get("count")
            if not isinstance(count, int) or count <= 0:
                validation.errors.append(f"Accessor {index} has an invalid count.")
            buffer_view = accessor.get("bufferView")
            if buffer_view is not None and (
                not isinstance(buffer_view, int) or not (0 <= buffer_view < len(buffer_views))
            ):
                validation.errors.append(f"Accessor {index} references an invalid bufferView.")

        meshes = document.get("meshes") or []
        if not isinstance(meshes, list) or not meshes:
            validation.errors.append("glTF has no meshes.")
        else:
            for index, mesh in enumerate(meshes):
                primitives = mesh.get("primitives") if isinstance(mesh, dict) else None
                if not primitives:
                    validation.errors.append(f"Mesh {index} has no primitives.")
                    continue
                for primitive_index, primitive in enumerate(primitives):
                    if not isinstance(primitive, dict):
                        validation.errors.append(
                            f"Mesh {index} primitive {primitive_index} is invalid."
                        )
                        continue
                    attributes = primitive.get("attributes") or {}
                    if not attributes:
                        validation.errors.append(
                            f"Mesh {index} primitive {primitive_index} has no attributes."
                        )
                    position = attributes.get("POSITION")
                    if not isinstance(position, int) or not (0 <= position < len(accessors)):
                        validation.errors.append(
                            f"Mesh {index} primitive {primitive_index} has an invalid POSITION accessor."
                        )
                    else:
                        position_accessor = accessors[position]
                        if isinstance(position_accessor, dict):
                            vertex_count += int(position_accessor.get("count") or 0)

        nodes = document.get("nodes") or []
        scenes = document.get("scenes") or []
        if not nodes:
            validation.warnings.append("glTF has no nodes; the model may be empty.")
        if not scenes:
            validation.warnings.append("glTF has no scenes; some viewers may reject the model.")
        if not document.get("materials"):
            validation.warnings.append("glTF has no materials; the model will use default shading.")
        if chunk_count < 1:
            validation.errors.append("GLB has no chunks.")

        validation.metadata = {
            "format": "glb",
            "asset_version": asset_version,
            "generator": asset.get("generator"),
            "mesh_count": len(meshes) if isinstance(meshes, list) else 0,
            "node_count": len(nodes) if isinstance(nodes, list) else 0,
            "material_count": len(document.get("materials") or []),
            "scene_count": len(scenes) if isinstance(scenes, list) else 0,
            "vertex_count": vertex_count,
            "chunk_count": chunk_count,
            "embedded_bin_bytes": bin_length,
            "byte_size": len(data),
        }
        validation.valid = not validation.errors
        return validation

    async def ingest(
        self,
        *,
        project_id: str,
        model_id: str,
        data: bytes,
    ) -> ExportedModel:
        """Validate and store a GLB. Invalid files are never published."""
        validation = self.validate_bytes(data)
        if not validation.valid:
            raise InvalidInputError(
                "The uploaded GLB failed validation.",
                details={"errors": validation.errors[:20]},
            )
        sha256 = hashlib.sha256(data).hexdigest()
        directory = self.settings.models_dir / project_id / model_id
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "model.glb"
        temporary = directory / "model.glb.part"

        def _write() -> None:
            temporary.write_bytes(data)
            temporary.replace(path)

        await asyncio.to_thread(_write)
        url = f"{self.settings.public_base_url.rstrip('/')}/files/models/{project_id}/{model_id}/model.glb"
        return ExportedModel(
            path=str(path),
            url=url,
            size_bytes=len(data),
            sha256=sha256,
            validation=validation,
        )

    def validate_stored(self, project_id: str, model_id: str) -> tuple[Path, GlbValidation]:
        path = self.settings.models_dir / project_id / model_id / "model.glb"
        if not path.exists():
            raise InvalidInputError("Expected model.glb was not produced by the worker.")
        return path, self.validate_bytes(path.read_bytes())
