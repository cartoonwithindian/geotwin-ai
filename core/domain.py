"""Domain models shared by agents, services and persistence.

These models are deliberately independent of SQLAlchemy and FastAPI. They are
serialised to JSON for database columns and to the public contracts.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.time import utcnow

SourceKind = Literal[
    "osm",
    "nominatim",
    "wikipedia",
    "wikidata",
    "wikimedia_commons",
    "youtube",
    "google_places",
    "google_maps",
    "official_website",
    "web",
    "document",
    "user_transcript",
]

ClaimStatus = Literal["verified", "estimated", "conflicting", "unknown"]
SubjectType = Literal["location", "building"]


def new_id() -> str:
    return str(uuid4())


class GeoPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    crs: Literal["EPSG:4326"] = "EPSG:4326"


class SourceRecord(BaseModel):
    """A source actually consulted. IDs are referenced by claims."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(default_factory=new_id)
    kind: SourceKind
    url: str
    title: str
    publisher: str | None = None
    retrieved_at: datetime = Field(default_factory=utcnow)
    license: str | None = None
    attribution: str | None = None
    reliability: float = Field(default=0.5, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("retrieved_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        from core.time import UTC

        return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class Claim(BaseModel):
    """One factual assertion attributed to one or more sources.

    ``value`` is null whenever the fact is unknown or conflicting. Estimates are
    allowed only with status "estimated"; they are never presented as verified.
    """

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(default_factory=new_id)
    subject_type: SubjectType
    subject_id: str
    field: str = Field(min_length=1, max_length=120)
    value: Any | None = None
    status: ClaimStatus = "estimated"
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    source_ids: list[str] = Field(default_factory=list, min_length=1)
    snippet: str | None = Field(default=None, max_length=1000)
    notes: str | None = None
    observed_at: datetime | None = None


class ConflictCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Any | None = None
    source_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    status: Literal["verified", "estimated", "unknown"] = "estimated"


class Conflict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conflict_id: str = Field(default_factory=new_id)
    subject_type: SubjectType
    subject_id: str
    field: str
    candidates: list[ConflictCandidate] = Field(min_length=2)
    resolution: Literal["unresolved", "preferred_authoritative", "merged"] = "unresolved"
    notes: str | None = None


class MissingField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    subject_type: SubjectType
    subject_id: str
    importance: Literal["required_for_model", "nice_to_have"] = "nice_to_have"
    notes: str | None = None


class ResolvedLocation(BaseModel):
    """Result of forward/reverse geocoding."""

    model_config = ConfigDict(extra="forbid")

    name: str
    display_name: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    bbox: list[float] | None = None
    address: dict[str, Any] = Field(default_factory=dict)
    boundary: dict[str, Any] | None = None
    osm_type: str | None = None
    osm_id: int | None = None
    category: str | None = None
    place_type: str | None = None
    importance: float | None = None
    matched_query: str | None = None
    wikipedia: str | None = None
    wikidata: str | None = None
    website: str | None = None
    extratags: dict[str, str] = Field(default_factory=dict)
    confidence: float = 0.0
    roads: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def coordinates(self) -> GeoPoint:
        return GeoPoint(latitude=self.latitude, longitude=self.longitude)


class BuildingRef(BaseModel):
    """Minimal persisted building reference used to attach research claims."""

    model_config = ConfigDict(extra="forbid")

    building_id: str
    osm_ref: str
    name: str | None = None
    floors: int | None = None
    height_meters: float | None = None
    latitude: float | None = None
    longitude: float | None = None
    has_footprint: bool = True
    tags: dict[str, str] = Field(default_factory=dict)


class MapBuilding(BaseModel):
    """A building footprint from OpenStreetMap (not yet a persisted record)."""

    model_config = ConfigDict(extra="forbid")

    osm_type: str
    osm_id: int
    osm_ref: str
    name: str | None = None
    building_type: str | None = None
    footprint: dict[str, Any] | None = None
    centroid: GeoPoint | None = None
    floors: int | None = None
    height_meters: float | None = None
    address: dict[str, Any] = Field(default_factory=dict)
    tags: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class MapRoad(BaseModel):
    model_config = ConfigDict(extra="forbid")

    osm_type: str = "way"
    osm_id: int
    name: str | None = None
    highway: str | None = None
    geometry: dict[str, Any] | None = None


class GeospatialResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    buildings: list[MapBuilding] = Field(default_factory=list)
    roads: list[MapRoad] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    truncated: bool = False


class ImageRecord(BaseModel):
    """Legally accessible image plus low-level visual measurements.

    Visual features are measurements, not architectural conclusions.
    """

    model_config = ConfigDict(extra="forbid")

    image_id: str = Field(default_factory=new_id)
    title: str
    source_url: str
    license: str | None = None
    attribution: str | None = None
    sha256: str
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    stored_path: str | None = None
    features: dict[str, Any] = Field(default_factory=dict)


class VideoRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_id: str
    title: str
    channel: str | None = None
    published_at: str | None = None
    url: str
    description: str | None = None
    transcript_available: bool = False
    transcript_text: str | None = None
    transcript_source: str | None = None


class ResearchBundle(BaseModel):
    """Aggregated output of the research agents before validation."""

    model_config = ConfigDict(extra="forbid")

    sources: list[SourceRecord] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    images: list[ImageRecord] = Field(default_factory=list)
    videos: list[VideoRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    documents_processed: int = 0

    def merge(self, other: ResearchBundle) -> ResearchBundle:
        """Return a new bundle with deduplicated source ids."""
        known = {source.source_id for source in self.sources}
        sources = self.sources + [s for s in other.sources if s.source_id not in known]
        return ResearchBundle(
            sources=sources,
            claims=self.claims + other.claims,
            images=self.images + other.images,
            videos=self.videos + other.videos,
            warnings=self.warnings + other.warnings,
            documents_processed=self.documents_processed + other.documents_processed,
        )


class ValidationOutcome(BaseModel):
    """Result of cross-source validation."""

    model_config = ConfigDict(extra="forbid")

    claims: list[Claim] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    missing: list[MissingField] = Field(default_factory=list)
    confidence: float = 0.0
    summary: str = ""
    warnings: list[str] = Field(default_factory=list)


class DocumentFacts(BaseModel):
    """Structured facts explicitly extracted from an authorized PDF."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    filename: str
    page_count: int = 0
    sha256: str | None = None
    building_name: str | None = None
    floors: int | None = None
    height_meters: float | None = None
    rooms: list[dict[str, Any]] = Field(default_factory=list)
    room_count: int | None = None
    floor_labels: list[str] = Field(default_factory=list)
    dimensions: list[dict[str, Any]] = Field(default_factory=list)
    architect: str | None = None
    year_built: int | None = None
    claims: list[Claim] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    text_extracted: bool = False
