"""FastAPI application factory and process lifecycle."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.api.router import api_router
from backend.services.research_service import recover_stale_runs
from backend.services.tasks import TaskRegistry
from backend.ws.manager import WebSocketManager
from backend.ws.routes import router as websocket_router
from core.config import Settings, get_settings
from core.errors import GeoTwinError
from core.logging import configure_logging, request_id_var
from core.rate_limit import SlidingWindowLimiter
from core.time import isoformat_utc
from database.session import init_db

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging("DEBUG" if settings.environment == "development" else "INFO")
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "AI-powered geographic research and 3D digital-twin reconstruction. "
            "Unknown facts are null; estimates and conflicts are labelled."
        ),
        lifespan=_lifespan,
    )
    app.state.settings = settings
    app.state.ws_manager = WebSocketManager()
    app.state.tasks = TaskRegistry()
    app.state.write_limiter = SlidingWindowLimiter(settings.rate_limit_per_minute)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "X-API-Key", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)
    app.middleware("http")(_request_context)
    app.middleware("http")(_security_headers)

    app.include_router(api_router)
    app.include_router(websocket_router)

    # Only generated/public artifacts are mounted. Uploaded documents are NOT
    # statically served; download requires API-key authentication.
    app.mount(
        "/files/models",
        StaticFiles(directory=settings.models_dir, check_dir=False),
        name="model-files",
    )
    app.mount(
        "/files/model_jobs",
        StaticFiles(directory=settings.model_jobs_dir, check_dir=False),
        name="model-job-files",
    )
    app.mount(
        "/files/projects",
        StaticFiles(directory=settings.projects_dir, check_dir=False),
        name="project-files",
    )
    app.mount(
        "/files/images",
        StaticFiles(directory=settings.images_dir, check_dir=False),
        name="image-files",
    )

    @app.get("/", include_in_schema=False)
    async def root() -> dict:
        return {
            "service": settings.app_name,
            "version": settings.app_version,
            "docs": "/docs",
            "health": "/api/v1/health",
            "timestamp": isoformat_utc(),
        }

    _register_error_handlers(app)
    return app


@asynccontextmanager
async def _lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    settings.ensure_directories()
    await asyncio.to_thread(init_db, settings)
    recovered = await asyncio.to_thread(recover_stale_runs)
    if recovered:
        logger.warning("Marked %d interrupted research run(s) as failed", recovered)
    logger.info(
        "GeoTwin API ready (env=%s, auth=%s, offline=%s)",
        settings.environment,
        "configured" if settings.api_key else "insecure-dev",
        settings.offline,
    )
    try:
        yield
    finally:
        await app.state.tasks.shutdown(timeout=10.0)
        await app.state.ws_manager.close_all()


async def _request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid4().hex
    token = request_id_var.set(request_id[:64])
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id[:64]
        return response
    finally:
        request_id_var.reset(token)


async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(GeoTwinError)
    async def handle_geotwin_error(request: Request, exc: GeoTwinError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "location": list(error.get("loc", ())),
                "message": error.get("msg", "Invalid value"),
                "type": error.get("type", "value_error"),
            }
            for error in exc.errors()[:20]
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "invalid_input",
                    "message": "The request body or parameters are invalid.",
                    "details": {"errors": errors},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            405: "method_not_allowed",
            413: "payload_too_large",
            415: "unsupported_media_type",
            429: "rate_limited",
        }.get(exc.status_code, "http_error")
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": str(exc.detail)}},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected server error occurred.",
                }
            },
        )


app = create_app()
