"""LangGraph research pipeline with durable progress and provenance.

The graph is intentionally linear: location resolution must precede geospatial
collection, which in turn creates the building IDs that web/video/document
research can attach claims to. Optional sources are best-effort; a failure is
recorded and the run continues with explicit warnings. Only location resolution
and report persistence are critical.

Every node persists its result before the progress event is broadcast, so a
reconnecting client never sees progress that has not been stored.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from agents.factory import AgentSuite, live_agent_suite
from agents.reporter import ProgressReporter
from core.confidence import location_confidence
from core.domain import (
    BuildingRef,
    Claim,
    GeospatialResult,
    ResearchBundle,
    ResolvedLocation,
    ValidationOutcome,
)
from core.errors import GeoTwinError, NotFoundError
from database.models import ArchitecturalDocument, Building, Location, Project
from database.repository import (
    building_contract,
    get_project_or_404,
    persist_geospatial,
    save_full_research,
    upsert_location,
)
from database.session import session_scope

logger = logging.getLogger(__name__)

Broadcast = Callable[[str, dict[str, Any]], Awaitable[None]]


class ResearchState(TypedDict, total=False):
    project_id: str
    query: str
    seed_latitude: float | None
    seed_longitude: float | None
    location: ResolvedLocation
    location_id: str
    resolution_quality: float
    geospatial: GeospatialResult
    buildings: list[BuildingRef]
    bundle: ResearchBundle
    validation: ValidationOutcome
    documents_processed: int
    warnings: list[str]


class ResearchOrchestrator:
    """Coordinate agents, persistence and progress for one research run."""

    def __init__(
        self,
        *,
        broadcast: Broadcast | None = None,
        suite_factory: Callable[[], AbstractAsyncContextManager[AgentSuite]] | None = None,
        settings: Any | None = None,
    ) -> None:
        if settings is None:
            from core.config import get_settings

            settings = get_settings()
        self.settings = settings
        self._broadcast = broadcast or _noop_broadcast
        self._suite_factory = suite_factory or (lambda: live_agent_suite(self.settings))

    async def run(self, project_id: str) -> dict[str, Any] | None:
        """Run the full pipeline. Returns the persisted research report.

        Critical failures mark the project ``failed`` and re-raise. The API
        starts this as a background task and reports the error through the
        WebSocket/status endpoint instead of an HTTP response.
        """
        project = await asyncio.to_thread(_load_project, project_id)
        if project is None:
            raise NotFoundError(f"Project {project_id!r} was not found.")
        reporter = ProgressReporter(project_id, self._broadcast)
        await asyncio.to_thread(_mark_running, project_id)
        await reporter.emit(
            "research_started",
            "queued",
            0,
            "Research run queued.",
            project_status="researching",
        )

        state: ResearchState = {
            "project_id": project_id,
            "query": project["query"],
            "seed_latitude": project["seed_latitude"],
            "seed_longitude": project["seed_longitude"],
            "warnings": [],
        }
        try:
            async with self._suite_factory() as suite:
                graph = self._build_graph(suite, reporter)
                final_state = await graph.ainvoke(state)
            report = await asyncio.to_thread(_finalize, project_id)
            validation = final_state.get("validation")
            await reporter.emit(
                "research_completed",
                "completed",
                100,
                "Research completed and validated.",
                data={
                    "stats": report.get("stats", {}) if report else {},
                    "warnings": len(final_state.get("warnings", [])),
                    "confidence": round(float(validation.confidence), 4) if validation else 0.0,
                },
                project_status="researched" if _has_buildings(report) else "partial",
            )
            return report
        except asyncio.CancelledError:
            await self._mark_failed(reporter, "Research run was cancelled.")
            raise
        except Exception as exc:
            logger.exception("Research failed for project %s", project_id)
            await self._mark_failed(reporter, _error_message(exc))
            raise

    # ------------------------------------------------------------------ graph
    def _build_graph(self, suite: AgentSuite, reporter: ProgressReporter):
        builder = StateGraph(ResearchState)

        async def resolve_location(state: ResearchState) -> dict[str, Any]:
            return await self._resolve_location(state, suite, reporter)

        async def geospatial(state: ResearchState) -> dict[str, Any]:
            return await self._geospatial(state, suite, reporter)

        async def web_research(state: ResearchState) -> dict[str, Any]:
            return await self._web_research(state, suite, reporter)

        async def video(state: ResearchState) -> dict[str, Any]:
            return await self._video(state, suite, reporter)

        async def images(state: ResearchState) -> dict[str, Any]:
            return await self._images(state, suite, reporter)

        async def documents(state: ResearchState) -> dict[str, Any]:
            return await self._documents(state, suite, reporter)

        async def validation(state: ResearchState) -> dict[str, Any]:
            return await self._validation(state, suite, reporter)

        async def geometry(state: ResearchState) -> dict[str, Any]:
            return await self._geometry(state, suite, reporter)

        builder.add_node("resolve_location", resolve_location)
        builder.add_node("geospatial", geospatial)
        builder.add_node("web_research", web_research)
        builder.add_node("video", video)
        builder.add_node("images", images)
        builder.add_node("documents", documents)
        builder.add_node("validation", validation)
        builder.add_node("geometry", geometry)

        builder.add_edge(START, "resolve_location")
        builder.add_edge("resolve_location", "geospatial")
        builder.add_edge("geospatial", "web_research")
        builder.add_edge("web_research", "video")
        builder.add_edge("video", "images")
        builder.add_edge("images", "documents")
        builder.add_edge("documents", "validation")
        builder.add_edge("validation", "geometry")
        builder.add_edge("geometry", END)
        return builder.compile()

    # ------------------------------------------------------------------ nodes
    async def _resolve_location(
        self, state: ResearchState, suite: AgentSuite, reporter: ProgressReporter
    ) -> dict[str, Any]:
        project_id = state["project_id"]
        warnings = list(state.get("warnings", []))
        await reporter.emit(
            "location_started",
            "location",
            2,
            "Resolving the location with the geocoder.",
        )
        result = await suite.geospatial.resolve(
            state["query"],
            latitude=state.get("seed_latitude"),
            longitude=state.get("seed_longitude"),
        )
        warnings.extend(result.warnings)
        attributions = (
            [result.source.attribution] if result.source and result.source.attribution else []
        )
        confidence = location_confidence(result.quality, 1 if result.source is not None else 0)

        def persist() -> str:
            with session_scope() as session:
                project = get_project_or_404(session, project_id)
                row = upsert_location(
                    session,
                    project,
                    result.location,
                    confidence=confidence,
                    attributions=attributions,
                )
                return row.id

        location_id = await asyncio.to_thread(persist)
        bundle = ResearchBundle(
            sources=[result.source] if result.source else [],
            warnings=list(result.warnings),
        )
        await reporter.emit(
            "location_resolved",
            "location",
            10,
            f"Resolved location: {result.location.display_name[:180]}",
            data={
                "location_id": location_id,
                "name": result.location.name,
                "latitude": result.location.latitude,
                "longitude": result.location.longitude,
                "confidence": confidence,
                "warnings": result.warnings[:10],
            },
            project_status="researching",
        )
        return {
            "location": result.location,
            "location_id": location_id,
            "resolution_quality": result.quality,
            "bundle": bundle,
            "warnings": warnings,
        }

    async def _geospatial(
        self, state: ResearchState, suite: AgentSuite, reporter: ProgressReporter
    ) -> dict[str, Any]:
        project_id = state["project_id"]
        location = state["location"]
        bundle = state.get("bundle") or ResearchBundle()
        warnings = list(state.get("warnings", []))
        try:
            result, source = await suite.geospatial.collect(location)
        except Exception as exc:
            logger.warning("Geospatial collection failed: %s", exc)
            warnings.append(f"Geospatial collection failed: {_error_message(exc)}")
            await reporter.emit(
                "geospatial_failed",
                "geospatial",
                25,
                "OpenStreetMap collection failed; continuing with other sources.",
                data={"error": _error_message(exc)},
            )
            return {
                "geospatial": GeospatialResult(),
                "buildings": [],
                "warnings": warnings,
                "bundle": bundle,
            }

        def persist() -> tuple[list[BuildingRef], list[Claim], list[Any]]:
            with session_scope() as session:
                project = get_project_or_404(session, project_id)
                location_row = session.scalar(
                    select(Location).where(Location.project_id == project_id)
                )
                if location_row is None:
                    raise NotFoundError("Resolved location row is missing.")
                rows, claims, sources = persist_geospatial(
                    session, project, location_row, result, source
                )
                return (
                    [
                        BuildingRef(
                            building_id=row.id,
                            osm_ref=row.osm_ref,
                            name=row.name,
                            floors=row.floors,
                            height_meters=row.height_meters,
                            latitude=row.latitude,
                            longitude=row.longitude,
                            has_footprint=row.footprint is not None,
                            tags=(row.attributes or {}).get("osm_tags", {}),
                        )
                        for row in rows
                    ],
                    claims,
                    sources,
                )

        try:
            refs, claims, sources = await asyncio.to_thread(persist)
            bundle.claims.extend(claims)
            bundle.sources.extend(sources)
            bundle.warnings.extend(result.warnings)
        except Exception as exc:
            logger.exception("Failed to persist geospatial results")
            warnings.append(f"Building persistence failed: {_error_message(exc)}")
            await reporter.emit(
                "geospatial_failed",
                "geospatial",
                25,
                "Building footprints could not be stored.",
                data={"error": _error_message(exc)},
            )
            return {
                "geospatial": GeospatialResult(),
                "buildings": [],
                "warnings": warnings,
                "bundle": bundle,
            }

        warnings.extend(result.warnings)
        await reporter.emit(
            "buildings_identified",
            "geospatial",
            25,
            f"Collected {len(refs)} building footprints and {len(result.roads)} roads "
            "from OpenStreetMap.",
            data={
                "building_count": len(refs),
                "road_count": len(result.roads),
                "truncated": result.truncated,
                "warnings": result.warnings[:10],
            },
        )
        return {
            "geospatial": result,
            "buildings": refs,
            "bundle": bundle,
            "warnings": warnings,
        }

    async def _web_research(
        self, state: ResearchState, suite: AgentSuite, reporter: ProgressReporter
    ) -> dict[str, Any]:
        location = state["location"]
        location_id = state["location_id"]
        bundle = state.get("bundle") or ResearchBundle()
        warnings = list(state.get("warnings", []))
        refs = state.get("buildings", [])
        try:
            result = await suite.research.research(location, location_id, refs)
            bundle = bundle.merge(result.bundle)
            warnings.extend(result.bundle.warnings)
        except Exception as exc:
            logger.exception("Web research failed")
            warnings.append(f"Web research failed: {_error_message(exc)}")
            await reporter.emit(
                "web_research_failed",
                "web_research",
                55,
                "Public web research failed; continuing with mapped data.",
                data={"error": _error_message(exc)},
            )
            return {"bundle": bundle, "warnings": warnings}
        await reporter.emit(
            "web_research_completed",
            "web_research",
            55,
            f"Web research added {len(result.bundle.claims)} claims from "
            f"{len(result.bundle.sources)} sources.",
            data={
                "claim_count": len(result.bundle.claims),
                "source_count": len(result.bundle.sources),
                "warnings": result.bundle.warnings[:10],
            },
        )
        return {"bundle": bundle, "warnings": warnings}

    async def _video(
        self, state: ResearchState, suite: AgentSuite, reporter: ProgressReporter
    ) -> dict[str, Any]:
        location = state["location"]
        location_id = state["location_id"]
        bundle = state.get("bundle") or ResearchBundle()
        warnings = list(state.get("warnings", []))
        try:
            result = await suite.video.research(location, location_id)
            bundle = bundle.merge(result)
            warnings.extend(result.warnings)
            message = (
                f"Collected metadata for {len(result.videos)} permitted videos."
                if result.videos
                else "Video research completed without usable permitted metadata."
            )
        except Exception as exc:
            logger.warning("Video research failed: %s", exc)
            warnings.append(f"Video research failed: {_error_message(exc)}")
            message = "Video research failed; no video claims were added."
            result = ResearchBundle()
        await reporter.emit(
            "video_research_completed",
            "video",
            62,
            message,
            data={
                "video_count": len(result.videos),
                "warnings": result.warnings[:10],
            },
        )
        return {"bundle": bundle, "warnings": warnings}

    async def _images(
        self, state: ResearchState, suite: AgentSuite, reporter: ProgressReporter
    ) -> dict[str, Any]:
        project_id = state["project_id"]
        location = state["location"]
        bundle = state.get("bundle") or ResearchBundle()
        warnings = list(state.get("warnings", []))
        try:
            result = await suite.image.research(location, project_id)
            bundle = bundle.merge(result)
            warnings.extend(result.warnings)
            message = f"Processed {len(result.images)} licensed images (measurements only)."
        except Exception as exc:
            logger.warning("Image research failed: %s", exc)
            warnings.append(f"Image research failed: {_error_message(exc)}")
            result = ResearchBundle()
            message = "Image research failed; no image measurements were added."
        await reporter.emit(
            "images_processed",
            "images",
            70,
            message,
            data={"image_count": len(result.images)},
        )
        return {"bundle": bundle, "warnings": warnings}

    async def _documents(
        self, state: ResearchState, suite: AgentSuite, reporter: ProgressReporter
    ) -> dict[str, Any]:
        project_id = state["project_id"]
        bundle = state.get("bundle") or ResearchBundle()
        warnings = list(state.get("warnings", []))
        refs = state.get("buildings", [])
        documents = await asyncio.to_thread(_load_documents, project_id)
        if not documents:
            await reporter.emit(
                "documents_skipped",
                "documents",
                80,
                "No authorized documents were uploaded; documented facts were not added.",
                data={"document_count": 0},
            )
            return {"bundle": bundle, "warnings": warnings, "documents_processed": 0}

        result = await suite.architecture.process_documents(project_id, documents, refs)
        bundle = bundle.merge(result.bundle)
        warnings.extend(result.bundle.warnings)
        if result.updates:
            await asyncio.to_thread(
                _persist_document_updates,
                result.updates,
                result.building_documents,
                suite.interior,
            )
        processed = sum(1 for update in result.updates if update.status.startswith("processed"))
        refs = _apply_document_facts_to_refs(refs, result.bundle.claims)
        await reporter.emit(
            "documents_processed",
            "documents",
            80,
            f"Processed {processed} of {len(documents)} authorized documents.",
            data={
                "document_count": len(documents),
                "processed_count": processed,
                "claim_count": len(result.bundle.claims),
                "warnings": result.bundle.warnings[:10],
            },
        )
        return {
            "bundle": bundle,
            "warnings": warnings,
            "buildings": refs,
            "documents_processed": processed,
        }

    async def _validation(
        self, state: ResearchState, suite: AgentSuite, reporter: ProgressReporter
    ) -> dict[str, Any]:
        project_id = state["project_id"]
        location_id = state["location_id"]
        bundle = state.get("bundle") or ResearchBundle()
        refs = state.get("buildings", [])
        warnings = list(state.get("warnings", []))
        outcome = await asyncio.to_thread(
            suite.validation.validate,
            location_id=location_id,
            sources=bundle.sources,
            claims=bundle.claims,
            buildings=refs,
        )
        warnings.extend(outcome.warnings)

        def persist() -> dict[str, Any]:
            with session_scope() as session:
                project = get_project_or_404(session, project_id)
                location = session.scalar(select(Location).where(Location.project_id == project_id))
                if location is None:
                    raise NotFoundError("Resolved location row is missing.")
                return save_full_research(
                    session,
                    project,
                    location=location,
                    sources=bundle.sources,
                    claims=outcome.claims,
                    conflicts=outcome.conflicts,
                    missing=outcome.missing,
                    images=bundle.images,
                    videos=bundle.videos,
                    warnings=warnings,
                    report_confidence=outcome.confidence,
                    validation_summary=outcome.summary,
                    documents_processed=int(state.get("documents_processed", 0)),
                )

        report = await asyncio.to_thread(persist)
        await reporter.emit(
            "validation_completed",
            "validation",
            90,
            outcome.summary,
            data={
                "stats": report.get("stats", {}),
                "confidence": outcome.confidence,
                "warnings": outcome.warnings[:10],
            },
        )
        return {"validation": outcome, "warnings": warnings}

    async def _geometry(
        self, state: ResearchState, suite: AgentSuite, reporter: ProgressReporter
    ) -> dict[str, Any]:
        project_id = state["project_id"]
        warnings = list(state.get("warnings", []))
        try:
            location, buildings, documents = await asyncio.to_thread(
                _load_geometry_inputs, project_id
            )
            preparation = await suite.geometry.prepare(
                project_id=project_id,
                location=location,
                buildings=buildings,
                documents=documents,
            )
            warnings.extend(preparation.warnings)
            await reporter.emit(
                "geometry_prepared",
                "geometry",
                95,
                f"Prepared an ENU geometry specification and GeoJSON for "
                f"{preparation.building_count} buildings.",
                data={
                    "building_count": preparation.building_count,
                    "estimated_height_count": preparation.estimated_height_count,
                    "geojson_url": preparation.geojson_url,
                    "warnings": preparation.warnings[:10],
                },
            )
        except Exception as exc:
            logger.warning("Geometry preparation failed: %s", exc)
            warnings.append(f"Geometry preparation failed: {_error_message(exc)}")
            await reporter.emit(
                "geometry_failed",
                "geometry",
                95,
                "Geometry preparation failed; research results are still stored.",
                data={"error": _error_message(exc)},
            )
        return {"warnings": warnings}

    # --------------------------------------------------------------- lifecycle
    async def _mark_failed(self, reporter: ProgressReporter, message: str) -> None:
        try:
            await asyncio.to_thread(_set_failed, reporter.project_id, message)
        finally:
            await reporter.emit(
                "research_failed",
                "failed",
                100,
                message[:2000],
                data={"error": message[:2000]},
                project_status="failed",
            )


async def _noop_broadcast(project_id: str, payload: dict[str, Any]) -> None:
    return None


def _has_buildings(report: dict[str, Any] | None) -> bool:
    if not report:
        return False
    return int((report.get("stats") or {}).get("building_count", 0)) > 0


def _error_message(exc: BaseException) -> str:
    if isinstance(exc, GeoTwinError):
        return exc.message
    return str(exc)[:2000] or exc.__class__.__name__


def _load_project(project_id: str) -> dict[str, Any] | None:
    with session_scope() as session:
        project = session.get(Project, project_id)
        if project is None:
            return None
        return {
            "query": project.query,
            "seed_latitude": project.seed_latitude,
            "seed_longitude": project.seed_longitude,
            "status": project.status,
        }


def _mark_running(project_id: str) -> None:
    with session_scope() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise NotFoundError(f"Project {project_id!r} was not found.")
        project.status = "researching"
        project.stage = "queued"
        project.research_progress = 0
        project.error = None


def _set_failed(project_id: str, message: str) -> None:
    with session_scope() as session:
        project = session.get(Project, project_id)
        if project is None:
            return
        project.status = "failed"
        project.stage = "failed"
        project.error = message[:4000]


def _finalize(project_id: str) -> dict[str, Any]:
    from database.models import ResearchReport

    with session_scope() as session:
        project = get_project_or_404(session, project_id)
        row = session.scalar(select(ResearchReport).where(ResearchReport.project_id == project_id))
        if row is None or not row.report_json:
            raise NotFoundError("Research report was not persisted.")
        report = dict(row.report_json)
        project.status = "researched" if _has_buildings(report) else "partial"
        project.stage = "completed"
        project.research_progress = 100
        project.error = None
        return report


def _load_documents(project_id: str) -> list[ArchitecturalDocument]:
    """Load documents as detached rows for the extraction agent."""
    with session_scope() as session:
        rows = list(
            session.scalars(
                select(ArchitecturalDocument).where(ArchitecturalDocument.project_id == project_id)
            )
        )
        # Touch required scalar attributes while the session is open.
        for row in rows:
            _ = (
                row.id,
                row.filename,
                row.content_type,
                row.size_bytes,
                row.sha256,
                row.storage_path,
                row.page_count,
                row.building_id,
            )
        return rows


def _persist_document_updates(
    updates: list[Any],
    building_documents: dict[str, list[dict[str, Any]]],
    interior: Any,
) -> None:
    from core.time import utcnow

    document_to_building: dict[str, str] = {}
    for building_id, documents in building_documents.items():
        for document in documents:
            document_to_building[document.get("document_id", "")] = building_id

    with session_scope() as session:
        for update in updates:
            row = session.get(ArchitecturalDocument, update.document_id)
            if row is None:
                continue
            row.status = update.status
            row.page_count = update.page_count or row.page_count
            row.error = update.error
            row.processed_at = utcnow()
            linked_building = document_to_building.get(update.document_id)
            if linked_building:
                row.building_id = linked_building
            if update.facts is not None:
                facts_json = update.facts.model_dump(mode="json")
                facts_json["interior_spec"] = interior.build_spec(update.facts)
                row.extracted_json = facts_json
        for building_id, documents in building_documents.items():
            row = session.get(Building, building_id)
            if row is not None:
                row.architectural_documents = documents


def _apply_document_facts_to_refs(
    refs: list[BuildingRef], claims: list[Claim]
) -> list[BuildingRef]:
    """Use verified document claims for missing-field detection before validation."""
    by_building: dict[str, list[Claim]] = {}
    for claim in claims:
        if claim.subject_type != "building" or claim.value is None:
            continue
        by_building.setdefault(claim.subject_id, []).append(claim)
    updated: list[BuildingRef] = []
    for ref in refs:
        document_claims = by_building.get(ref.building_id, [])
        floors = _consistent_document_value(document_claims, "floors")
        height = _consistent_document_value(document_claims, "height_meters")
        updated.append(
            ref.model_copy(
                update={
                    "floors": int(floors) if floors is not None else ref.floors,
                    "height_meters": float(height) if height is not None else ref.height_meters,
                }
            )
        )
    return updated


def _consistent_document_value(claims: list[Claim], field: str) -> Any | None:
    values = {
        str(claim.value)
        for claim in claims
        if claim.field == field and claim.status == "verified" and claim.value is not None
    }
    if len(values) != 1:
        return None
    claim = next(c for c in claims if c.field == field and c.status == "verified")
    return claim.value


def _load_geometry_inputs(
    project_id: str,
) -> tuple[ResolvedLocation, list[dict[str, Any]], list[dict[str, Any]]]:
    with session_scope() as session:
        project = get_project_or_404(session, project_id)
        row = session.scalar(select(Location).where(Location.project_id == project_id))
        if row is None:
            raise NotFoundError("Resolved location row is missing.")
        location = ResolvedLocation(
            name=row.name,
            display_name=row.display_name,
            latitude=row.latitude,
            longitude=row.longitude,
            bbox=row.bbox,
            address=row.address or {},
            boundary=row.boundary,
            osm_type=row.osm_type,
            osm_id=row.osm_id,
            category=row.category,
            place_type=row.place_type,
            importance=row.importance,
            matched_query=row.query,
            confidence=row.confidence,
            roads=row.roads or [],
        )
        buildings = [
            building_contract(building)
            for building in session.scalars(
                select(Building).where(Building.project_id == project_id).order_by(Building.osm_ref)
            )
        ]
        documents = []
        for document in session.scalars(
            select(ArchitecturalDocument).where(
                ArchitecturalDocument.project_id == project_id,
                ArchitecturalDocument.building_id.is_not(None),
            )
        ):
            facts = document.extracted_json or {}
            if facts.get("interior_spec"):
                documents.append({"building_id": document.building_id, "facts": facts})
        _ = project
        return location, buildings, documents
