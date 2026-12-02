"""Shared JSON contracts must reject fabricated or malformed facts."""

from __future__ import annotations

from uuid import uuid4

import pytest

from core.contracts import SCHEMA_FILES, contract_errors, schema, validate_contract
from core.errors import InvalidInputError
from tests.helpers import FOOTPRINT


def _building(**overrides):
    payload = {
        "building_id": str(uuid4()),
        "name": None,
        "building_type": "university",
        "footprint": FOOTPRINT,
        "floors": None,
        "height_meters": None,
        "floor_information": {
            "verified": False,
            "status": "unknown",
            "source": None,
            "sources": [],
            "notes": None,
        },
        "height_information": {
            "verified": False,
            "status": "unknown",
            "source": None,
            "sources": [],
            "notes": None,
        },
        "architectural_documents": [],
        "confidence": 0.5,
    }
    payload.update(overrides)
    return payload


def _location(building=None):
    return {
        "location_id": str(uuid4()),
        "name": "Test University",
        "coordinates": {
            "latitude": 51.5,
            "longitude": -0.12,
            "crs": "EPSG:4326",
        },
        "buildings": [building or _building()],
        "sources": [],
        "confidence": 0.5,
    }


def _model_job(**overrides):
    payload = {
        "model_id": str(uuid4()),
        "project_id": str(uuid4()),
        "status": "queued",
        "progress": 0,
        "stage": "queued",
        "units": "meters",
        "crs": {
            "source": "EPSG:4326",
            "model": "local-ENU",
            "origin": None,
        },
        "created_at": "2026-01-01T00:00:00Z",
    }
    payload.update(overrides)
    return payload


def _progress(**overrides):
    payload = {
        "seq": 1,
        "project_id": str(uuid4()),
        "type": "research_started",
        "progress": 0,
        "stage": "queued",
        "message": "Research queued.",
        "timestamp": "2026-01-01T00:00:00Z",
        "data": {},
    }
    payload.update(overrides)
    return payload


def test_every_contract_declares_a_stable_id():
    assert set(SCHEMA_FILES) == {"location", "building", "research", "model_job", "progress"}
    for name in SCHEMA_FILES:
        document = schema(name)
        assert document["$schema"].endswith("2020-12/schema")
        assert document["$id"].startswith("https://geotwin.ai/schemas/")


def test_valid_unknown_building_keeps_null_height():
    validate_contract("building", _building())
    assert contract_errors("building", _building()) == []


def test_location_contract_accepts_resolved_location():
    validate_contract("location", _location())


@pytest.mark.parametrize(
    "building",
    [
        _building(height_meters=0),
        _building(floors=301),
        _building(height_meters="twenty"),
        _building(
            height_information={
                "verified": False,
                "status": "assumed",
                "source": None,
                "sources": [],
                "notes": None,
            }
        ),
    ],
)
def test_building_contract_rejects_invalid_values(building):
    with pytest.raises(InvalidInputError):
        validate_contract("building", building)


def test_location_contract_requires_confidence():
    payload = _location()
    del payload["confidence"]
    with pytest.raises(InvalidInputError):
        validate_contract("location", payload)


def test_model_job_status_enum_is_enforced():
    validate_contract("model_job", _model_job(status="awaiting_worker"))
    with pytest.raises(InvalidInputError):
        validate_contract("model_job", _model_job(status="finished"))


def test_progress_stage_enum_is_enforced():
    validate_contract("progress", _progress(stage="validation"))
    with pytest.raises(InvalidInputError):
        validate_contract("progress", _progress(stage="unknown_stage"))
