"""3D model job lifecycle: geometry handoff, Blender worker and GLB ingest."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.export_agent import ExportAgent
from agents.geometry_agent import GeometryAgent
from agents.orchestrator import _load_geometry_inputs
from agents.reporter import ProgressReporter
from backend.services.tasks import TaskRegistry
from core.config import REPO_ROOT, Settings
from core.contracts import validate_contract
from core.domain import new_id
from core.errors import InvalidInputError, NotFoundError, StateConflictError
from core.time import isoformat_utc, utcnow
from database.models import GeneratedModel, Location, ModelJob, Project
from database.repository import get_project_or_404
from database.session import session_scope

logger = logging.getLogger(__name__)

_RESUMABLE = {"researched", "partial", "model_ready"}


def model_job_contract(session: Session, job: ModelJob, settings: Settings) -> dict[str, Any]:
    project = session.get(Project, job.project_id)
    location = session.scalar(select(Location).where(Location.project_id == job.project_id))
    generated = session.scalar(
        select(GeneratedModel)
        .where(GeneratedModel.job_id == job.id)
        .order_by(GeneratedModel.created_at.desc())
        .limit(1)
    )
    base = settings.public_base_url.rstrip("/")
    spec_url = None
    if job.geometry_spec_path and Path(job.geometry_spec_path).is_file():
        spec_url = f"{base}/files/model_jobs/{job.id}/geometry.json"
    payload = {
        "model_id": job.id,
        "project_id": job.project_id,
        "status": job.status,
        "progress": max(0, min(100, job.progress)),
        "stage": job.stage,
        "units": "meters",
        "crs": {
            "source": "EPSG:4326",
            "model": "local-ENU",
            "origin": (
                {
                    "latitude": location.latitude,
                    "longitude": location.longitude,
                    "altitude_meters": 0.0,
                }
                if location is not None
                else None
            ),
        },
        "geometry_spec_url": spec_url,
        "model": _generated_model_payload(generated),
        "options": job.options or {},
        "warnings": job.warnings or [],
        "error": job.error,
        "created_at": isoformat_utc(job.created_at),
        "updated_at": isoformat_utc(job.updated_at),
        "completed_at": isoformat_utc(job.completed_at) if job.completed_at else None,
    }
    _ = project
    validate_contract("model_job", payload)
    return payload


def _generated_model_payload(model: GeneratedModel | None) -> dict[str, Any] | None:
    if model is None:
        return None
    return {
        "format": "glb",
        "url": model.url,
        "size_bytes": model.size_bytes,
        "sha256": model.sha256,
        "validated": bool((model.validation_json or {}).get("valid")),
        "validation": model.validation_json or {},
    }


async def create_model_job(
    settings: Settings,
    *,
    broadcast,
    registry: TaskRegistry,
    project_id: str,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    options = dict(options or {})
    with session_scope() as session:
        project = get_project_or_404(session, project_id)
        if project.status not in _RESUMABLE:
            raise StateConflictError(
                "Research must complete before a model job can be created "
                f"(current status: {project.status})."
            )
        location = session.scalar(select(Location).where(Location.project_id == project_id))
        if location is None:
            raise StateConflictError("This project has no resolved location yet.")
        job = ModelJob(
            id=new_id(),
            project_id=project_id,
            status="queued",
            progress=2,
            stage="queued",
            options=options,
            warnings=[],
        )
        session.add(job)
        session.commit()
        job_id = job.id

    reporter = ProgressReporter(project_id, broadcast, update_project=False)
    await reporter.emit(
        "model_queued",
        "model",
        2,
        "Model job queued; preparing the geometry specification.",
        data={"model_id": job_id},
    )

    try:
        location_obj, buildings, documents = await asyncio.to_thread(
            _load_geometry_inputs, project_id
        )
        building_ids = options.get("building_ids")
        if building_ids is not None:
            if not isinstance(building_ids, list) or not all(
                isinstance(item, str) for item in building_ids
            ):
                raise InvalidInputError("options.building_ids must be a list of strings.")
            allowed = set(building_ids)
            buildings = [building for building in buildings if building["building_id"] in allowed]
            if not buildings:
                raise InvalidInputError("None of the requested buildings belong to this project.")
        if not buildings:
            raise StateConflictError("This project has no buildings to model.")
        preparation = await GeometryAgent(settings).prepare(
            project_id=project_id,
            location=location_obj,
            buildings=buildings,
            documents=documents,
            model_id=job_id,
            options=options,
        )
    except Exception as exc:
        await _fail_job(job_id, settings, broadcast, _message(exc))
        raise

    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        if job is None:
            raise NotFoundError("Model job disappeared during preparation.")
        job.status = "awaiting_worker"
        job.progress = 40
        job.stage = "awaiting_worker"
        job.geometry_spec_path = preparation.spec_path
        job.warnings = list(preparation.warnings)
        session.commit()

    await reporter.emit(
        "geometry_ready",
        "model",
        40,
        f"Geometry specification ready for {preparation.building_count} buildings.",
        data={
            "model_id": job_id,
            "geometry_spec_url": preparation.spec_url,
            "building_count": preparation.building_count,
            "estimated_height_count": preparation.estimated_height_count,
            "warnings": preparation.warnings[:10],
        },
    )

    if settings.blender_runner_command and options.get("auto_render", True):
        registry.spawn(
            _run_blender_worker(settings, broadcast, job_id),
            name=f"model:{job_id}",
        )
    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        if job is None:
            raise NotFoundError("Model job disappeared after preparation.")
        return model_job_contract(session, job, settings)


def get_model_job(
    settings: Settings, job_id: str, *, project_id: str | None = None
) -> dict[str, Any]:
    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        if job is None or (project_id and job.project_id != project_id):
            raise NotFoundError(f"Model job {job_id!r} was not found.")
        return model_job_contract(session, job, settings)


def list_model_jobs(
    settings: Settings, project_id: str, *, limit: int = 20, offset: int = 0
) -> dict[str, Any]:
    with session_scope() as session:
        get_project_or_404(session, project_id)
        rows = list(
            session.scalars(
                select(ModelJob)
                .where(ModelJob.project_id == project_id)
                .order_by(ModelJob.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
        )
        return {
            "items": [model_job_contract(session, job, settings) for job in rows],
            "limit": limit,
            "offset": offset,
        }


async def upload_model_artifact(
    settings: Settings,
    *,
    broadcast,
    job_id: str,
    data: bytes,
    from_worker: bool = False,
) -> dict[str, Any]:
    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        if job is None:
            raise NotFoundError(f"Model job {job_id!r} was not found.")
        blocked = {"queued", "preparing_geometry", "rendering"}
        if not from_worker:
            blocked.add("validating")
        if job.status in blocked:
            raise StateConflictError(f"Artifacts cannot be uploaded while the job is {job.status}.")
        if job.status == "completed":
            raise StateConflictError("This model job is already completed.")
        project_id = job.project_id

    export = ExportAgent(settings)
    exported = await export.ingest(project_id=project_id, model_id=job_id, data=data)
    validation = exported.validation.as_dict()
    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        if job is None:
            raise NotFoundError(f"Model job {job_id!r} was not found.")
        session.add(
            GeneratedModel(
                id=new_id(),
                job_id=job_id,
                project_id=project_id,
                format="glb",
                path=exported.path,
                url=exported.url,
                size_bytes=exported.size_bytes,
                sha256=exported.sha256,
                validation_json=validation,
            )
        )
        job.status = "completed"
        job.progress = 100
        job.stage = "completed"
        job.output_path = exported.path
        job.error = None
        job.completed_at = utcnow()
        job.warnings = list(job.warnings or []) + exported.validation.warnings
        project = session.get(Project, project_id)
        if project is not None and project.status in _RESUMABLE:
            project.status = "model_ready"
        session.flush()
        payload = model_job_contract(session, job, settings)

    reporter = ProgressReporter(project_id, broadcast, update_project=False)
    await reporter.emit(
        "model_completed",
        "model",
        100,
        "GLB model validated and published.",
        data={
            "model_id": job_id,
            "url": exported.url,
            "size_bytes": exported.size_bytes,
            "sha256": exported.sha256,
            "warnings": exported.validation.warnings[:10],
        },
    )
    return payload


async def _run_blender_worker(settings: Settings, broadcast, job_id: str) -> None:
    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        if job is None:
            return
        project_id = job.project_id
        job.status = "rendering"
        job.progress = 60
        job.stage = "rendering"
        session.commit()
    reporter = ProgressReporter(project_id, broadcast, update_project=False)
    await reporter.emit(
        "model_rendering",
        "model",
        60,
        "Blender worker is rendering the model.",
        data={"model_id": job_id},
    )
    job_dir = settings.model_jobs_dir / job_id
    output_path = job_dir / "model.glb"
    env = os.environ.copy()
    env.update(
        {
            "GEOTWIN_JOB_DIR": str(job_dir),
            "GEOTWIN_MODEL_ID": job_id,
            "GEOTWIN_PROJECT_ID": project_id,
            "GEOTWIN_GEOMETRY_SPEC": str(job_dir / "geometry.json"),
            "GEOTWIN_OUTPUT_PATH": str(output_path),
            "GEOTWIN_UNITS": "meters",
        }
    )
    command = settings.blender_runner_command
    if not command:
        await _fail_job(job_id, settings, broadcast, "Blender runner is not configured.")
        return
    try:
        process = await asyncio.create_subprocess_shell(
            command,
            cwd=str(REPO_ROOT),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=settings.blender_timeout_s
            )
        except TimeoutError:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                process.kill()
            await process.wait()
            await _fail_job(
                job_id,
                settings,
                broadcast,
                f"Blender worker exceeded {settings.blender_timeout_s} seconds.",
            )
            return
    except Exception as exc:
        logger.exception("Could not start Blender worker")
        await _fail_job(
            job_id, settings, broadcast, f"Blender worker could not start: {_message(exc)}"
        )
        return

    stderr_text = (stderr or b"").decode("utf-8", errors="replace")[-4000:]
    stdout_text = (stdout or b"").decode("utf-8", errors="replace")[-2000:]
    if process.returncode != 0:
        await _fail_job(
            job_id,
            settings,
            broadcast,
            f"Blender worker exited with code {process.returncode}. {stderr_text[-1500:]}",
        )
        return
    if not output_path.is_file():
        await _fail_job(
            job_id,
            settings,
            broadcast,
            "Blender worker completed but did not write model.glb.",
        )
        return
    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        if job is None:
            return
        job.status = "validating"
        job.progress = 90
        job.stage = "validating"
        if stdout_text:
            job.warnings = list(job.warnings or []) + [f"Blender stdout: {stdout_text[-500:]}"]
        session.commit()
    await reporter.emit(
        "model_validating",
        "model",
        90,
        "Validating the generated GLB.",
        data={"model_id": job_id},
    )
    try:
        data = await asyncio.to_thread(output_path.read_bytes)
        await upload_model_artifact(
            settings,
            broadcast=broadcast,
            job_id=job_id,
            data=data,
            from_worker=True,
        )
    except Exception as exc:
        await _fail_job(
            job_id, settings, broadcast, f"Generated GLB failed validation: {_message(exc)}"
        )


async def _fail_job(job_id: str, settings: Settings, broadcast, message: str) -> None:
    with session_scope() as session:
        job = session.get(ModelJob, job_id)
        if job is None:
            return
        project_id = job.project_id
        job.status = "failed"
        job.progress = 100
        job.stage = "failed"
        job.error = message[:4000]
        session.commit()
    reporter = ProgressReporter(project_id, broadcast, update_project=False)
    try:
        await reporter.emit(
            "model_failed",
            "model",
            100,
            message[:2000],
            data={"model_id": job_id, "error": message[:2000]},
        )
    except Exception:
        logger.exception("Could not emit model failure event")


def _message(exc: BaseException) -> str:
    from core.errors import GeoTwinError

    if isinstance(exc, GeoTwinError):
        return exc.message
    return str(exc)[:4000] or exc.__class__.__name__


__all__ = [
    "create_model_job",
    "get_model_job",
    "list_model_jobs",
    "model_job_contract",
    "upload_model_artifact",
]
