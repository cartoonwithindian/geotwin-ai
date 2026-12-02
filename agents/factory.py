"""Build the live agent suite against a single hardened HTTP client.

The factory is the only place where source adapters and agents are wired
together. Tests inject a fake suite instead of touching this module, so no test
depends on public network access.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from agents.architecture_agent import ArchitectureAgent
from agents.export_agent import ExportAgent
from agents.geometry_agent import GeometryAgent
from agents.geospatial_agent import GeospatialAgent
from agents.image_agent import ImageAgent
from agents.interior_agent import InteriorAgent
from agents.research_agent import ResearchAgent
from agents.validation_agent import ValidationAgent
from agents.video_agent import VideoAgent
from core.config import Settings
from sources.google import GoogleGeocoderClient, GooglePlacesClient
from sources.http import SafeHttpClient
from sources.mediawiki import CommonsClient, WikidataClient, WikipediaClient
from sources.nominatim import NominatimClient
from sources.overpass import OverpassClient
from sources.web import OfficialWebsiteResearcher
from sources.youtube import YouTubeClient


@dataclass
class AgentSuite:
    """Concrete agents used by one research run."""

    geospatial: GeospatialAgent
    research: ResearchAgent
    video: VideoAgent
    image: ImageAgent
    architecture: ArchitectureAgent
    interior: InteriorAgent
    validation: ValidationAgent
    geometry: GeometryAgent
    export: ExportAgent


@asynccontextmanager
async def live_agent_suite(settings: Settings) -> AsyncIterator[AgentSuite]:
    """Create agents sharing one client with rate limits, SSRF and robots checks."""
    async with SafeHttpClient(settings) as http:
        nominatim = NominatimClient(settings, http)
        overpass = OverpassClient(settings, http)
        wikipedia = WikipediaClient(settings, http)
        wikidata = WikidataClient(settings, http)
        commons = CommonsClient(settings, http)
        web = OfficialWebsiteResearcher(settings, http)
        youtube = YouTubeClient(settings, http)
        google_places = GooglePlacesClient(settings, http)
        google_geocoder = GoogleGeocoderClient(settings, http)
        yield AgentSuite(
            geospatial=GeospatialAgent(
                settings,
                nominatim,
                overpass,
                google_geocoder=google_geocoder,
            ),
            research=ResearchAgent(
                settings,
                wikipedia,
                wikidata,
                web,
                google_places=google_places,
                commons=commons,
            ),
            video=VideoAgent(settings, youtube),
            image=ImageAgent(settings, commons, http),
            architecture=ArchitectureAgent(settings),
            interior=InteriorAgent(),
            validation=ValidationAgent(),
            geometry=GeometryAgent(settings),
            export=ExportAgent(settings),
        )
