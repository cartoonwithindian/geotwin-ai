"""Project, research, building and GeoJSON HTTP endpoints."""

from __future__ import annotations

import time

from core.contracts import validate_contract
from tests.helpers import create_project_record, seed_location_and_building


def _create_project(client, **overrides):
    payload = {"name": "Test University", "query": "Test University"}
    payload.update(overrides)
    response = client.post("/api/v1/projects", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _wait_for_status(client, project_id: str, statuses: set[str], timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = client.get(f"/api/v1/projects/{project_id}/research/status").json()
        if payload["status"] in statuses:
            return payload
        time.sleep(0.02)
    return client.get(f"/api/v1/projects/{project_id}/research/status").json()


def test_health_reports_capabilities_without_secrets(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"]["connected"] is True
    assert payload["environment"] == "test"
    assert payload["auth"] == {
        "configured": False,
        "insecure_dev_allowed": True,
    }
    assert "google_places" in payload["providers"]
    assert set(payload["providers"]) == {
        "nominatim",
        "overpass",
        "wikipedia",
        "wikidata",
        "wikimedia_commons",
        "youtube",
        "google_places",
        "google_maps",
        "blender_worker",
        "offline_mode",
    }


def test_create_get_list_and_delete_absent_project(client):
    created = _create_project(client)
    project_id = created["project_id"]
    assert created["status"] == "created"
    assert created["progress"] == 0
    assert created["has_report"] is False
    assert created["building_count"] == 0

    fetched = client.get(f"/api/v1/projects/{project_id}")
    assert fetched.status_code == 200
    assert fetched.json()["project_id"] == project_id

    listing = client.get("/api/v1/projects?limit=10")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    missing = client.get("/api/v1/projects/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_project_requires_coordinates_together(client):
    response = client.post(
        "/api/v1/projects",
        json={"name": "Half located", "query": "Somewhere", "latitude": 51.5},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_research_start_is_accepted_and_duplicate_run_conflicts(client, monkeypatch):
    class FakeOrchestrator:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def run(self, project_id: str) -> None:
            return None

    monkeypatch.setattr("backend.services.research_service.ResearchOrchestrator", FakeOrchestrator)
    project = _create_project(client)
    project_id = project["project_id"]

    response = client.post(f"/api/v1/projects/{project_id}/research")
    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == "researching"
    assert payload["websocket_url"] == f"/ws/projects/{project_id}"

    status = _wait_for_status(client, project_id, {"researching"})
    assert status["status"] == "researching"

    duplicate = client.post(f"/api/v1/projects/{project_id}/research")
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "state_conflict"


def test_research_report_is_404_before_completion(client):
    project = _create_project(client)
    response = client.get(f"/api/v1/projects/{project['project_id']}/research")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_buildings_and_geojson_come_from_stored_data(client):
    project = _create_project(client)
    project_id = project["project_id"]
    _, building_id = seed_location_and_building(project_id)

    buildings = client.get(f"/api/v1/projects/{project_id}/buildings")
    assert buildings.status_code == 200
    assert buildings.json()["count"] == 1
    assert buildings.json()["buildings"][0]["building_id"] == building_id

    geojson = client.get(f"/api/v1/projects/{project_id}/geojson")
    assert geojson.status_code == 200
    payload = geojson.json()
    assert payload["type"] == "FeatureCollection"
    kinds = [feature["properties"]["kind"] for feature in payload["features"]]
    assert kinds == ["location", "building"]
    assert payload["features"][1]["properties"]["building_id"] == building_id

    location = client.get(f"/api/v1/projects/{project_id}/location")
    assert location.status_code == 200
    validate_contract("location", location.json())

    single = client.get(f"/api/v1/buildings/{building_id}")
    assert single.status_code == 200
    assert single.json()["building"]["building_id"] == building_id


def test_geojson_without_location_is_an_explicit_error(client):
    project = _create_project(client)
    response = client.get(f"/api/v1/projects/{project['project_id']}/geojson")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_recovery_marks_interrupted_research_failed():
    from backend.services.research_service import recover_stale_runs

    project_id = create_project_record(status="researching")
    assert recover_stale_runs() >= 1
    from database.models import Project
    from database.session import session_scope

    with session_scope() as session:
        project = session.get(Project, project_id)
        assert project is not None
        assert project.status == "failed"
        assert project.stage == "failed"
        assert "restart" in (project.error or "")
