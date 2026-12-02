"""Nominatim geocoding adapter.

Usage policy: https://operations.osmfoundation.org/policies/nominatim/
One request per second, descriptive User-Agent and an optional contact address.
Results are raw geocoder data and must be corroborated before being presented as
survey-grade geometry.
"""

from __future__ import annotations

from typing import Any

from core.config import Settings
from core.errors import SourceUnavailableError
from core.rate_limit import NOMINATIM_LIMITER
from sources.http import SafeHttpClient


class NominatimClient:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    @property
    def _base(self) -> str:
        return self.settings.nominatim_base_url.rstrip("/")

    async def search(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """Forward geocode a free-text location query."""
        if not query.strip():
            return []
        payload = await self.http.get_json(
            f"{self._base}/search",
            params={
                "q": query.strip(),
                "format": "jsonv2",
                "addressdetails": 1,
                "extratags": 1,
                "namedetails": 1,
                "polygon_geojson": 1,
                "limit": max(1, min(limit, 10)),
                "email": self.settings.contact_email,
            },
            limiter=NOMINATIM_LIMITER,
            max_bytes=5 * 1024 * 1024,
        )
        if not isinstance(payload, list):
            raise SourceUnavailableError("Nominatim returned an unexpected response shape.")
        return [
            item
            for item in payload
            if isinstance(item, dict) and item.get("lat") and item.get("lon")
        ]

    async def reverse(self, latitude: float, longitude: float) -> dict[str, Any] | None:
        """Reverse geocode a point to confirm a user-supplied coordinate."""
        payload = await self.http.get_json(
            f"{self._base}/reverse",
            params={
                "lat": latitude,
                "lon": longitude,
                "format": "jsonv2",
                "addressdetails": 1,
                "extratags": 1,
                "namedetails": 1,
                "polygon_geojson": 1,
                "zoom": 18,
                "email": self.settings.contact_email,
            },
            limiter=NOMINATIM_LIMITER,
            max_bytes=2 * 1024 * 1024,
        )
        if isinstance(payload, dict) and payload.get("error"):
            return None
        return payload if isinstance(payload, dict) else None
