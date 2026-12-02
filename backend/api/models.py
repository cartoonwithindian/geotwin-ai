"""Model jobs, Agent 2 artifact upload and building lookup."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status

from backend.api.schemas import ModelGenerateRequest
from backend.deps import AppSettings, DatabaseSession, require_write_access
from backend.services import model_service, project_service
from backend.services.storage import store_model_artifact

router = APIRouter(tags=["models"])


@router.post("/models/generate", status_code=status.HTTP_201_CREATED)
async def generate_model(
    payload: ModelGenerateRequest,
    request: Request,
    settings: AppSettings,
    _: None = Depends(require_write_access),
) -> dict:
    return await model_service.create_model_job(
        settings,
        broadcast=request.app.state.ws_manager.broadcast,
        registry=request.app.state.tasks,
        project_id=payload.project_id,
        options=payload.options,
    )


@router.get("/models/{model_id}")
def get_model(model_id: str, settings: AppSettings) -> dict:
    return model_service.get_model_job(settings, model_id)


@router.get("/projects/{project_id}/models")
def list_models(
    project_id: str,
    settings: AppSettings,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return model_service.list_model_jobs(settings, project_id, limit=limit, offset=offset)


@router.post("/models/{model_id}/artifacts", status_code=status.HTTP_201_CREATED)
async def upload_model(
    model_id: str,
    request: Request,
    settings: AppSettings,
    file: UploadFile = File(..., description="Validated glTF 2.0 binary (model.glb)"),
    _: None = Depends(require_write_access),
) -> dict:
    data = await store_model_artifact(settings, file)
    return await model_service.upload_model_artifact(
        settings,
        broadcast=request.app.state.ws_manager.broadcast,
        job_id=model_id,
        data=data,
    )


@router.get("/buildings/{building_id}")
def get_building(building_id: str, session: DatabaseSession) -> dict:
    return project_service.building_response(session, building_id)
