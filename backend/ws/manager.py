"""WebSocket fan-out with per-project serialisation and event replay.

Events are persisted before broadcast. A connecting client receives all events
after ``since_seq`` under the same per-project lock used by broadcast, so no
event can slip between replay and subscription.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import defaultdict
from typing import Any

from fastapi import WebSocket
from sqlalchemy import select

from core.time import isoformat_utc
from database.models import ProgressEvent, Project
from database.session import session_scope

logger = logging.getLogger(__name__)

_SEND_TIMEOUT = 5.0
_MAX_REPLAY = 1000


class WebSocketManager:
    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def connect(self, project_id: str, websocket: WebSocket, *, since_seq: int = 0) -> bool:
        """Accept and replay events. Return False when the connection was closed."""
        await websocket.accept()
        lock = self._locks[project_id]
        async with lock:
            if not _project_exists(project_id):
                await websocket.close(code=4404, reason="Project not found")
                return False
            events = await asyncio.to_thread(_load_events, project_id, since_seq)
            for event in events:
                try:
                    await asyncio.wait_for(websocket.send_json(event), timeout=_SEND_TIMEOUT)
                except Exception:
                    await websocket.close(code=1011)
                    return False
            self._connections[project_id].add(websocket)
        logger.info(
            "WebSocket connected for project %s (replayed %d events)",
            project_id,
            len(events),
        )
        return True

    async def disconnect(self, project_id: str, websocket: WebSocket) -> None:
        async with self._locks[project_id]:
            self._connections[project_id].discard(websocket)
        logger.info("WebSocket disconnected for project %s", project_id)

    async def broadcast(self, project_id: str, payload: dict[str, Any]) -> None:
        lock = self._locks[project_id]
        async with lock:
            connections = list(self._connections.get(project_id, ()))
            dead: list[WebSocket] = []
            for websocket in connections:
                try:
                    await asyncio.wait_for(websocket.send_json(payload), timeout=_SEND_TIMEOUT)
                except Exception:
                    dead.append(websocket)
            for websocket in dead:
                self._connections[project_id].discard(websocket)

    def connection_count(self, project_id: str | None = None) -> int:
        if project_id is not None:
            return len(self._connections.get(project_id, ()))
        return sum(len(items) for items in self._connections.values())

    async def close_all(self) -> None:
        for connections in list(self._connections.values()):
            for websocket in list(connections):
                with contextlib.suppress(Exception):
                    await websocket.close(code=1001)
        self._connections.clear()


def _project_exists(project_id: str) -> bool:
    with session_scope() as session:
        return session.get(Project, project_id) is not None


def _load_events(project_id: str, since_seq: int) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = list(
            session.scalars(
                select(ProgressEvent)
                .where(
                    ProgressEvent.project_id == project_id,
                    ProgressEvent.id > max(0, since_seq),
                )
                .order_by(ProgressEvent.id.asc())
                .limit(_MAX_REPLAY)
            )
        )
        return [
            {
                "seq": row.id,
                "project_id": row.project_id,
                "type": row.type,
                "progress": row.progress,
                "stage": row.stage,
                "message": row.message,
                "data": row.data or {},
                "timestamp": isoformat_utc(row.timestamp),
            }
            for row in rows
        ]
