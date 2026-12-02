"""Optional Google Places / Google Geocoding adapters.

Both are disabled unless the corresponding API key is configured. Errors never
include the key; the hardened HTTP client redacts credential query parameters
from logs.
"""

from __future__ import annotations

from typing import Any

from core.config import Settings
from core.errors import SourceUnavailableError
from core.rate_limit import AsyncRateLimiter
from sources.http import SafeHttpClient

GOOGLE_LIMITER = AsyncRateLimiter(0.25)


class GooglePlacesClient:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    @property
    def configured(self) -> bool:
        return self.settings.google_places_api_key is not None

    async def nearby(
        self,
        latitude: float,
        longitude: float,
        *,
        radius_m: int = 500,
        included_types: list[str] | None = None,
        max_results: int = 10,
    ) -> list[dict[str, Any]]:
        if not self.configured:
            raise SourceUnavailableError("Google Places API key is not configured.")
        assert self.settings.google_places_api_key is not None
        payload = await self.http.request(
            "POST",
            "https://places.googleapis.com/v1/places:searchNearby",
            json={
                "includedTypes": included_types or ["point_of_interest"],
                "maxResultCount": max(1, min(max_results, 20)),
                "locationRestriction": {
                    "circle": {
                        "center": {"latitude": latitude, "longitude": longitude},
                        "radius": float(max(10, min(radius_m, 50_000))),
                    }
                },
            },
            headers={
                "X-Goog-Api-Key": self.settings.google_places_api_key.get_secret_value(),
                "X-Goog-FieldMask": (
                    "places.id,places.displayName,places.formattedAddress,"
                    "places.location,places.websiteUri,places.types,places.rating,"
                    "places.userRatingCount,places.googleMapsUri"
                ),
                "Content-Type": "application/json",
            },
            limiter=GOOGLE_LIMITER,
            max_bytes=4 * 1024 * 1024,
        )
        if payload.status_code >= 400:
            raise SourceUnavailableError(f"Google Places returned HTTP {payload.status_code}.")
        data = payload.json()
        places = data.get("places") if isinstance(data, dict) else None
        return [place for place in places or [] if isinstance(place, dict)]


class GoogleGeocoderClient:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    @property
    def configured(self) -> bool:
        return self.settings.google_maps_api_key is not None

    async def geocode(self, query: str) -> list[dict[str, Any]]:
        if not self.configured:
            raise SourceUnavailableError("Google Maps API key is not configured.")
        assert self.settings.google_maps_api_key is not None
        payload = await self.http.get_json(
            "https://maps.googleapis.com/maps/api/geocode/json",
            params={
                "address": query,
                "key": self.settings.google_maps_api_key.get_secret_value(),
            },
            limiter=GOOGLE_LIMITER,
            max_bytes=2 * 1024 * 1024,
        )
        if not isinstance(payload, dict):
            raise SourceUnavailableError("Google Geocoding returned an unexpected response.")
        if payload.get("status") not in {"OK", "ZERO_RESULTS"}:
            raise SourceUnavailableError(
                f"Google Geocoding returned status {payload.get('status')!r}."
            )
        results = payload.get("results") or []
        output = []
        for item in results:
            location = (item.get("geometry") or {}).get("location") or {}
            if isinstance(location, dict) and location.get("lat") and location.get("lng"):
                output.append(
                    {
                        "display_name": item.get("formatted_address"),
                        "latitude": location["lat"],
                        "longitude": location["lng"],
                        "address_components": item.get("address_components") or [],
                        "types": item.get("types") or [],
                        "place_id": item.get("place_id"),
                    }
                )
        return output
