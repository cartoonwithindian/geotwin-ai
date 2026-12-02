"""Persistence helpers for research results and contract payload assembly."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from core.confidence import building_confidence
from core.contracts import validate_contract
from core.domain import (
    Claim,
    Conflict,
    GeospatialResult,
    ImageRecord,
    MapBuilding,
    MissingField,
    ResolvedLocation,
    SourceRecord,
    VideoRecord,
)
from core.errors import NotFoundError
from core.geo import geometry_area_m2
from core.time import isoformat_utc, utcnow
from database.models import (
    Building,
    Location,
    Project,
    ResearchReport,
    ResearchSource,
    ValidationReport,
)

DISCLAIMER = (
    "GeoTwin AI combines mapped data, secondary sources and user-authorized "
    "documents. Estimated and conflicting values are labelled. This is a research "
    "aid, not a survey or a security assessment."
)
GEOTWIN_SCHEMA_VERSION = "1.0.0"


def get_project_or_404(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError(f"Project {project_id!r} was not found.")
    return project


def get_building_or_404(session: Session, building_id: str) -> Building:
    building = session.get(Building, building_id)
    if building is None:
        raise NotFoundError(f"Building {building_id!r} was not found.")
    return building


def source_to_contract(source: ResearchSource) -> dict[str, Any]:
    return {
        "source_id": source.id,
        "kind": source.kind,
        "url": source.url,
        "title": source.title,
        "publisher": source.publisher,
        "retrieved_at": isoformat_utc(source.retrieved_at),
        "license": source.license,
        "attribution": source.attribution,
        "reliability": source.reliability,
        "metadata": source.metadata_json or {},
    }


def source_record_to_contract(source: SourceRecord) -> dict[str, Any]:
    return {
        "source_id": source.source_id,
        "kind": source.kind,
        "url": source.url,
        "title": source.title,
        "publisher": source.publisher,
        "retrieved_at": isoformat_utc(source.retrieved_at),
        "license": source.license,
        "attribution": source.attribution,
        "reliability": source.reliability,
        "metadata": source.metadata,
    }


def claim_to_contract(claim: Claim) -> dict[str, Any]:
    return claim.model_dump(mode="json")


def _dedupe_sources(
    sources: list[SourceRecord], claims: list[Claim]
) -> tuple[list[SourceRecord], list[Claim]]:
    """Deduplicate by URL and rewrite claim source references."""
    by_url: dict[str, SourceRecord] = {}
    id_map: dict[str, str] = {}
    ordered: list[SourceRecord] = []
    for source in sources:
        existing = by_url.get(source.url)
        if existing is not None:
            id_map[source.source_id] = existing.source_id
            continue
        by_url[source.url] = source
        ordered.append(source)
        id_map[source.source_id] = source.source_id
    rewritten: list[Claim] = []
    for claim in claims:
        source_ids = list(dict.fromkeys(id_map.get(sid, sid) for sid in claim.source_ids))
        if not source_ids:
            continue
        rewritten.append(claim.model_copy(update={"source_ids": source_ids}))
    return ordered, rewritten


def upsert_location(
    session: Session,
    project: Project,
    resolved: ResolvedLocation,
    *,
    confidence: float,
    attributions: list[str],
) -> Location:
    location = session.scalar(select(Location).where(Location.project_id == project.id))
    if location is None:
        from core.domain import new_id

        location = Location(
            id=new_id(),
            project_id=project.id,
            name=resolved.name,
            display_name=resolved.display_name,
            query=resolved.matched_query or project.query,
            latitude=resolved.latitude,
            longitude=resolved.longitude,
        )
        session.add(location)
    location.name = resolved.name[:300]
    location.display_name = resolved.display_name[:1000]
    location.query = (resolved.matched_query or project.query)[:300]
    location.latitude = resolved.latitude
    location.longitude = resolved.longitude
    location.bbox = resolved.bbox
    location.address = resolved.address or {}
    location.boundary = resolved.boundary
    location.roads = location.roads or []
    location.osm_type = resolved.osm_type
    location.osm_id = resolved.osm_id
    location.category = resolved.category
    location.place_type = resolved.place_type
    location.importance = resolved.importance
    location.confidence = confidence
    location.attributions = attributions
    project.location_name = resolved.display_name[:300]
    session.flush()
    return location


def _osm_claim(
    *,
    building_id: str,
    field: str,
    value: Any,
    source: SourceRecord,
    snippet: str,
    confidence: float = 0.6,
) -> Claim:
    return Claim(
        subject_type="building",
        subject_id=building_id,
        field=field,
        value=value,
        status="estimated",
        confidence=confidence,
        source_ids=[source.source_id],
        snippet=snippet,
    )


def persist_geospatial(
    session: Session,
    project: Project,
    location: Location,
    result: GeospatialResult,
    source: SourceRecord,
) -> tuple[list[Building], list[Claim], list[SourceRecord]]:
    """Create/update building rows from OSM and return provenance claims."""
    location.roads = [road.model_dump(mode="json") for road in result.roads]
    existing = {
        row.osm_ref: row
        for row in session.scalars(select(Building).where(Building.project_id == project.id))
    }
    buildings: list[Building] = []
    claims: list[Claim] = []
    from core.domain import new_id

    for item in result.buildings:
        row = existing.get(item.osm_ref)
        if row is None:
            row = Building(
                id=new_id(),
                project_id=project.id,
                location_id=location.id,
                osm_type=item.osm_type,
                osm_id=item.osm_id,
                osm_ref=item.osm_ref,
                floor_information={},
                height_information={},
                attributes={},
                architectural_documents=[],
                provenance={},
            )
            session.add(row)
        row.location_id = location.id
        row.name = item.name
        row.building_type = item.building_type
        row.footprint = item.footprint
        row.latitude = item.centroid.latitude if item.centroid else None
        row.longitude = item.centroid.longitude if item.centroid else None
        row.floors = item.floors
        row.height_meters = item.height_meters
        row.floor_information = {
            "verified": False,
            "status": "estimated" if item.floors is not None else "unknown",
            "source": f"https://www.openstreetmap.org/{item.osm_ref}",
            "sources": [f"https://www.openstreetmap.org/{item.osm_ref}"],
            "notes": (
                "Mapped OSM building:levels value; not verified by an architectural document."
                if item.floors is not None
                else "No floor count mapped in OSM."
            ),
        }
        row.height_information = {
            "verified": False,
            "status": "estimated" if item.height_meters is not None else "unknown",
            "source": f"https://www.openstreetmap.org/{item.osm_ref}",
            "sources": [f"https://www.openstreetmap.org/{item.osm_ref}"],
            "notes": (
                "Mapped OSM height tag; not verified by an architectural document."
                if item.height_meters is not None
                else "No height mapped in OSM."
            ),
        }
        row.attributes = {
            **(row.attributes or {}),
            "osm_url": f"https://www.openstreetmap.org/{item.osm_ref}",
            "osm_tags": item.tags,
            "address": item.address,
            "footprint_area_m2": round(geometry_area_m2(item.footprint), 2),
        }
        row.confidence = building_confidence(item)
        buildings.append(row)

        item_claims: list[Claim] = []
        if item.name:
            item_claims.append(
                _osm_claim(
                    building_id=row.id,
                    field="name",
                    value=item.name,
                    source=source,
                    snippet=f"OSM tag name={item.name}",
                    confidence=0.7,
                )
            )
        if item.floors is not None:
            item_claims.append(
                _osm_claim(
                    building_id=row.id,
                    field="floors",
                    value=item.floors,
                    source=source,
                    snippet=f"OSM tag building:levels={item.tags.get('building:levels')}",
                    confidence=0.62,
                )
            )
        if item.height_meters is not None:
            item_claims.append(
                _osm_claim(
                    building_id=row.id,
                    field="height_meters",
                    value=item.height_meters,
                    source=source,
                    snippet=f"OSM tag height={item.tags.get('height')}",
                    confidence=0.6,
                )
            )
        if item.building_type:
            item_claims.append(
                _osm_claim(
                    building_id=row.id,
                    field="building_type",
                    value=item.building_type,
                    source=source,
                    snippet=f"OSM tag building={item.building_type}",
                    confidence=0.7,
                )
            )
        if item.address:
            item_claims.append(
                _osm_claim(
                    building_id=row.id,
                    field="address",
                    value=item.address,
                    source=source,
                    snippet="OSM addr:* tags",
                    confidence=0.65,
                )
            )
        claims.extend(item_claims)
        row.provenance = {
            "claims": [claim.model_dump(mode="json") for claim in item_claims],
            "sources": [source_record_to_contract(source)],
            "warnings": item.warnings,
        }
    session.flush()
    return buildings, claims, [source]


def building_contract(row: Building) -> dict[str, Any]:
    """Convert a Building row to the shared contract."""
    provenance = row.provenance or {}
    return {
        "building_id": row.id,
        "name": row.name,
        "building_type": row.building_type,
        "footprint": row.footprint,
        "centroid": (
            {
                "latitude": row.latitude,
                "longitude": row.longitude,
                "crs": "EPSG:4326",
            }
            if row.latitude is not None and row.longitude is not None
            else None
        ),
        "floors": row.floors,
        "height_meters": row.height_meters,
        "floor_information": row.floor_information or _unknown_info(),
        "height_information": row.height_information or _unknown_info(),
        "architectural_documents": row.architectural_documents or [],
        "attributes": row.attributes or {},
        "provenance": {
            "claims": provenance.get("claims", []),
            "sources": provenance.get("sources", []),
            "warnings": provenance.get("warnings", []),
        },
        "confidence": round(float(row.confidence or 0.0), 4),
    }


def _unknown_info() -> dict[str, Any]:
    return {
        "verified": False,
        "status": "unknown",
        "source": None,
        "sources": [],
        "notes": None,
    }


def location_contract(session: Session, project: Project) -> dict[str, Any]:
    location = session.scalar(select(Location).where(Location.project_id == project.id))
    if location is None:
        raise NotFoundError("This project has no resolved location yet.")
    buildings = list(
        session.scalars(
            select(Building).where(Building.project_id == project.id).order_by(Building.osm_ref)
        )
    )
    sources = list(
        session.scalars(select(ResearchSource).where(ResearchSource.project_id == project.id))
    )
    payload = {
        "location_id": location.id,
        "name": location.name,
        "query": location.query,
        "address": location.address or {},
        "coordinates": {
            "latitude": location.latitude,
            "longitude": location.longitude,
            "crs": "EPSG:4326",
        },
        "bbox": location.bbox,
        "boundary": location.boundary,
        "research_status": _research_status(project.status),
        "buildings": [building_contract(row) for row in buildings],
        "sources": [source_to_contract(source) for source in sources],
        "confidence": round(float(location.confidence or 0.0), 4),
        "attribution": location.attributions or [],
        "disclaimer": DISCLAIMER,
    }
    validate_contract("location", payload)
    return payload


def _research_status(project_status: str) -> str:
    return {
        "created": "pending",
        "researching": "researching",
        "researched": "researched",
        "partial": "partial",
        "failed": "failed",
        "model_ready": "researched",
    }.get(project_status, "pending")


def research_report(session: Session, project_id: str) -> dict[str, Any] | None:
    report = session.scalar(select(ResearchReport).where(ResearchReport.project_id == project_id))
    return report.report_json if report is not None else None


def save_full_research(
    session: Session,
    project: Project,
    *,
    location: Location,
    sources: list[SourceRecord],
    claims: list[Claim],
    conflicts: list[Conflict],
    missing: list[MissingField],
    images: list[ImageRecord],
    videos: list[VideoRecord],
    warnings: list[str],
    report_confidence: float,
    validation_summary: str,
    documents_processed: int,
) -> dict[str, Any]:
    """Replace project sources/report and refine buildings from validated claims.

    The caller must have already validated that every ``source_id`` in claims is
    present in ``sources``. URLs are deduplicated defensively.
    """
    sources, claims = _dedupe_sources(sources, claims)
    valid_source_ids = {source.source_id for source in sources}
    claims = [
        claim
        for claim in claims
        if all(source_id in valid_source_ids for source_id in claim.source_ids)
    ]

    session.execute(delete(ResearchSource).where(ResearchSource.project_id == project.id))
    rows: list[ResearchSource] = []
    for source in sources:
        row = ResearchSource(
            id=source.source_id,
            project_id=project.id,
            kind=source.kind,
            url=source.url,
            title=source.title[:500],
            publisher=source.publisher,
            retrieved_at=source.retrieved_at,
            license=source.license,
            attribution=source.attribution,
            reliability=source.reliability,
            metadata_json=source.metadata,
        )
        rows.append(row)
        session.add(row)
    session.flush()

    source_contracts = [source_to_contract(row) for row in rows]
    applied = apply_validated_claims(
        session,
        project,
        claims=claims,
        conflicts=conflicts,
        sources=sources,
        warnings=warnings,
    )

    report = {
        "project_id": project.id,
        "location_query": project.query,
        "location_id": location.id,
        "generated_at": isoformat_utc(),
        "sources": source_contracts,
        "claims": [claim_to_contract(claim) for claim in claims],
        "conflicts": [conflict.model_dump(mode="json") for conflict in conflicts],
        "missing": [missing_item.model_dump(mode="json") for missing_item in missing],
        "media": {
            "images": [_image_contract(image) for image in images],
            "videos": [_video_contract(video) for video in videos],
        },
        "stats": {
            "source_count": len(source_contracts),
            "claim_count": len(claims),
            "verified_count": sum(1 for claim in claims if claim.status == "verified"),
            "estimated_count": sum(1 for claim in claims if claim.status == "estimated"),
            "conflict_count": len(conflicts),
            "missing_count": len(missing),
            "building_count": applied["building_count"],
        },
        "confidence": round(report_confidence, 4),
        "warnings": warnings,
        "disclaimer": DISCLAIMER,
    }
    validate_contract("research", report)

    existing = session.scalar(select(ResearchReport).where(ResearchReport.project_id == project.id))
    if existing is None:
        existing = ResearchReport(
            id=project.id,
            project_id=project.id,
            report_json=report,
            confidence=report_confidence,
        )
        session.add(existing)
    else:
        existing.report_json = report
        existing.confidence = report_confidence
        existing.updated_at = utcnow()
    from core.domain import new_id

    session.add(
        ValidationReport(
            id=new_id(),
            project_id=project.id,
            status="completed" if not conflicts else "completed_with_conflicts",
            confidence=report_confidence,
            claims=[claim_to_contract(claim) for claim in claims],
            conflicts=[conflict.model_dump(mode="json") for conflict in conflicts],
            missing=[item.model_dump(mode="json") for item in missing],
            summary=validation_summary,
        )
    )
    # Project status/stage is finalized by the orchestrator after geometry
    # preparation, so progress never reaches 100 before the run is really done.
    project.location_name = location.display_name[:300]
    project.error = None
    session.flush()
    return report


def _image_contract(image: ImageRecord) -> dict[str, Any]:
    return {
        "image_id": image.image_id,
        "title": image.title,
        "source_url": image.source_url,
        "license": image.license,
        "attribution": image.attribution,
        "sha256": image.sha256,
        "width": image.width,
        "height": image.height,
        "features": image.features,
    }


def _video_contract(video: VideoRecord) -> dict[str, Any]:
    return {
        "video_id": video.video_id,
        "title": video.title,
        "channel": video.channel,
        "published_at": video.published_at,
        "url": video.url,
        "description": video.description,
        "transcript_available": video.transcript_available,
        "transcript_text": video.transcript_text,
        "transcript_source": video.transcript_source,
    }


def apply_validated_claims(
    session: Session,
    project: Project,
    *,
    claims: list[Claim],
    conflicts: list[Conflict],
    sources: list[SourceRecord],
    warnings: list[str],
) -> dict[str, Any]:
    """Write resolved factual values and provenance to building rows."""
    sources_by_id = {source.source_id: source for source in sources}
    buildings = list(session.scalars(select(Building).where(Building.project_id == project.id)))
    conflicts_by_building: dict[str, int] = {}
    for conflict in conflicts:
        if conflict.subject_type == "building":
            conflicts_by_building[conflict.subject_id] = (
                conflicts_by_building.get(conflict.subject_id, 0) + 1
            )
    applied_count = 0
    for row in buildings:
        related = [
            claim
            for claim in claims
            if claim.subject_type == "building" and claim.subject_id == row.id
        ]
        by_field: dict[str, list[Claim]] = {}
        for claim in related:
            by_field.setdefault(claim.field, []).append(claim)

        def resolved_value(field: str, by_field: dict[str, list[Claim]] = by_field) -> Any:
            options = by_field.get(field, [])
            usable = [
                c for c in options if c.status in {"verified", "estimated"} and c.value is not None
            ]
            if not usable:
                return None
            preferred = next((c for c in usable if c.status == "verified"), usable[0])
            return preferred.value

        def info_for(
            field: str,
            by_field: dict[str, list[Claim]] = by_field,
            row: Building = row,
        ) -> dict[str, Any]:
            options = by_field.get(field, [])
            if not options:
                return _unknown_info()
            usable = [c for c in options if c.value is not None]
            if not usable:
                return _unknown_info()
            preferred = next(
                (c for c in usable if c.status == "verified"),
                next((c for c in usable if c.status == "estimated"), usable[0]),
            )
            conflict_conf = next(
                (
                    c
                    for c in conflicts
                    if c.subject_type == "building"
                    and c.subject_id == row.id
                    and c.field == field
                    and c.resolution == "unresolved"
                ),
                None,
            )
            status = "conflicting" if conflict_conf else preferred.status
            urls = []
            for claim in options:
                for source_id in claim.source_ids:
                    source = sources_by_id.get(source_id)
                    if source and source.url not in urls:
                        urls.append(source.url)
            primary = urls[0] if urls else None
            notes = []
            if conflict_conf:
                notes.append("Sources disagree; no single value is asserted.")
            if preferred.notes:
                notes.append(preferred.notes)
            return {
                "verified": status == "verified",
                "status": status,
                "source": primary,
                "sources": urls,
                "notes": " ".join(notes) or None,
            }

        name = resolved_value("name") or resolved_value("official_name")
        if isinstance(name, str) and name.strip():
            row.name = name.strip()[:300]
        elif by_field.get("name") or by_field.get("official_name"):
            # An unresolved conflict must not keep one candidate as if it won.
            row.name = None
        floors_value = resolved_value("floors")
        if isinstance(floors_value, (int, float)) and not isinstance(floors_value, bool):
            row.floors = int(floors_value)
        elif by_field.get("floors"):
            row.floors = None
        height_value = resolved_value("height_meters")
        if isinstance(height_value, (int, float)) and not isinstance(height_value, bool):
            row.height_meters = float(height_value)
        elif by_field.get("height_meters"):
            row.height_meters = None

        row.floor_information = info_for("floors")
        row.height_information = info_for("height_meters")
        attrs: dict[str, Any] = dict(row.attributes or {})
        for field in (
            "architect",
            "year_built",
            "architectural_style",
            "website",
            "address",
            "building_type",
        ):
            value = resolved_value(field)
            if value is not None:
                attrs[field] = value
        attrs["validation_warnings"] = [
            w for w in warnings if row.osm_ref in w or "building" in w.lower()
        ][:20]
        row.attributes = attrs

        referenced_ids = {sid for claim in related for sid in claim.source_ids}
        provenance_sources = [
            source_record_to_contract(sources_by_id[sid])
            for sid in referenced_ids
            if sid in sources_by_id
        ]
        row.provenance = {
            "claims": [claim.model_dump(mode="json") for claim in related],
            "sources": provenance_sources,
            "warnings": [w for w in warnings if "height" in w.lower() or "floor" in w.lower()][:20],
        }
        map_model = MapBuilding(
            osm_type=row.osm_type,
            osm_id=row.osm_id,
            osm_ref=row.osm_ref,
            name=row.name,
            building_type=row.building_type,
            footprint=row.footprint,
            centroid=None,
            floors=row.floors,
            height_meters=row.height_meters,
            tags=(row.attributes or {}).get("osm_tags", {}),
        )
        row.confidence = building_confidence(
            map_model,
            claims=related,
            conflicts=conflicts_by_building.get(row.id, 0),
        )
        applied_count += 1
    session.flush()
    return {"building_count": applied_count}


def build_research_report_from_row(
    report: dict[str, Any], location_name: str | None = None
) -> dict[str, Any]:
    payload = dict(report)
    if location_name:
        payload["location_name"] = location_name
    return payload


def set_building_documents(
    session: Session, building_id: str, documents: list[dict[str, Any]]
) -> None:
    row = session.get(Building, building_id)
    if row is not None:
        row.architectural_documents = documents
        session.flush()
