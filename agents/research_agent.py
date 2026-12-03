"""Public-web research: Wikipedia, Wikidata, official sites and optional Places.

The agent records claims and sources; validation decides conflicts and final
status. It never writes a missing value to make a building look complete.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from core.confidence import claim_confidence
from core.config import Settings
from core.domain import (
    BuildingRef,
    Claim,
    ResearchBundle,
    ResolvedLocation,
    SourceRecord,
    SubjectType,
)
from core.errors import SourceUnavailableError
from core.geo import haversine_m
from core.provenance import reliability_for
from sources.google import GooglePlacesClient
from sources.mediawiki import CommonsClient, WikidataClient, WikipediaClient
from sources.web import OfficialWebsiteResearcher

logger = logging.getLogger(__name__)


@dataclass
class ResearchResult:
    bundle: ResearchBundle
    website: str | None = None
    wikipedia_title: str | None = None
    wikidata_id: str | None = None
    warnings: list[str] = field(default_factory=list)


class ResearchAgent:
    name = "research"

    def __init__(
        self,
        settings: Settings,
        wikipedia: WikipediaClient,
        wikidata: WikidataClient,
        web: OfficialWebsiteResearcher,
        google_places: GooglePlacesClient | None = None,
        commons: CommonsClient | None = None,
    ) -> None:
        self.settings = settings
        self.wikipedia = wikipedia
        self.wikidata = wikidata
        self.web = web
        self.google_places = google_places
        self.commons = commons

    async def research(
        self,
        location: ResolvedLocation,
        location_id: str,
        buildings: list[BuildingRef],
    ) -> ResearchResult:
        bundle = ResearchBundle()
        sources_by_url: dict[str, SourceRecord] = {}

        def add_source(source: SourceRecord) -> SourceRecord:
            existing = sources_by_url.get(source.url)
            if existing is not None:
                return existing
            sources_by_url[source.url] = source
            bundle.sources.append(source)
            return source

        preferred_title = location.wikipedia
        wikipedia_title: str | None = None
        wikidata_id = location.wikidata
        website = location.website
        wiki_page = None

        try:
            wikipedia_title = await self.wikipedia.find_title(
                location.name,
                location.latitude,
                location.longitude,
                preferred_title=preferred_title,
            )
            if wikipedia_title:
                wiki_page = await self.wikipedia.get_page_facts(wikipedia_title)
                if wiki_page:
                    wikipedia_title = wiki_page.title
                    wikidata_id = wikidata_id or wiki_page.wikibase_item
                    source = add_source(
                        SourceRecord(
                            kind="wikipedia",
                            url=wiki_page.url,
                            title=f"Wikipedia: {wiki_page.title}"[:500],
                            publisher="Wikipedia",
                            license="CC-BY-SA-4.0",
                            attribution="Wikipedia contributors, CC BY-SA 4.0",
                            reliability=reliability_for("wikipedia"),
                            metadata={
                                "page_id": wiki_page.page_id,
                                "revision_id": wiki_page.revision_id,
                                "wikibase_item": wiki_page.wikibase_item,
                            },
                        )
                    )
                    bundle.warnings.extend(wiki_page.warnings)
                    subject, subject_id, attached = self._subject_for(
                        location,
                        location_id,
                        buildings,
                        page_title=wiki_page.title,
                        wikidata=wiki_page.wikibase_item,
                        wikipedia=wiki_page.title,
                    )
                    for field_name, value in wiki_page.facts.items():
                        if field_name == "website":
                            website = website or value
                            continue
                        claim = self._build_claim(
                            source=source,
                            subject=subject,
                            subject_id=subject_id,
                            field_name=field_name,
                            value=value,
                            snippet=f"Wikipedia infobox parameter for {field_name}",
                        )
                        bundle.claims.append(claim)
                    if not attached and any(
                        field in wiki_page.facts for field in ("height_meters", "floors")
                    ):
                        bundle.warnings.append(
                            "Wikipedia height/floor facts are article-level and were not "
                            "attached to a specific building; they are not used for extrusion."
                        )
                else:
                    bundle.warnings.append("Wikipedia page could not be parsed.")
            else:
                bundle.warnings.append("No relevant Wikipedia article was found.")
        except SourceUnavailableError as exc:
            bundle.warnings.append(exc.message)
        except Exception as exc:  # defensive: one source must not abort research
            logger.exception("Wikipedia research failed")
            bundle.warnings.append(f"Wikipedia research failed: {exc}")

        # Wikidata: building tag > page item > location item.
        wikidata_targets: list[tuple[str, Any, Any]] = []
        for building in buildings:
            qid = building.tags.get("wikidata")
            if qid:
                wikidata_targets.append((qid, "building", building.building_id))
        if wiki_page and wiki_page.wikibase_item:
            subject, subject_id, attached = self._subject_for(
                location, location_id, buildings, wikidata=wiki_page.wikibase_item
            )
            wikidata_targets.append((wiki_page.wikibase_item, subject, subject_id))
        if location.wikidata and not any(item[0] == location.wikidata for item in wikidata_targets):
            wikidata_targets.append((location.wikidata, "location", location_id))

        seen_qids: set[str] = set()
        for qid, subject, subject_id in wikidata_targets:
            if qid in seen_qids:
                continue
            seen_qids.add(qid)
            try:
                facts = await self.wikidata.get_facts(qid)
            except SourceUnavailableError as exc:
                bundle.warnings.append(exc.message)
                continue
            except Exception as exc:
                logger.exception("Wikidata research failed")
                bundle.warnings.append(f"Wikidata research failed: {exc}")
                continue
            if facts is None:
                continue
            source = add_source(
                SourceRecord(
                    kind="wikidata",
                    url=facts.url,
                    title=f"Wikidata: {facts.label or facts.entity_id}",
                    publisher="Wikidata",
                    license="CC0-1.0",
                    attribution="Wikidata contributors, CC0 1.0",
                    reliability=reliability_for("wikidata"),
                    metadata={
                        "entity_id": facts.entity_id,
                        "reference_urls": facts.reference_urls[:20],
                    },
                )
            )
            bundle.warnings.extend(facts.warnings)
            for field_name, value in facts.facts.items():
                if field_name == "website":
                    website = website or value
                if field_name in {"height_meters", "floors"} and subject == "location":
                    bundle.warnings.append(
                        f"Wikidata {field_name} is entity-level and is not attached to a "
                        "specific building; it is not used for extrusion."
                    )
                claim = self._build_claim(
                    source=source,
                    subject=subject,
                    subject_id=subject_id,
                    field_name=field_name,
                    value=value,
                    snippet=f"Wikidata property for {field_name}",
                )
                bundle.claims.append(claim)

        if self.google_places and self.google_places.configured:
            try:
                places = await self.google_places.nearby(
                    location.latitude,
                    location.longitude,
                    radius_m=min(500, self.settings.research_radius_m),
                    max_results=8,
                )
                for place in places:
                    self._consume_place(place, location, location_id, buildings, bundle, add_source)
            except SourceUnavailableError as exc:
                bundle.warnings.append(exc.message)
            except Exception as exc:
                logger.exception("Google Places research failed")
                bundle.warnings.append(f"Google Places research failed: {exc}")

        if website:
            try:
                web_result = await self.web.research(website, location.name)
                bundle.warnings.extend(web_result.warnings)
                for page in web_result.pages:
                    source = add_source(
                        SourceRecord(
                            kind="official_website",
                            url=page.url,
                            title=page.title[:500],
                            publisher=urlsplit(page.url).netloc,
                            license=None,
                            attribution=f"Official website: {urlsplit(page.url).netloc}",
                            reliability=reliability_for("official_website"),
                            metadata={"description": page.description},
                        )
                    )
                    subject, subject_id, attached = self._subject_for(
                        location, location_id, buildings, page_title=page.title
                    )
                    for fact in page.facts:
                        claim = self._build_claim(
                            source=source,
                            subject=subject,
                            subject_id=subject_id,
                            field_name=fact["field"],
                            value=fact["value"],
                            snippet=fact.get("snippet"),
                            confidence_override=min(0.72, fact.get("confidence", 0.5) + 0.1),
                        )
                        bundle.claims.append(claim)

            except SourceUnavailableError as exc:
                bundle.warnings.append(exc.message)
            except Exception as exc:
                logger.exception("Official website research failed")
                bundle.warnings.append(f"Official website research failed: {exc}")
        else:
            bundle.warnings.append(
                "No official website was linked by the geocoder/Wikidata; website research skipped."
            )

        return ResearchResult(
            bundle=bundle,
            website=website,
            wikipedia_title=wikipedia_title,
            wikidata_id=wikidata_id,
            warnings=bundle.warnings,
        )

    def _consume_place(
        self,
        place: dict[str, Any],
        location: ResolvedLocation,
        location_id: str,
        buildings: list[BuildingRef],
        bundle: ResearchBundle,
        add_source,
    ) -> None:
        display = place.get("displayName") or {}
        name = display.get("text") if isinstance(display, dict) else None
        if not name:
            return
        location_point = place.get("location") or {}
        try:
            lat = float(location_point.get("latitude"))
            lon = float(location_point.get("longitude"))
        except (TypeError, ValueError):
            return
        matched_building = None
        for building in buildings:
            if building.latitude is None or building.longitude is None:
                continue
            distance = haversine_m(lat, lon, building.latitude, building.longitude)
            if distance <= 80 and (
                _norm(building.name or "") == _norm(name)
                or _token_overlap(building.name or "", name) >= 1
            ):
                matched_building = building
                break
        subject = "building" if matched_building else "location"
        subject_id = matched_building.building_id if matched_building else location_id
        if not matched_building and _token_overlap(location.name, name) == 0:
            return
        url = place.get("googleMapsUri") or "https://maps.google.com/"
        source = add_source(
            SourceRecord(
                kind="google_places",
                url=url,
                title=f"Google Places: {name}"[:500],
                publisher="Google",
                license="Google Maps Platform Terms of Service",
                attribution="Place data by Google",
                reliability=reliability_for("google_places"),
                metadata={
                    "place_id": place.get("id"),
                    "types": place.get("types") or [],
                    "rating": place.get("rating"),
                    "user_rating_count": place.get("userRatingCount"),
                    "coordinates": {"latitude": lat, "longitude": lon},
                },
            )
        )
        bundle.claims.append(
            self._build_claim(
                source=source,
                subject=subject,
                subject_id=subject_id,
                field_name="name",
                value=name,
                snippet="Google Places display name",
            )
        )
        address = place.get("formattedAddress")
        if address:
            bundle.claims.append(
                self._build_claim(
                    source=source,
                    subject=subject,
                    subject_id=subject_id,
                    field_name="address",
                    value={"formatted": address},
                    snippet="Google Places formatted address",
                )
            )

    def _subject_for(
        self,
        location: ResolvedLocation,
        location_id: str,
        buildings: list[BuildingRef],
        *,
        page_title: str | None = None,
        wikidata: str | None = None,
        wikipedia: str | None = None,
        name: str | None = None,
    ) -> tuple[SubjectType, str, bool]:
        if wikidata:
            for building in buildings:
                if building.tags.get("wikidata") == wikidata:
                    return "building", building.building_id, True
        if wikipedia:
            for building in buildings:
                tag = building.tags.get("wikipedia", "")
                if tag and (_norm(tag) == _norm(wikipedia) or tag.endswith(":" + wikipedia)):
                    return "building", building.building_id, True
        target = _norm(name or page_title or "")
        if target:
            exact = [b for b in buildings if _norm(b.name or "") == target]
            if len(exact) == 1:
                return "building", exact[0].building_id, True
        return "location", location_id, False

    def _build_claim(
        self,
        *,
        source: SourceRecord,
        subject: SubjectType,
        subject_id: str,
        field_name: str,
        value: Any,
        snippet: str | None,
        confidence_override: float | None = None,
    ) -> Claim:
        confidence = (
            claim_confidence([source]) if confidence_override is None else confidence_override
        )
        return Claim(
            subject_type=subject,
            subject_id=subject_id,
            field=field_name,
            value=value,
            status="estimated",
            confidence=round(min(0.85, confidence), 4),
            source_ids=[source.source_id],
            snippet=snippet[:1000] if snippet else None,
        )

    def _add_location_claim(
        self,
        bundle: ResearchBundle,
        location_id: str,
        field_name: str,
        value: Any,
        source: SourceRecord,
        snippet: str | None,
    ) -> None:
        bundle.claims.append(
            self._build_claim(
                source=source,
                subject="location",
                subject_id=location_id,
                field_name=field_name,
                value=value,
                snippet=snippet,
            )
        )


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _token_overlap(left: str, right: str) -> int:
    stop = {"the", "of", "and", "at", "in", "a", "an", "university", "college", "campus"}
    left_tokens = {token for token in _norm(left).split() if len(token) > 2 and token not in stop}
    right_tokens = {token for token in _norm(right).split() if len(token) > 2 and token not in stop}
    return len(left_tokens & right_tokens)
