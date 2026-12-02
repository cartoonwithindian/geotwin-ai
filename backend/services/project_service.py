"""Project creation, summaries and GeoJSON assembly."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.domain import new_id
from core.errors import InvalidInputError
from core.time import isoformat_utc
from database.models import (
    ArchitecturalDocument,
    Building,
    GeneratedModel,
    Location,
    ModelJob,
    Project,
    ResearchReport,
    ResearchSource,
)
from database.repository import (
    building_contract,
    get_project_or_404,
    location_contract,
)


def create_project(
    session: Session,
    *,
    name: str,
    query: str,
    description: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> Project:
    name = name.strip()
    query = (query or name).strip()
    if not name:
        raise InvalidInputError("Project name must not be empty.")
    if not query:
        raise InvalidInputError("A location query is required.")
    if (latitude is None) != (longitude is None):
        raise InvalidInputError("latitude and longitude must be supplied together.")
    if latitude is not None and not (-90 <= latitude <= 90):
        raise InvalidInputError("latitude is out of range.")
    if longitude is not None and not (-180 <= longitude <= 180):
        raise InvalidInputError("longitude is out of range.")
    project = Project(
        id=new_id(),
        name=name[:200],
        query=query[:300],
        description=description[:4000] if description else None,
        seed_latitude=latitude,
        seed_longitude=longitude,
        status="created",
        stage="queued",
        research_progress=0,
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


def project_summary(session: Session, project: Project) -> dict[str, Any]:
    location = session.scalar(select(Location).where(Location.project_id == project.id))
    building_count = int(
        session.scalar(select(func.count(Building.id)).where(Building.project_id == project.id))
        or 0
    )
    document_count = int(
        session.scalar(
            select(func.count(ArchitecturalDocument.id)).where(
                ArchitecturalDocument.project_id == project.id
            )
        )
        or 0
    )
    source_count = int(
        session.scalar(
            select(func.count(ResearchSource.id)).where(ResearchSource.project_id == project.id)
        )
        or 0
    )
    report = session.scalar(select(ResearchReport).where(ResearchReport.project_id == project.id))
    latest_job = session.scalar(
        select(ModelJob)
        .where(ModelJob.project_id == project.id)
        .order_by(ModelJob.created_at.desc())
        .limit(1)
    )
    return {
        "project_id": project.id,
        "name": project.name,
        "query": project.query,
        "description": project.description,
        "status": project.status,
        "stage": project.stage,
        "progress": project.research_progress,
        "location_name": project.location_name,
        "latitude": location.latitude if location else project.seed_latitude,
        "longitude": location.longitude if location else project.seed_longitude,
        "building_count": building_count,
        "document_count": document_count,
        "source_count": source_count,
        "confidence": round(float(report.confidence), 4) if report else 0.0,
        "has_report": report is not None,
        "latest_model_job": _job_brief(latest_job),
        "error": project.error,
        "created_at": isoformat_utc(project.created_at),
        "updated_at": isoformat_utc(project.updated_at),
    }


def project_detail(session: Session, project_id: str) -> dict[str, Any]:
    project = get_project_or_404(session, project_id)
    summary = project_summary(session, project)
    summary["buildings"] = [
        building_contract(row)
        for row in session.scalars(
            select(Building).where(Building.project_id == project.id).order_by(Building.osm_ref)
        )
    ]
    return summary


def list_projects(
    session: Session,
    *,
    limit: int = 20,
    offset: int = 0,
    status: str | None = None,
) -> dict[str, Any]:
    query = select(Project).order_by(Project.created_at.desc())
    if status:
        query = query.where(Project.status == status)
    total = int(session.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = list(session.scalars(query.offset(offset).limit(limit)))
    return {
        "items": [project_summary(session, project) for project in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def building_response(session: Session, building_id: str) -> dict[str, Any]:
    from database.repository import get_building_or_404

    row = get_building_or_404(session, building_id)
    payload = building_contract(row)
    project = session.get(Project, row.project_id)
    return {
        "building": payload,
        "project_id": row.project_id,
        "project_name": project.name if project else None,
    }


def buildings_geojson(session: Session, project_id: str) -> dict[str, Any]:
    """Return a stored-data FeatureCollection, not a random sample."""
    project = get_project_or_404(session, project_id)
    location = session.scalar(select(Location).where(Location.project_id == project.id))
    if location is None:
        raise InvalidInputError("This project has no resolved location yet.")
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "id": "location",
            "geometry": {
                "type": "Point",
                "coordinates": [location.longitude, location.latitude],
            },
            "properties": {
                "kind": "location",
                "name": location.name,
                "display_name": location.display_name,
                "confidence": location.confidence,
            },
        }
    ]
    if location.boundary:
        features.append(
            {
                "type": "Feature",
                "id": "boundary",
                "geometry": location.boundary,
                "properties": {"kind": "boundary", "name": location.name},
            }
        )
    for row in session.scalars(
        select(Building).where(Building.project_id == project.id).order_by(Building.osm_ref)
    ):
        if not row.footprint:
            continue
        centroid = (
            {"latitude": row.latitude, "longitude": row.longitude}
            if row.latitude is not None and row.longitude is not None
            else None
        )
        features.append(
            {
                "type": "Feature",
                "id": row.id,
                "geometry": row.footprint,
                "properties": {
                    "kind": "building",
                    "building_id": row.id,
                    "osm_ref": row.osm_ref,
                    "name": row.name,
                    "floors": row.floors,
                    "height_meters": row.height_meters,
                    "confidence": round(float(row.confidence or 0.0), 4),
                    "centroid": centroid,
                },
            }
        )
    for road in location.roads or []:
        if road.get("geometry"):
            features.append(
                {
                    "type": "Feature",
                    "id": f"road/{road.get('osm_id')}",
                    "geometry": road["geometry"],
                    "properties": {
                        "kind": "road",
                        "name": road.get("name"),
                        "highway": road.get("highway"),
                    },
                }
            )
    result = {
        "type": "FeatureCollection",
        "name": f"GeoTwin research export: {location.name}",
        "features": features,
        "attribution": ["© OpenStreetMap contributors"],
        "warnings": [],
        "crs_note": "GeoJSON coordinates are [longitude, latitude] in EPSG:4326.",
    }
    return result


def location_payload(session: Session, project_id: str) -> dict[str, Any]:
    project = get_project_or_404(session, project_id)
    return location_contract(session, project)


def _job_brief(job: ModelJob | None) -> dict[str, Any] | None:
    if job is None:
        return None
    return {
        "model_id": job.id,
        "status": job.status,
        "progress": job.progress,
        "stage": job.stage,
        "error": job.error,
    }


def latest_generated_model(session: Session, job_id: str) -> GeneratedModel | None:
    return session.scalar(
        select(GeneratedModel)
        .where(GeneratedModel.job_id == job_id)
        .order_by(GeneratedModel.created_at.desc())
        .limit(1)
    )


def project_report_status(project: Project) -> str:
    return {
        "created": "pending",
        "researching": "researching",
        "researched": "researched",
        "partial": "partial",
        "failed": "failed",
        "model_ready": "researched",
    }.get(project.status, "pending")


__all__ = [
    "buildings_geojson",
    "building_response",
    "create_project",
    "latest_generated_model",
    "list_projects",
    "location_payload",
    "project_detail",
    "project_report_status",
    "project_summary",
]
