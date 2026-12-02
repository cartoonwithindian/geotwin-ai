"""Persisted, real-time progress reporting.

Progress is written to the database before broadcast, so reconnecting clients
can replay events. Events are only emitted for work that actually completed or
was explicitly skipped (e.g. missing optional API key); no timers are used.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from core.contracts import contract_errors
from core.domain import new_id
from core.time import isoformat_utc
from database.models import AgentTask, ProgressEvent, Project
from database.session import get_session_factory

logger = logging.getLogger(__name__)

Broadcast = Callable[[str, dict[str, Any]], Awaitable[None]]
VALID_STAGES = {
    "queued",
    "location",
    "web_research",
    "geospatial",
    "video",
    "images",
    "documents",
    "validation",
    "geometry",
    "model",
    "completed",
    "failed",
}


class ProgressReporter:
    def __init__(
        self,
        project_id: str,
        broadcast: Broadcast,
        *,
        update_project: bool = True,
    ) -> None:
        self.project_id = project_id
        self._broadcast = broadcast
        self.update_project = update_project

    async def emit(
        self,
        event_type: str,
        stage: str,
        progress: int,
        message: str,
        *,
        data: dict[str, Any] | None = None,
        project_status: str | None = None,
    ) -> dict[str, Any] | None:
        if stage not in VALID_STAGES:
            raise ValueError(f"Unknown progress stage {stage!r}")
        progress = max(0, min(100, int(progress)))
        payload = await asyncio.to_thread(
            self._persist_event,
            event_type,
            stage,
            progress,
            message,
            data or {},
            project_status,
        )
        if payload is None:
            return None
        errors = contract_errors("progress", payload)
        if errors:
            logger.error("Invalid progress event: %s", errors[:3])
        await self._broadcast(self.project_id, payload)
        return payload

    def _persist_event(
        self,
        event_type: str,
        stage: str,
        progress: int,
        message: str,
        data: dict[str, Any],
        project_status: str | None,
    ) -> dict[str, Any] | None:
        factory = get_session_factory()
        session = factory()
        try:
            project = session.get(Project, self.project_id)
            if project is None:
                return None
            if self.update_project:
                project.stage = stage
                project.research_progress = progress
                if project_status:
                    project.status = project_status
            if project_status:
                project.status = project_status
            session.add(
                ProgressEvent(
                    project_id=self.project_id,
                    type=event_type,
                    progress=progress,
                    stage=stage,
                    message=message[:2000],
                    data=data,
                )
            )
            session.commit()
            event = (
                session.query(ProgressEvent)
                .filter(ProgressEvent.project_id == self.project_id)
                .order_by(ProgressEvent.id.desc())
                .first()
            )
            assert event is not None
            return {
                "seq": event.id,
                "project_id": self.project_id,
                "type": event_type,
                "progress": progress,
                "stage": stage,
                "message": message,
                "data": data,
                "timestamp": isoformat_utc(event.timestamp),
            }
        except Exception:
            session.rollback()
            logger.exception("Failed to persist progress event")
            return None
        finally:
            session.close()

    async def start_task(self, agent_name: str, detail: str | None = None) -> str:
        task_id = new_id()
        await asyncio.to_thread(self._create_task, task_id, agent_name, detail)
        return task_id

    def _create_task(self, task_id: str, agent_name: str, detail: str | None) -> None:
        factory = get_session_factory()
        session = factory()
        try:
            if session.get(Project, self.project_id) is None:
                return
            session.add(
                AgentTask(
                    id=task_id,
                    project_id=self.project_id,
                    agent_name=agent_name,
                    status="running",
                    progress=0,
                    detail=detail,
                )
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Failed to create agent task")
        finally:
            session.close()

    async def finish_task(
        self,
        task_id: str,
        *,
        status: str,
        detail: str | None = None,
        error: str | None = None,
        progress: int = 100,
    ) -> None:
        await asyncio.to_thread(self._finish_task, task_id, status, detail, error, progress)

    def _finish_task(
        self,
        task_id: str,
        status: str,
        detail: str | None,
        error: str | None,
        progress: int,
    ) -> None:
        from core.time import utcnow

        factory = get_session_factory()
        session = factory()
        try:
            task = session.get(AgentTask, task_id)
            if task is None:
                return
            task.status = status
            task.progress = max(0, min(100, progress))
            task.detail = detail
            task.error = error[:4000] if error else None
            task.finished_at = utcnow()
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Failed to finish agent task")
        finally:
            session.close()
