"""GLB validation and artifact ingestion."""

from __future__ import annotations

from pathlib import Path

import pytest

from agents.export_agent import ExportAgent
from core.errors import InvalidInputError
from tests.helpers import make_glb


def test_minimal_valid_glb_passes(settings):
    validation = ExportAgent(settings).validate_bytes(make_glb())
    assert validation.valid is True
    assert validation.errors == []
    assert validation.metadata["format"] == "glb"
    assert validation.metadata["asset_version"] == "2.0"
    assert validation.metadata["mesh_count"] == 1
    assert validation.metadata["vertex_count"] == 3
    assert validation.metadata["embedded_bin_bytes"] > 0


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not-a-glb",
        make_glb()[:-4],
        b"GLTF" + make_glb()[4:],
    ],
)
def test_invalid_glb_is_rejected(settings, payload):
    validation = ExportAgent(settings).validate_bytes(payload)
    assert validation.valid is False
    assert validation.errors


def test_component_glb_asset_version_is_rejected(settings):
    validation = ExportAgent(settings).validate_bytes(make_glb(valid=False))
    assert validation.valid is False
    assert any("asset.version" in error for error in validation.errors)


@pytest.mark.asyncio
async def test_ingest_stores_valid_artifact(settings):
    agent = ExportAgent(settings)
    payload = make_glb()
    exported = await agent.ingest(project_id="project-1", model_id="model-1", data=payload)
    assert exported.validation.valid is True
    assert exported.size_bytes == len(payload)
    assert len(exported.sha256) == 64
    path = Path(exported.path)
    assert path.is_file()
    assert path.read_bytes() == payload
    assert exported.url.endswith("/files/models/project-1/model-1/model.glb")


@pytest.mark.asyncio
async def test_ingest_rejects_invalid_artifact_without_writing(settings):
    agent = ExportAgent(settings)
    with pytest.raises(InvalidInputError):
        await agent.ingest(project_id="project-1", model_id="model-1", data=b"nope")
    assert not (settings.models_dir / "project-1" / "model-1" / "model.glb").exists()
