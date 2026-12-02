"""Geometry preparation preserves provenance and never fabricates heights."""

from __future__ import annotations

import json

import pytest

from agents.geometry_agent import FLOOR_HEIGHT_ESTIMATE_M, GeometryAgent
from core.domain import ResolvedLocation
from tests.helpers import FOOTPRINT


def _location() -> ResolvedLocation:
    return ResolvedLocation(
        name="Test University",
        display_name="Test University, London",
        latitude=51.5,
        longitude=-0.12,
        confidence=0.8,
        roads=[
            {
                "osm_id": 5,
                "name": "College Road",
                "highway": "primary",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[-0.1201, 51.5], [-0.1199, 51.5]],
                },
            }
        ],
    )


def _building(**overrides):
    payload = {
        "building_id": "building-1",
        "name": "Main Hall",
        "building_type": "university",
        "footprint": FOOTPRINT,
        "floors": 4,
        "height_meters": None,
        "floor_information": {
            "verified": False,
            "status": "estimated",
            "source": "https://www.openstreetmap.org/way/1",
            "sources": ["https://www.openstreetmap.org/way/1"],
            "notes": None,
        },
        "height_information": {
            "verified": False,
            "status": "unknown",
            "source": None,
            "sources": [],
            "notes": None,
        },
        "confidence": 0.7,
        "attributes": {},
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_floor_derived_height_is_labelled_as_an_estimate(settings):
    preparation = await GeometryAgent(settings).prepare(
        project_id="project-1",
        location=_location(),
        buildings=[_building()],
        model_id="model-1",
    )
    spec = preparation.spec
    assert spec["units"] == "meters"
    assert spec["crs"]["source"] == "EPSG:4326"
    assert spec["crs"]["model"] == "local-ENU"
    assert spec["crs"]["origin"]["latitude"] == 51.5

    building = spec["buildings"][0]
    assert building["height_meters"] is None
    assert building["height_status"] == "unknown"
    assert building["floor_status"] == "estimated"
    assert building["estimated_height_meters"] == pytest.approx(4 * FLOOR_HEIGHT_ESTIMATE_M)
    assert "ESTIMATE ONLY" in building["height_estimation_basis"]
    assert preparation.estimated_height_count == 1
    assert preparation.building_count == 1


@pytest.mark.asyncio
async def test_documented_height_is_not_replaced_by_an_estimate(settings):
    preparation = await GeometryAgent(settings).prepare(
        project_id="project-1",
        location=_location(),
        buildings=[
            _building(
                height_meters=15.5,
                height_information={
                    "verified": True,
                    "status": "verified",
                    "source": "https://example.test/document",
                    "sources": ["https://example.test/document"],
                    "notes": "Authorized drawing",
                },
            )
        ],
        model_id="model-1",
    )
    building = preparation.spec["buildings"][0]
    assert building["height_meters"] == 15.5
    assert building["height_status"] == "verified"
    assert building["estimated_height_meters"] is None
    assert preparation.estimated_height_count == 0


@pytest.mark.asyncio
async def test_unknown_height_stays_unknown(settings):
    preparation = await GeometryAgent(settings).prepare(
        project_id="project-1",
        location=_location(),
        buildings=[
            _building(
                floors=None,
                floor_information={
                    "verified": False,
                    "status": "unknown",
                    "source": None,
                    "sources": [],
                    "notes": None,
                },
            )
        ],
        model_id="model-1",
    )
    building = preparation.spec["buildings"][0]
    assert building["height_meters"] is None
    assert building["estimated_height_meters"] is None
    assert building["floor_status"] == "unknown"
    assert any("no height was fabricated" in warning for warning in preparation.warnings)


@pytest.mark.asyncio
async def test_geojson_and_spec_files_are_written(settings):
    preparation = await GeometryAgent(settings).prepare(
        project_id="project-1",
        location=_location(),
        buildings=[_building()],
        model_id="model-1",
    )
    with open(preparation.geojson_path, encoding="utf-8") as handle:
        geojson = json.load(handle)
    assert geojson["type"] == "FeatureCollection"
    kinds = [feature["properties"]["kind"] for feature in geojson["features"]]
    assert kinds == ["location", "building", "road"]
    assert geojson["features"][1]["geometry"]["type"] == "Polygon"

    with open(preparation.spec_path, encoding="utf-8") as handle:
        spec = json.load(handle)
    assert spec["model_id"] == "model-1"
    assert preparation.spec_url.endswith("/files/model_jobs/model-1/geometry.json")
    assert preparation.geojson_url.endswith("/geojson/location.geojson")
