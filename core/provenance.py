"""Provenance conventions: reliability priors, attribution and claim factories."""

from __future__ import annotations

from typing import Any

from core.domain import Claim, ClaimStatus, SourceRecord, SubjectType

# Priors are policy inputs, not claims about real-world accuracy.
SOURCE_RELIABILITY: dict[str, float] = {
    "document": 0.95,
    "official_website": 0.8,
    "wikidata": 0.65,
    "wikipedia": 0.6,
    "nominatim": 0.7,
    "osm": 0.72,
    "google_places": 0.65,
    "google_maps": 0.68,
    "wikimedia_commons": 0.5,
    "youtube": 0.45,
    "web": 0.35,
    "user_transcript": 0.55,
}

REQUIRED_ATTRIBUTIONS: dict[str, str] = {
    "osm": "© OpenStreetMap contributors",
    "nominatim": "Geocoding © OpenStreetMap contributors (Nominatim)",
    "wikipedia": "Wikipedia contributors, CC BY-SA 4.0",
    "wikidata": "Wikidata contributors, CC0 1.0",
    "wikimedia_commons": "Image license and attribution are recorded per image",
}


def reliability_for(kind: str) -> float:
    return SOURCE_RELIABILITY.get(kind, 0.35)


def attribution_for(kind: str) -> str | None:
    return REQUIRED_ATTRIBUTIONS.get(kind)


def make_claim(
    *,
    subject_type: SubjectType,
    subject_id: str,
    field: str,
    value: Any,
    source: SourceRecord,
    status: ClaimStatus = "estimated",
    confidence: float | None = None,
    snippet: str | None = None,
    notes: str | None = None,
) -> Claim:
    """Build a claim with a source reference. Confidence defaults to source prior."""
    return Claim(
        subject_type=subject_type,
        subject_id=subject_id,
        field=field,
        value=value,
        status=status,
        confidence=(
            confidence
            if confidence is not None
            else round(0.6 * source.reliability + 0.4 * 0.65, 4)
        ),
        source_ids=[source.source_id],
        snippet=(snippet or "")[:1000] or None,
        notes=notes,
    )
