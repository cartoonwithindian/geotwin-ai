"""Shared FastAPI dependencies: settings, sessions, auth and rate limits."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from backend.ws.manager import WebSocketManager
from core.config import Settings
from core.errors import RateLimitedError
from core.rate_limit import SlidingWindowLimiter
from core.security import extract_api_key, verify_api_key
from database.session import get_db


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_ws_manager(request: Request) -> WebSocketManager:
    return request.app.state.ws_manager


def get_write_limiter(request: Request) -> SlidingWindowLimiter:
    return request.app.state.write_limiter


AppSettings = Annotated[Settings, Depends(get_app_settings)]
DatabaseSession = Annotated[Session, Depends(get_db)]
WsManager = Annotated[WebSocketManager, Depends(get_ws_manager)]


def require_api_key(
    request: Request,
    settings: AppSettings,
) -> None:
    """Validate the write key without recording or echoing it."""
    provided = extract_api_key(
        request.headers.get("authorization"),
        request.headers.get("x-api-key"),
    )
    verify_api_key(provided, settings)


def require_write_access(
    request: Request,
    settings: AppSettings,
    limiter: Annotated[SlidingWindowLimiter, Depends(get_write_limiter)],
) -> None:
    """Authentication + per-client rate limiting for mutating endpoints."""
    require_api_key(request, settings)
    client = request.client.host if request.client else "unknown"
    if not limiter.allow(client):
        raise RateLimitedError("Too many write requests; try again later.")
