"""Research-agent claim attachment without network access."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agents.research_agent import ResearchAgent
from core.domain import BuildingRef, ResolvedLocation
from sources.mediawiki import WikidataFacts


class _Wikipedia:
    async def find_title(self, *args, **kwargs):
        return None


class _Wikidata:
    async def get_facts(self, qid: str):
        assert qid == "Q123"
        return WikidataFacts(
            entity_id=qid,
            url=f"https://www.wikidata.org/wiki/{qid}",
            label="Qutb Minar",
            facts={"height_meters": 72.5},
        )


@pytest.mark.asyncio
async def test_wikidata_claim_uses_building_id(settings):
    location = ResolvedLocation(
        name="Qutb Minar",
        display_name="Qutb Minar, Delhi",
        latitude=28.5244,
        longitude=77.1854,
    )
    building = BuildingRef(
        building_id="building-1",
        osm_ref="way/369140381",
        name="Qutb Minar",
        tags={"wikidata": "Q123"},
    )
    agent = ResearchAgent(
        settings,
        _Wikipedia(),
        _Wikidata(),
        SimpleNamespace(research=None),
    )

    result = await agent.research(location, "location-1", [building])

    claims = [claim for claim in result.bundle.claims if claim.field == "height_meters"]
    assert claims
    assert claims[0].subject_type == "building"
    assert claims[0].subject_id == "building-1"
    assert claims[0].value == 72.5
