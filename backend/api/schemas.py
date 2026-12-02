"""Request/response schemas for the public API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    query: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def _coordinates_together(self) -> ProjectCreate:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together")
        return self


class ResearchStartResponse(BaseModel):
    project_id: str
    status: str
    research_url: str
    status_url: str
    websocket_url: str


class ModelGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(min_length=1)
    building_ids: list[str] | None = None
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _merge_options(self) -> ModelGenerateRequest:
        if self.building_ids is not None:
            self.options = {**self.options, "building_ids": self.building_ids}
        return self


class MessageResponse(BaseModel):
    message: str
