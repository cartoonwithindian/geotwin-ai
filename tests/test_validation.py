"""Cross-source validation policy: no conflict is silently resolved."""

from __future__ import annotations

from agents.validation_agent import ValidationAgent
from core.domain import BuildingRef, Claim, SourceRecord


def _source(kind: str, reliability: float) -> SourceRecord:
    return SourceRecord(
        kind=kind,  # type: ignore[arg-type]
        url=f"https://example.test/{kind}",
        title=f"{kind} source",
        reliability=reliability,
    )


def _claim(source: SourceRecord, **overrides) -> Claim:
    payload = {
        "subject_type": "building",
        "subject_id": "building-1",
        "field": "name",
        "value": "Main Hall",
        "status": "estimated",
        "confidence": 0.6,
        "source_ids": [source.source_id],
    }
    payload.update(overrides)
    return Claim(**payload)


def test_unresolved_conflict_marks_all_values_conflicting():
    osm = _source("osm", 0.72)
    wikipedia = _source("wikipedia", 0.6)
    claims = [
        _claim(osm, value="Main Hall"),
        _claim(wikipedia, value="Old Hall"),
    ]
    outcome = ValidationAgent().validate(
        location_id="location-1", sources=[osm, wikipedia], claims=claims, buildings=[]
    )
    assert len(outcome.conflicts) == 1
    conflict = outcome.conflicts[0]
    assert conflict.resolution == "unresolved"
    assert {candidate.value for candidate in conflict.candidates} == {"Main Hall", "Old Hall"}
    assert all(claim.status == "conflicting" for claim in outcome.claims)
    assert any("conflict" in warning.lower() for warning in outcome.warnings)


def test_authorized_document_wins_but_conflict_is_still_reported():
    document = _source("document", 0.95)
    wikipedia = _source("wikipedia", 0.6)
    claims = [
        _claim(document, value="Documented Hall"),
        _claim(wikipedia, value="Old Hall"),
    ]
    outcome = ValidationAgent().validate(
        location_id="location-1",
        sources=[document, wikipedia],
        claims=claims,
        buildings=[],
    )
    conflict = outcome.conflicts[0]
    assert conflict.resolution == "preferred_authoritative"

    document_claim = next(claim for claim in outcome.claims if claim.value == "Documented Hall")
    other_claim = next(claim for claim in outcome.claims if claim.value == "Old Hall")
    assert document_claim.status == "verified"
    assert document_claim.confidence >= 0.88
    assert other_claim.status == "conflicting"
    assert other_claim.confidence <= 0.45


def test_two_independent_strong_sources_corroborate():
    osm = _source("osm", 0.72)
    official = _source("official_website", 0.8)
    claims = [
        _claim(osm, value=20.0, field="height_meters"),
        _claim(official, value=20.0, field="height_meters"),
    ]
    outcome = ValidationAgent().validate(
        location_id="location-1",
        sources=[osm, official],
        claims=claims,
        buildings=[],
    )
    assert outcome.conflicts == []
    assert all(claim.status == "verified" for claim in outcome.claims)
    assert all(claim.confidence > 0.6 for claim in outcome.claims)


def test_single_secondary_source_is_only_estimated():
    wikipedia = _source("wikipedia", 0.6)
    outcome = ValidationAgent().validate(
        location_id="location-1",
        sources=[wikipedia],
        claims=[_claim(wikipedia, value="Main Hall")],
        buildings=[],
    )
    assert outcome.conflicts == []
    assert outcome.claims[0].status == "estimated"


def test_claim_with_missing_source_is_dropped():
    wikipedia = _source("wikipedia", 0.6)
    orphan = _claim(wikipedia, value="Main Hall")
    orphan = orphan.model_copy(update={"source_ids": ["missing-source"]})
    outcome = ValidationAgent().validate(
        location_id="location-1",
        sources=[wikipedia],
        claims=[orphan],
        buildings=[],
    )
    assert outcome.claims == []
    assert any("missing" in warning.lower() for warning in outcome.warnings)


def test_missing_fields_are_explicit_and_never_filled_in():
    outcome = ValidationAgent().validate(
        location_id="location-1",
        sources=[],
        claims=[],
        buildings=[
            BuildingRef(
                building_id="building-1",
                osm_ref="way/1",
                name=None,
                floors=None,
                height_meters=None,
                has_footprint=False,
            )
        ],
    )
    by_field = {(item.field, item.importance) for item in outcome.missing}
    assert ("footprint", "required_for_model") in by_field
    assert ("height_meters", "required_for_model") in by_field
    assert ("floors", "nice_to_have") in by_field
    assert ("name", "nice_to_have") in by_field
