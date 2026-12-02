"""Project, research, building and GeoJSON endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, status

from backend.api.schemas import ProjectCreate, ResearchStartResponse
from backend.deps import (
    AppSettings,
    DatabaseSession,
    require_write_access,
)
from backend.services import project_service, research_service
from core.errors import NotFoundError

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    request: Request,
    session: DatabaseSession,
    _: None = Depends(require_write_access),
) -> dict:
    project = project_service.create_project(
        session,
        name=payload.name,
        query=payload.query or payload.name,
        description=payload.description,
        latitude=payload.latitude,
        longitude=payload.longitude,
    )
    return project_service.project_detail(session, project.id)


@router.get("")
def list_projects(
    session: DatabaseSession,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status_filter: str | None = Query(default=None, alias="status"),
) -> dict:
    return project_service.list_projects(session, limit=limit, offset=offset, status=status_filter)


@router.get("/{project_id}")
def get_project(project_id: str, session: DatabaseSession) -> dict:
    return project_service.project_detail(session, project_id)


@router.post(
    "/{project_id}/research",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ResearchStartResponse,
)
async def start_research(
    project_id: str,
    request: Request,
    settings: AppSettings,
    _: None = Depends(require_write_access),
) -> ResearchStartResponse:
    research_service.start_research(
        settings,
        broadcast=request.app.state.ws_manager.broadcast,
        registry=request.app.state.tasks,
        project_id=project_id,
    )
    return ResearchStartResponse(
        project_id=project_id,
        status="researching",
        research_url=f"/api/v1/projects/{project_id}/research",
        status_url=f"/api/v1/projects/{project_id}/research/status",
        websocket_url=f"/ws/projects/{project_id}",
    )


@router.get("/{project_id}/research")
def get_research_report(project_id: str) -> dict:
    report = research_service.research_report(project_id)
    if report is None:
        raise NotFoundError("No research report exists yet for this project. Start research first.")
    return report


@router.get("/{project_id}/research/status")
def get_research_status(project_id: str) -> dict:
    return research_service.research_status(project_id)


@router.get("/{project_id}/buildings")
def list_buildings(
    project_id: str,
    session: DatabaseSession,
    format: Literal["json", "geojson"] = Query(default="json"),
) -> dict:
    if format == "geojson":
        return project_service.buildings_geojson(session, project_id)
    detail = project_service.project_detail(session, project_id)
    return {
        "project_id": project_id,
        "buildings": detail["buildings"],
        "count": len(detail["buildings"]),
        "attribution": detail.get("attribution", ["© OpenStreetMap contributors"]),
    }


@router.get("/{project_id}/geojson")
def get_project_geojson(project_id: str, session: DatabaseSession) -> dict:
    return project_service.buildings_geojson(session, project_id)


@router.get("/{project_id}/location")
def get_location(project_id: str, session: DatabaseSession) -> dict:
    return project_service.location_payload(session, project_id)
