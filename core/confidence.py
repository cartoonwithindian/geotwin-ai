"""Deterministic confidence scoring.

These formulas are intentionally simple and auditable. They express evidence
quality, not truth. A score is never used to convert a missing fact into a
present one.

Policy:
* A claim from an authorized architectural document can be ``verified``.
* A claim that two independent, reputable sources agree on may be marked
  ``verified`` by the validation agent (corroboration), with capped confidence.
* A single secondary source is ``estimated`` even if it is a reputable website.
* A conflict caps confidence and leaves the resolved factual value null unless a
  document-backed candidate exists (in which case the document value wins and
  the conflict is still reported).
"""

from __future__ import annotations

from collections.abc import Iterable

from core.domain import Claim, MapBuilding, SourceRecord


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def combine_evidence(confidences: Iterable[float]) -> float:
    """Noisy-OR combination: independent evidence increases confidence."""
    remaining = 1.0
    seen = False
    for value in confidences:
        seen = True
        remaining *= 1.0 - clamp(value)
    return 0.0 if not seen else clamp(1.0 - remaining)


def source_confidence(kind: str, reliability: float) -> float:
    """Confidence that a single source is reporting a fact accurately."""
    prior = {
        "document": 0.9,
        "official_website": 0.75,
        "wikidata": 0.62,
        "wikipedia": 0.58,
        "google_places": 0.6,
        "google_maps": 0.65,
        "nominatim": 0.65,
        "osm": 0.62,
        "wikimedia_commons": 0.5,
        "youtube": 0.45,
        "user_transcript": 0.55,
        "web": 0.4,
    }.get(kind, 0.4)
    return clamp(0.5 * prior + 0.5 * reliability)


def claim_confidence(
    sources: list[SourceRecord],
    *,
    corroborating_sources: int = 0,
    has_conflict: bool = False,
    document_backed: bool = False,
) -> float:
    """Score one claim from its sources and corroboration."""
    base = max((source_confidence(s.kind, s.reliability) for s in sources), default=0.0)
    if not sources:
        return 0.0
    boost = 0.06 * min(corroborating_sources, 3)
    score = clamp(base + boost)
    if document_backed:
        score = max(score, 0.88)
    if has_conflict:
        score = min(score, 0.45)
    return round(score, 4)


def building_confidence(
    building: MapBuilding,
    *,
    claims: list[Claim] | None = None,
    conflicts: int = 0,
) -> float:
    """Confidence in a building record as a weighted evidence summary."""
    claims = claims or []
    has_footprint = building.footprint is not None
    footprint_score = 0.55 if has_footprint else 0.0
    if has_footprint and building.centroid is not None:
        footprint_score += 0.1
    if has_footprint and building.warnings:
        footprint_score -= 0.1

    name_score = 0.08 if building.name else 0.0
    floor_score = 0.12 if building.floors is not None else 0.0
    height_score = 0.15 if building.height_meters is not None else 0.0
    document_bonus = 0.1 if any(c.status == "verified" for c in claims) else 0.0
    conflict_penalty = min(0.25, 0.08 * conflicts)

    return round(
        clamp(
            footprint_score
            + name_score
            + floor_score
            + height_score
            + document_bonus
            - conflict_penalty
        ),
        4,
    )


def location_confidence(resolution_quality: float, source_count: int) -> float:
    """Location confidence from geocoder match quality and corroboration count."""
    corroboration = min(0.2, 0.04 * max(0, source_count - 1))
    return round(clamp(0.5 * resolution_quality + 0.3 + corroboration), 4)


def report_confidence(claims: list[Claim], conflicts: int) -> float:
    """Overall research confidence: mean of claim scores with a conflict penalty."""
    if not claims:
        return 0.0
    usable = [c.confidence for c in claims if c.status != "unknown"]
    if not usable:
        return 0.0
    mean = sum(usable) / len(usable)
    return round(clamp(mean - min(0.3, conflicts * 0.05)), 4)
