"""Model job artifact upload and generated-model contract."""

from __future__ import annotations

from core.contracts import validate_contract
from tests.helpers import (
    create_project_record,
    make_glb,
    seed_location_and_building,
    seed_model_job,
)


def _job(project_id: str, **overrides):
    from database.models import ModelJob
    from database.session import session_scope

    job_id = seed_model_job(project_id, **overrides)
    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        assert job is not None
        return {
            "model_id": job.id,
            "project_id": job.project_id,
            "status": job.status,
        }


def test_upload_valid_glb_completes_job_and_contract(client):
    project_id = create_project_record(status="researched")
    seed_location_and_building(project_id)
    job = _job(project_id)
    payload = make_glb()

    response = client.post(
        f"/api/v1/models/{job['model_id']}/artifacts",
        files={"file": ("model.glb", payload, "model/gltf-binary")},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    validate_contract("model_job", body)
    assert body["status"] == "completed"
    assert body["progress"] == 100
    assert body["stage"] == "completed"
    assert body["model"]["format"] == "glb"
    assert body["model"]["validated"] is True
    assert body["model"]["size_bytes"] == len(payload)
    assert body["model"]["url"].endswith(f"/files/models/{project_id}/{job['model_id']}/model.glb")

    fetched = client.get(f"/api/v1/models/{job['model_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "completed"

    project = client.get(f"/api/v1/projects/{project_id}")
    assert project.json()["status"] == "model_ready"


def test_invalid_glb_is_rejected_and_job_stays_pending(client):
    project_id = create_project_record(status="researched")
    seed_location_and_building(project_id)
    job = _job(project_id)

    response = client.post(
        f"/api/v1/models/{job['model_id']}/artifacts",
        files={"file": ("model.glb", b"not really a glb", "model/gltf-binary")},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"

    status = client.get(f"/api/v1/models/{job['model_id']}")
    assert status.json()["status"] == "awaiting_worker"


def test_upload_is_blocked_while_already_rendering(client):
    project_id = create_project_record(status="researched")
    seed_location_and_building(project_id)
    job = _job(project_id, status="queued")

    response = client.post(
        f"/api/v1/models/{job['model_id']}/artifacts",
        files={"file": ("model.glb", make_glb(), "model/gltf-binary")},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "state_conflict"


def test_missing_model_job_is_404(client):
    response = client.get("/api/v1/models/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


def test_list_model_jobs_for_project(client):
    project_id = create_project_record(status="researched")
    seed_location_and_building(project_id)
    job = _job(project_id)

    listing = client.get(f"/api/v1/projects/{project_id}/models")
    assert listing.status_code == 200
    assert listing.json()["items"][0]["model_id"] == job["model_id"]
