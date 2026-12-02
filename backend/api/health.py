"""Liveness/readiness endpoint with non-secret provider status."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from backend.deps import AppSettings
from core.time import isoformat_utc
from database.session import check_db

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(request: Request, settings: AppSettings) -> dict:
    database_ok = await asyncio.to_thread(check_db, settings)
    manager = request.app.state.ws_manager
    registry = request.app.state.tasks
    return {
        "status": "ok" if database_ok else "degraded",
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "timestamp": isoformat_utc(),
        "database": {"connected": database_ok},
        "auth": {
            "configured": settings.api_key is not None,
            "insecure_dev_allowed": settings.allow_insecure_dev,
        },
        "providers": settings.provider_status(),
        "runtime": {
            "active_background_tasks": registry.active,
            "websocket_connections": manager.connection_count(),
            "research_radius_m": settings.research_radius_m,
            "max_buildings": settings.max_buildings,
            "max_upload_mb": settings.max_upload_mb,
            "max_model_upload_mb": settings.max_model_upload_mb,
        },
        "links": {"docs": "/docs", "openapi": "/openapi.json"},
    }
