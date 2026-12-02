"""Authorized document upload, processing and protected download."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from fastapi.responses import FileResponse

from backend.deps import AppSettings, DatabaseSession, require_api_key, require_write_access
from backend.services import document_service
from backend.services.storage import resolve_document_path

router = APIRouter(prefix="/projects/{project_id}/documents", tags=["documents"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload_document(
    project_id: str,
    session: DatabaseSession,
    settings: AppSettings,
    file: UploadFile = File(..., description="Authorized architectural PDF"),
    building_id: str | None = Form(default=None),
    _: None = Depends(require_write_access),
) -> dict:
    document = await document_service.upload_document(
        session,
        settings,
        project_id=project_id,
        upload=file,
        building_id=building_id,
    )
    return document_service.document_payload(document)


@router.get("")
def list_documents(project_id: str, session: DatabaseSession) -> dict:
    documents = document_service.list_documents(session, project_id)
    return {"project_id": project_id, "documents": documents, "count": len(documents)}


@router.post("/{document_id}/process")
async def process_document(
    project_id: str,
    document_id: str,
    settings: AppSettings,
    _: None = Depends(require_write_access),
) -> dict:
    return await document_service.process_document(
        settings, project_id=project_id, document_id=document_id
    )


@router.get("/{document_id}/download")
def download_document(
    project_id: str,
    document_id: str,
    session: DatabaseSession,
    settings: AppSettings,
    _: None = Depends(require_api_key),
) -> FileResponse:
    document = document_service.get_document(session, project_id, document_id)
    path = resolve_document_path(settings, document.storage_path)
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=document.filename,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
