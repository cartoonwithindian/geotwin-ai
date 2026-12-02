"""WebSocket routes for live research and model progress."""

from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.ws.manager import WebSocketManager

router = APIRouter()


def manager_for(websocket: WebSocket) -> WebSocketManager:
    return websocket.app.state.ws_manager


@router.websocket("/ws/projects/{project_id}")
async def project_progress(websocket: WebSocket, project_id: str, since_seq: int = 0) -> None:
    """Stream persisted progress events; ``since_seq`` replays missed events."""
    manager = manager_for(websocket)
    if not await manager.connect(project_id, websocket, since_seq=since_seq):
        return
    try:
        while True:
            message = await websocket.receive_text()
            if message.strip().lower() == "ping":
                await websocket.send_json({"type": "pong", "project_id": project_id})
    except WebSocketDisconnect:
        pass
    finally:
        await manager.disconnect(project_id, websocket)
