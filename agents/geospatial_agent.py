"""Location resolution and OpenStreetMap geospatial collection."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from core.config import Settings
from core.domain import GeospatialResult, MapBuilding, ResolvedLocation, SourceRecord
from core.errors import SourceUnavailableError
from core.geo import normalize_footprint
from core.text import clean_text
from sources.google import GoogleGeocoderClient
from sources.nominatim import NominatimClient
from sources.overpass import OverpassClient

logger = logging.getLogger(__name__)


@dataclass
class ResolutionResult:
    location: ResolvedLocation
    source: SourceRecord | None
    warnings: list[str] = field(default_factory=list)
    quality: float = 0.5


class GeospatialAgent:
    name = "geospatial"

    def __init__(
        self,
        settings: Settings,
        nominatim: NominatimClient,
        overpass: OverpassClient,
        google_geocoder: GoogleGeocoderClient | None = None,
    ) -> None:
        self.settings = settings
        self.nominatim = nominatim
        self.overpass = overpass
        self.google_geocoder = google_geocoder

    async def resolve(
        self,
        query: str,
        *,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> ResolutionResult:
        """Resolve a free-text location or confirm user-supplied coordinates."""
        warnings: list[str] = []
        if latitude is not None and longitude is not None:
            return await self._resolve_point(query, latitude, longitude, warnings)

        try:
            results = await self.nominatim.search(query, limit=5)
        except SourceUnavailableError as exc:
            warnings.append(exc.message)
            results = []
        if not results and self.google_geocoder and self.google_geocoder.configured:
            try:
                google_results = await self.google_geocoder.geocode(query)
            except SourceUnavailableError as exc:
                warnings.append(exc.message)
                google_results = []
            if google_results:
                best = google_results[0]
                resolved = ResolvedLocation(
                    name=clean_text(best.get("display_name")) or query,
                    display_name=clean_text(best.get("display_name")) or query,
                    latitude=float(best["latitude"]),
                    longitude=float(best["longitude"]),
                    matched_query=query,
                    address={},
                    extratags={},
                )
                source = SourceRecord(
                    kind="google_maps",
                    url="https://developers.google.com/maps/documentation/geocoding",
                    title=f"Google Geocoding result: {resolved.display_name}"[:500],
                    publisher="Google",
                    license="Google Maps Platform Terms of Service",
                    attribution="Geocoding by Google",
                    reliability=0.7,
                    metadata={"place_id": best.get("place_id"), "query": query},
                )
                return ResolutionResult(
                    location=resolved,
                    source=source,
                    warnings=warnings + ["Resolved using Google Geocoding fallback."],
                    quality=0.65,
                )
        if not results:
            raise SourceUnavailableError(
                f"Could not resolve {query!r} with Nominatim. "
                "Provide coordinates or a more specific name."
            )
        ranked = sorted(results, key=lambda item: self._score(query, item), reverse=True)
        best = ranked[0]
        resolved = self._to_location(best, query)
        source = self._nominatim_source(query, resolved, best)
        warnings.extend([w for w in self._result_warnings(best) if w])
        quality = self._quality(query, best)
        return ResolutionResult(
            location=resolved,
            source=source,
            warnings=warnings,
            quality=quality,
        )

    async def _resolve_point(
        self,
        query: str,
        latitude: float,
        longitude: float,
        warnings: list[str],
    ) -> ResolutionResult:
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise SourceUnavailableError("Supplied coordinates are out of range.")
        try:
            item = await self.nominatim.reverse(latitude, longitude)
        except SourceUnavailableError as exc:
            warnings.append(exc.message)
            item = None
        if item:
            resolved = self._to_location(item, query)
            resolved.latitude = latitude
            resolved.longitude = longitude
            resolved.name = clean_text(item.get("name")) or resolved.name
            resolved.matched_query = query
            return ResolutionResult(
                location=resolved,
                source=self._nominatim_source(query, resolved, item),
                warnings=warnings,
                quality=0.8,
            )
        resolved = ResolvedLocation(
            name=query,
            display_name=query,
            latitude=latitude,
            longitude=longitude,
            matched_query=query,
            address={},
            extratags={},
        )
        warnings.append(
            "Reverse geocoding did not return an address; using supplied coordinates only."
        )
        return ResolutionResult(location=resolved, source=None, warnings=warnings, quality=0.45)

    async def collect(self, location: ResolvedLocation) -> tuple[GeospatialResult, SourceRecord]:
        """Fetch OSM buildings and roads near the resolved location."""
        result = await self.overpass.collect(
            location.latitude,
            location.longitude,
            radius_m=self.settings.research_radius_m,
        )
        source = SourceRecord(
            kind="osm",
            url=f"https://www.openstreetmap.org/#map=18/{location.latitude:.5f}/{location.longitude:.5f}",
            title="OpenStreetMap building footprints and roads (Overpass API)",
            publisher="OpenStreetMap contributors",
            license="ODbL-1.0",
            attribution="© OpenStreetMap contributors",
            reliability=0.72,
            metadata={
                "overpass_query_center": [location.latitude, location.longitude],
                "radius_m": self.settings.research_radius_m,
                "building_count": len(result.buildings),
                "road_count": len(result.roads),
                "truncated": result.truncated,
            },
        )
        return result, source

    def _to_location(self, item: dict[str, Any], query: str) -> ResolvedLocation:
        latitude = float(item["lat"])
        longitude = float(item["lon"])
        address = item.get("address") or {}
        address = {str(key): clean_text(str(value)) for key, value in address.items() if value}
        namedetails = item.get("namedetails") or {}
        extratags = item.get("extratags") or {}
        extratags = {str(key): str(value) for key, value in extratags.items() if value}
        name = (
            clean_text(item.get("name"))
            or clean_text(namedetails.get("name"))
            or clean_text(str(item.get("display_name", "")).split(",")[0])
            or query
        )
        bbox = item.get("boundingbox")
        parsed_bbox = None
        if isinstance(bbox, list) and len(bbox) == 4:
            try:
                south, north, west, east = (float(value) for value in bbox)
                parsed_bbox = [west, south, east, north]
            except (TypeError, ValueError):
                parsed_bbox = None
        boundary = None
        geojson = item.get("geojson")
        if isinstance(geojson, dict) and geojson.get("type") in {"Polygon", "MultiPolygon"}:
            boundary, _ = normalize_footprint(geojson)
        wikipedia = extratags.get("wikipedia")
        wikidata = extratags.get("wikidata")
        website = (
            extratags.get("website") or extratags.get("contact:website") or extratags.get("url")
        )
        if website and not website.startswith(("http://", "https://")):
            website = "https://" + website.lstrip("/")
        return ResolvedLocation(
            name=name[:300],
            display_name=clean_text(item.get("display_name"))[:1000] or name,
            latitude=latitude,
            longitude=longitude,
            bbox=parsed_bbox,
            address=address,
            boundary=boundary,
            osm_type=item.get("osm_type"),
            osm_id=int(item["osm_id"]) if str(item.get("osm_id", "")).isdigit() else None,
            category=item.get("class"),
            place_type=item.get("type"),
            importance=float(item["importance"]) if item.get("importance") is not None else None,
            matched_query=query,
            wikipedia=wikipedia,
            wikidata=wikidata,
            website=website,
            extratags=extratags,
        )

    def _score(self, query: str, item: dict[str, Any]) -> float:
        tokens = _tokens(query)
        haystack = " ".join(
            [
                str(item.get("name") or ""),
                str(item.get("display_name") or ""),
                " ".join(str(value) for value in (item.get("namedetails") or {}).values()),
            ]
        )
        overlap = len(tokens & _tokens(haystack))
        importance = float(item.get("importance") or 0)
        category = f"{item.get('class')}/{item.get('type')}"
        type_bonus = 0.0
        if any(
            marker in category
            for marker in (
                "university",
                "college",
                "school",
                "office",
                "building",
                "campus",
                "monument",
                "historic",
            )
        ):
            type_bonus = 0.4
        if str(item.get("name") or "").strip().lower() == query.strip().lower():
            type_bonus += 0.5
        return overlap * 2.0 + importance + type_bonus

    def _quality(self, query: str, item: dict[str, Any]) -> float:
        name = clean_text(str(item.get("name") or "")).lower()
        query_clean = query.strip().lower()
        if name and (name == query_clean or name in query_clean or query_clean in name):
            return 0.9
        overlap = len(_tokens(query) & _tokens(str(item.get("display_name") or "")))
        return min(0.85, 0.55 + 0.1 * overlap)

    def _result_warnings(self, item: dict[str, Any]) -> list[str]:
        warnings: list[str] = []
        if not item.get("geojson"):
            warnings.append("Nominatim did not return a polygon boundary for this location.")
        if item.get("class") == "place" and item.get("type") in {"city", "town", "village"}:
            warnings.append(
                "The query resolved to a settlement rather than a single institution; "
                "buildings within the configured radius are included."
            )
        return warnings

    def _nominatim_source(
        self, query: str, resolved: ResolvedLocation, raw: dict[str, Any] | None
    ) -> SourceRecord:
        if resolved.osm_type and resolved.osm_id:
            url = f"https://www.openstreetmap.org/{resolved.osm_type}/{resolved.osm_id}"
        else:
            from urllib.parse import quote

            url = f"https://nominatim.openstreetmap.org/search?q={quote(query)}"
        return SourceRecord(
            kind="nominatim",
            url=url,
            title=f"Nominatim geocoding result: {resolved.display_name}"[:500],
            publisher="OpenStreetMap / Nominatim",
            license="ODbL-1.0",
            attribution="Geocoding © OpenStreetMap contributors (Nominatim)",
            reliability=0.7,
            metadata={
                "osm_type": resolved.osm_type,
                "osm_id": resolved.osm_id,
                "importance": resolved.importance,
                "query": query,
                "raw_class": (raw or {}).get("class"),
                "raw_type": (raw or {}).get("type"),
            },
        )


def _tokens(value: str) -> set[str]:
    stop = {"the", "of", "and", "at", "in", "a", "an", "campus", "building"}
    return {
        token
        for token in re.findall(r"[a-z0-9]+", value.lower())
        if len(token) > 2 and token not in stop
    }


def building_refs(buildings: list[MapBuilding]) -> list[dict[str, Any]]:
    """Lightweight building references for the research agents."""
    return [
        {
            "osm_ref": building.osm_ref,
            "name": building.name,
            "floors": building.floors,
            "height_meters": building.height_meters,
            "latitude": building.centroid.latitude if building.centroid else None,
            "longitude": building.centroid.longitude if building.centroid else None,
            "tags": building.tags,
        }
        for building in buildings
    ]
