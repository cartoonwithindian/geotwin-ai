"""WebSocket progress replay with no lost or fabricated events."""

from __future__ import annotations

from uuid import uuid4

import pytest
from starlette.websockets import WebSocketDisconnect

from database.models import ProgressEvent
from database.session import session_scope
from tests.helpers import create_project_record


def _add_event(project_id: str, *, event_type: str, progress: int, message: str) -> int:
    with session_scope() as session:
        event = ProgressEvent(
            project_id=project_id,
            type=event_type,
            progress=progress,
            stage="queued",
            message=message,
            data={"note": message},
        )
        session.add(event)
        session.flush()
        return event.id


def test_websocket_replays_persisted_events_then_accepts_pings(client):
    project_id = create_project_record()
    first = _add_event(project_id, event_type="research_started", progress=0, message="queued")
    second = _add_event(project_id, event_type="location_resolved", progress=10, message="located")

    with client.websocket_connect(f"/ws/projects/{project_id}?since_seq=0") as websocket:
        one = websocket.receive_json()
        two = websocket.receive_json()
        websocket.send_text("ping")
        pong = websocket.receive_json()

    assert one["seq"] == first
    assert two["seq"] == second
    assert one["message"] == "queued"
    assert two["stage"] == "queued"
    assert pong == {"type": "pong", "project_id": project_id}


def test_websocket_since_seq_skips_already_seen_events(client):
    project_id = create_project_record()
    first = _add_event(project_id, event_type="research_started", progress=0, message="queued")
    second = _add_event(
        project_id, event_type="validation_completed", progress=90, message="validated"
    )

    with client.websocket_connect(f"/ws/projects/{project_id}?since_seq={first}") as websocket:
        event = websocket.receive_json()

    assert event["seq"] == second
    assert event["message"] == "validated"


def test_websocket_unknown_project_is_closed(client):
    with (
        pytest.raises(WebSocketDisconnect) as error,
        client.websocket_connect(f"/ws/projects/{uuid4()}") as websocket,
    ):
        websocket.receive_json()
    assert error.value.code == 4404
