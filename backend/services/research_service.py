"""Start, recover and expose research runs."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from sqlalchemy import select

from agents.orchestrator import ResearchOrchestrator
from backend.services.tasks import TaskRegistry
from core.config import Settings
from core.errors import NotFoundError, StateConflictError
from core.time import isoformat_utc, utcnow
from database.models import Project, ResearchReport
from database.repository import get_project_or_404
from database.session import session_scope

logger = logging.getLogger(__name__)


def claim_research(project_id: str) -> dict[str, Any]:
    """Atomically mark a project as researching; reject concurrent runs."""
    with session_scope() as session:
        project = get_project_or_404(session, project_id)
        if project.status == "researching":
            raise StateConflictError("Research is already running for this project.")
        project.status = "researching"
        project.stage = "queued"
        project.research_progress = 0
        project.error = None
        return {
            "project_id": project.id,
            "name": project.name,
            "status": project.status,
            "started_at": isoformat_utc(utcnow()),
        }


def start_research(
    settings: Settings,
    *,
    broadcast,
    registry: TaskRegistry,
    project_id: str,
) -> dict[str, Any]:
    """Validate, claim and schedule a research run. Returns immediately."""
    claimed = claim_research(project_id)
    orchestrator = ResearchOrchestrator(settings=settings, broadcast=broadcast)
    registry.spawn(orchestrator.run(project_id), name=f"research:{project_id}")
    return claimed


def recover_stale_runs() -> int:
    """On startup, fail runs interrupted by a process restart instead of lying."""
    with session_scope() as session:
        rows = list(session.scalars(select(Project).where(Project.status == "researching")))
        for project in rows:
            project.status = "failed"
            project.stage = "failed"
            project.error = (
                "Research was interrupted by a server restart. Start the research again."
            )
        return len(rows)


def research_report(project_id: str) -> dict[str, Any] | None:
    with session_scope() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise NotFoundError(f"Project {project_id!r} was not found.")
        row = session.scalar(select(ResearchReport).where(ResearchReport.project_id == project_id))
        return dict(row.report_json) if row is not None and row.report_json else None


def research_status(project_id: str) -> dict[str, Any]:
    with session_scope() as session:
        project = get_project_or_404(session, project_id)
        report = session.scalar(
            select(ResearchReport).where(ResearchReport.project_id == project_id)
        )
        return {
            "project_id": project.id,
            "status": project.status,
            "stage": project.stage,
            "progress": project.research_progress,
            "error": project.error,
            "has_report": report is not None,
            "confidence": round(float(report.confidence), 4) if report else 0.0,
            "updated_at": isoformat_utc(project.updated_at),
        }


async def wait_for_task(registry: TaskRegistry, timeout: float = 60.0) -> None:
    """Test helper: wait until all scheduled runs finish."""
    deadline = asyncio.get_running_loop().time() + timeout
    while registry.active:
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError("Research tasks did not finish in time.")
        await asyncio.sleep(0.05)
