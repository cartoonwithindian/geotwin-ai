"""End-to-end LangGraph orchestration with fake agents (no network)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from agents.architecture_agent import ArchitectureResult
from agents.export_agent import ExportAgent
from agents.geometry_agent import GeometryAgent
from agents.geospatial_agent import ResolutionResult
from agents.interior_agent import InteriorAgent
from agents.orchestrator import ResearchOrchestrator
from agents.research_agent import ResearchResult
from agents.validation_agent import ValidationAgent
from core.contracts import validate_contract
from core.domain import (
    Claim,
    GeoPoint,
    GeospatialResult,
    MapBuilding,
    ResearchBundle,
    ResolvedLocation,
    SourceRecord,
)
from core.errors import SourceUnavailableError
from database.models import Building, ProgressEvent, Project, ResearchReport
from database.session import session_scope
from tests.helpers import FOOTPRINT, ORIGIN_LAT, ORIGIN_LON, create_project_record


class FakeGeospatial:
    async def resolve(self, query, *, latitude=None, longitude=None):
        location = ResolvedLocation(
            name="Test University",
            display_name="Test University, London",
            latitude=ORIGIN_LAT,
            longitude=ORIGIN_LON,
            bbox=[-0.121, 51.499, -0.119, 51.501],
            address={"city": "London"},
            matched_query=query,
            confidence=0.9,
        )
        source = SourceRecord(
            kind="nominatim",
            url="https://nominatim.openstreetmap.org/search?q=test",
            title="Nominatim result",
            reliability=0.7,
            attribution="© OpenStreetMap contributors",
        )
        return ResolutionResult(location=location, source=source, quality=0.9)

    async def collect(self, location):
        building = MapBuilding(
            osm_type="way",
            osm_id=1,
            osm_ref="way/1",
            name="Main Hall",
            building_type="university",
            footprint=FOOTPRINT,
            centroid=GeoPoint(latitude=ORIGIN_LAT, longitude=ORIGIN_LON),
            floors=4,
            height_meters=None,
            address={"city": "London"},
            tags={"building": "university", "building:levels": "4"},
        )
        source = SourceRecord(
            kind="osm",
            url="https://www.openstreetmap.org/way/1",
            title="OpenStreetMap building",
            reliability=0.72,
            attribution="© OpenStreetMap contributors",
        )
        return GeospatialResult(buildings=[building], roads=[]), source


class FakeResearch:
    def __init__(self, *, conflicting_name: bool = False) -> None:
        self.conflicting_name = conflicting_name

    async def research(self, location, location_id, buildings):
        source = SourceRecord(
            kind="official_website",
            url="https://example.test/official",
            title="Official site",
            reliability=0.8,
        )
        claims = [
            Claim(
                subject_type="building",
                subject_id=buildings[0].building_id,
                field="height_meters",
                value=22.0,
                status="estimated",
                confidence=0.7,
                source_ids=[source.source_id],
            )
        ]
        if self.conflicting_name:
            claims.append(
                Claim(
                    subject_type="building",
                    subject_id=buildings[0].building_id,
                    field="name",
                    value="Old Hall",
                    status="estimated",
                    confidence=0.6,
                    source_ids=[source.source_id],
                )
            )
        return ResearchResult(bundle=ResearchBundle(sources=[source], claims=claims))


class FakeVideo:
    async def research(self, location, location_id):
        return ResearchBundle()


class FakeImage:
    async def research(self, location, project_id):
        return ResearchBundle()


class FakeArchitecture:
    async def process_documents(self, project_id, documents, buildings):
        return ArchitectureResult()


class FailingGeospatial:
    async def resolve(self, query, *, latitude=None, longitude=None):
        raise SourceUnavailableError("geocoder unavailable")

    async def collect(self, location):
        raise AssertionError("collect must not run after a failed resolution")


def _suite(settings, *, research=None, geospatial=None):
    return SimpleNamespace(
        geospatial=geospatial or FakeGeospatial(),
        research=research or FakeResearch(),
        video=FakeVideo(),
        image=FakeImage(),
        architecture=FakeArchitecture(),
        interior=InteriorAgent(),
        validation=ValidationAgent(),
        geometry=GeometryAgent(settings),
        export=ExportAgent(settings),
    )


@asynccontextmanager
async def _factory(suite):
    yield suite


def _run(project_id, settings, suite, events):
    async def broadcast(project_id: str, payload: dict) -> None:
        events.append(payload)

    orchestrator = ResearchOrchestrator(
        settings=settings,
        broadcast=broadcast,
        suite_factory=lambda: _factory(suite),
    )
    return orchestrator.run(project_id)


@pytest.mark.asyncio
async def test_full_pipeline_persists_contract_report_and_progress(settings):
    project_id = create_project_record()
    events: list[dict] = []
    report = await _run(project_id, settings, _suite(settings), events)

    assert report is not None
    validate_contract("research", report)
    assert report["stats"]["building_count"] == 1
    assert report["stats"]["conflict_count"] == 0
    assert report["location_id"]

    with session_scope() as session:
        project = session.get(Project, project_id)
        assert project is not None
        assert project.status == "researched"
        assert project.stage == "completed"
        assert project.research_progress == 100
        assert project.error is None

        building = session.scalar(select(Building).where(Building.project_id == project_id))
        assert building is not None
        assert building.floors == 4
        assert building.height_meters == pytest.approx(22.0)
        assert building.height_information["status"] == "estimated"
        assert building.height_information["verified"] is False

        report_row = session.scalar(
            select(ResearchReport).where(ResearchReport.project_id == project_id)
        )
        assert report_row is not None
        assert report_row.report_json["project_id"] == project_id

        persisted = list(
            session.scalars(
                select(ProgressEvent)
                .where(ProgressEvent.project_id == project_id)
                .order_by(ProgressEvent.id)
            )
        )
        assert persisted[-1].type == "research_completed"
        assert persisted[-1].stage == "completed"
        assert persisted[-1].progress == 100
        assert [event.id for event in persisted] == [event["seq"] for event in events]
        assert all(
            earlier["progress"] <= later["progress"]
            for earlier, later in zip(events, events[1:], strict=False)
        )

    geojson = settings.projects_dir / project_id / "geojson" / "location.geojson"
    assert geojson.is_file()
    assert report["claims"]
    height_claims = [claim for claim in report["claims"] if claim["field"] == "height_meters"]
    assert height_claims and all(claim["status"] == "estimated" for claim in height_claims)


@pytest.mark.asyncio
async def test_conflicting_name_is_null_in_the_building_record(settings):
    project_id = create_project_record()
    events: list[dict] = []
    report = await _run(
        project_id,
        settings,
        _suite(settings, research=FakeResearch(conflicting_name=True)),
        events,
    )

    assert report is not None
    assert report["stats"]["conflict_count"] == 1
    conflict = report["conflicts"][0]
    assert conflict["field"] == "name"
    assert conflict["resolution"] == "unresolved"

    with session_scope() as session:
        building = session.scalar(select(Building).where(Building.project_id == project_id))
        assert building is not None
        assert building.name is None
        conflicting = [
            claim
            for claim in (building.provenance or {}).get("claims", [])
            if claim["field"] == "name"
        ]
        assert conflicting
        assert all(claim["status"] == "conflicting" for claim in conflicting)


@pytest.mark.asyncio
async def test_critical_failure_marks_project_failed_and_emits_event(settings):
    project_id = create_project_record()
    events: list[dict] = []
    suite = _suite(settings, geospatial=FailingGeospatial())

    with pytest.raises(SourceUnavailableError):
        await _run(project_id, settings, suite, events)

    with session_scope() as session:
        project = session.get(Project, project_id)
        assert project is not None
        assert project.status == "failed"
        assert project.stage == "failed"
        assert "geocoder unavailable" in (project.error or "")
        persisted = list(
            session.scalars(
                select(ProgressEvent)
                .where(ProgressEvent.project_id == project_id)
                .order_by(ProgressEvent.id)
            )
        )
        assert persisted[-1].type == "research_failed"
        assert persisted[-1].stage == "failed"
        assert persisted[-1].progress == 100

    assert events[-1]["type"] == "research_failed"
