"""API route assembly."""

from fastapi import APIRouter

from backend.api import documents, health, models, projects

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(projects.router)
api_router.include_router(documents.router)
api_router.include_router(models.router)

__all__ = ["api_router"]
