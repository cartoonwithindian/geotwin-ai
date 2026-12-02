"""Authorized document upload, extraction and download metadata."""

from __future__ import annotations

import asyncio
import logging
import shutil
from typing import Any

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.architecture_agent import ArchitectureAgent
from agents.interior_agent import InteriorAgent
from agents.orchestrator import _persist_document_updates
from backend.services.storage import store_document
from core.config import Settings
from core.domain import BuildingRef
from core.errors import NotFoundError, StateConflictError
from core.time import isoformat_utc
from database.models import ArchitecturalDocument, Building
from database.repository import get_project_or_404
from database.session import session_scope

logger = logging.getLogger(__name__)


def document_payload(document: ArchitecturalDocument) -> dict[str, Any]:
    facts = document.extracted_json or {}
    return {
        "document_id": document.id,
        "project_id": document.project_id,
        "building_id": document.building_id,
        "filename": document.filename,
        "content_type": document.content_type,
        "size_bytes": document.size_bytes,
        "sha256": document.sha256,
        "status": document.status,
        "page_count": document.page_count,
        "uploaded_at": isoformat_utc(document.uploaded_at),
        "processed_at": (isoformat_utc(document.processed_at) if document.processed_at else None),
        "error": document.error,
        "extracted": {
            "building_name": facts.get("building_name"),
            "floors": facts.get("floors"),
            "height_meters": facts.get("height_meters"),
            "room_count": facts.get("room_count"),
            "floor_labels": facts.get("floor_labels") or [],
            "text_extracted": facts.get("text_extracted", False),
            "has_interior_spec": bool(facts.get("interior_spec")),
            "warnings": facts.get("warnings") or [],
        },
    }


async def upload_document(
    session: Session,
    settings: Settings,
    *,
    project_id: str,
    upload: UploadFile,
    building_id: str | None = None,
) -> ArchitecturalDocument:
    project = get_project_or_404(session, project_id)
    if building_id:
        building = session.get(Building, building_id)
        if building is None or building.project_id != project.id:
            raise NotFoundError("The specified building does not belong to this project.")
    stored = await store_document(settings, project_id, upload)
    duplicate = session.scalar(
        select(ArchitecturalDocument).where(
            ArchitecturalDocument.project_id == project_id,
            ArchitecturalDocument.sha256 == stored.sha256,
        )
    )
    if duplicate is not None:
        shutil.rmtree(settings.uploads_dir / project_id / stored.document_id, ignore_errors=True)
        raise StateConflictError("The same document has already been uploaded to this project.")
    document = ArchitecturalDocument(
        id=stored.document_id,
        project_id=project_id,
        building_id=building_id,
        filename=stored.filename,
        stored_filename=stored.stored_filename,
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        storage_path=stored.storage_path,
        status="uploaded",
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


def list_documents(session: Session, project_id: str) -> list[dict[str, Any]]:
    project = get_project_or_404(session, project_id)
    rows = session.scalars(
        select(ArchitecturalDocument)
        .where(ArchitecturalDocument.project_id == project.id)
        .order_by(ArchitecturalDocument.uploaded_at.desc())
    )
    return [document_payload(row) for row in rows]


def get_document(session: Session, project_id: str, document_id: str) -> ArchitecturalDocument:
    document = session.get(ArchitecturalDocument, document_id)
    if document is None or document.project_id != project_id:
        raise NotFoundError(f"Document {document_id!r} was not found for this project.")
    return document


async def process_document(
    settings: Settings, *, project_id: str, document_id: str
) -> dict[str, Any]:
    """Extract explicitly stated facts from one authorized PDF.

    The verification status for building values is decided by the validation
    stage when research is (re)run; this endpoint only extracts and stores
    documented facts plus the interior specification.
    """
    with session_scope() as session:
        project = get_project_or_404(session, project_id)
        document = get_document(session, project_id, document_id)
        building_rows = list(
            session.scalars(select(Building).where(Building.project_id == project.id))
        )
        refs = [
            BuildingRef(
                building_id=row.id,
                osm_ref=row.osm_ref,
                name=row.name,
                floors=row.floors,
                height_meters=row.height_meters,
                latitude=row.latitude,
                longitude=row.longitude,
                has_footprint=row.footprint is not None,
                tags=(row.attributes or {}).get("osm_tags", {}),
            )
            for row in building_rows
        ]
        _ = (
            document.id,
            document.filename,
            document.content_type,
            document.size_bytes,
            document.sha256,
            document.storage_path,
            document.page_count,
            document.building_id,
        )

    architecture = ArchitectureAgent(settings)
    interior = InteriorAgent()
    result = await architecture.process_documents(project_id, [document], refs)
    if result.updates:
        await asyncio.to_thread(
            _persist_document_updates, result.updates, result.building_documents, interior
        )
    with session_scope() as session:
        row = get_document(session, project_id, document_id)
        return document_payload(row)


def public_document_summary(document: ArchitecturalDocument) -> dict[str, Any]:
    return {
        "document_id": document.id,
        "filename": document.filename,
        "status": document.status,
        "page_count": document.page_count,
        "uploaded_at": isoformat_utc(document.uploaded_at),
    }
