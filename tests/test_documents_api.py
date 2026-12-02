"""Authorized document upload, listing and protected download."""

from __future__ import annotations

from tests.conftest import API_KEY
from tests.helpers import make_pdf, seed_location_and_building


def _create_project(client, headers, name="Document Project"):
    response = client.post(
        "/api/v1/projects",
        json={"name": name, "query": name},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["project_id"]


def test_write_authentication_is_enforced(auth_client, auth_headers):
    missing = auth_client.post("/api/v1/projects", json={"name": "No key", "query": "No key"})
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "unauthorized"

    wrong = auth_client.post(
        "/api/v1/projects",
        json={"name": "Wrong key", "query": "Wrong key"},
        headers={"X-API-Key": "wrong"},
    )
    assert wrong.status_code == 401

    accepted = auth_client.post(
        "/api/v1/projects",
        json={"name": "Good key", "query": "Good key"},
        headers=auth_headers,
    )
    assert accepted.status_code == 201


def test_pdf_upload_list_and_duplicate_detection(auth_client, auth_headers):
    project_id = _create_project(auth_client, auth_headers)
    pdf = make_pdf()

    uploaded = auth_client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("../../Authorized Plan.pdf", pdf, "application/pdf")},
        headers=auth_headers,
    )
    assert uploaded.status_code == 201, uploaded.text
    payload = uploaded.json()
    assert payload["filename"] == "Authorized Plan.pdf"
    assert payload["content_type"] == "application/pdf"
    assert payload["status"] == "uploaded"
    assert payload["size_bytes"] == len(pdf)
    assert len(payload["sha256"]) == 64

    listing = auth_client.get(f"/api/v1/projects/{project_id}/documents")
    assert listing.status_code == 200
    assert listing.json()["count"] == 1

    duplicate = auth_client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("Authorized Plan.pdf", pdf, "application/pdf")},
        headers=auth_headers,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "state_conflict"


def test_non_pdf_upload_is_rejected(auth_client, auth_headers):
    project_id = _create_project(auth_client, auth_headers)
    response = auth_client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("notes.pdf", b"just text", "application/pdf")},
        headers=auth_headers,
    )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_media_type"


def test_download_requires_api_key(auth_client, auth_headers):
    project_id = _create_project(auth_client, auth_headers)
    pdf = make_pdf()
    uploaded = auth_client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("plan.pdf", pdf, "application/pdf")},
        headers=auth_headers,
    )
    document_id = uploaded.json()["document_id"]

    denied = auth_client.get(f"/api/v1/projects/{project_id}/documents/{document_id}/download")
    assert denied.status_code == 401

    allowed = auth_client.get(
        f"/api/v1/projects/{project_id}/documents/{document_id}/download",
        headers=auth_headers,
    )
    assert allowed.status_code == 200
    assert allowed.headers["content-type"].startswith("application/pdf")
    assert allowed.content == pdf
    assert allowed.headers["cache-control"] == "private, no-store"


def test_upload_to_missing_project_is_404(auth_client, auth_headers):
    response = auth_client.post(
        "/api/v1/projects/00000000-0000-0000-0000-000000000000/documents",
        files={"file": ("plan.pdf", make_pdf(), "application/pdf")},
        headers=auth_headers,
    )
    assert response.status_code == 404


def test_building_must_belong_to_the_project(auth_client, auth_headers):
    first = _create_project(auth_client, auth_headers, name="First")
    second = _create_project(auth_client, auth_headers, name="Second")
    _, building_id = seed_location_and_building(first)

    response = auth_client.post(
        f"/api/v1/projects/{second}/documents",
        files={"file": ("plan.pdf", make_pdf(), "application/pdf")},
        data={"building_id": building_id},
        headers=auth_headers,
    )
    assert response.status_code == 404


def test_bearer_authorization_is_accepted(auth_client):
    response = auth_client.post(
        "/api/v1/projects",
        json={"name": "Bearer", "query": "Bearer"},
        headers={"Authorization": f"Bearer {API_KEY}"},
    )
    assert response.status_code == 201
