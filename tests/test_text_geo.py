"""Unit tests for deterministic text, geography and confidence helpers."""

from __future__ import annotations

import pytest

from core.confidence import (
    claim_confidence,
    combine_evidence,
    location_confidence,
    report_confidence,
)
from core.domain import Claim, SourceRecord
from core.geo import (
    geometry_area_m2,
    geometry_centroid,
    haversine_m,
    local_enu,
    normalize_footprint,
)
from core.text import (
    clean_text,
    extract_documented_facts,
    parse_floors,
    parse_height_m,
    parse_room_schedule,
    parse_year,
)


def test_haversine_one_degree_longitude_at_equator():
    # Spherical distance using the WGS84 equatorial radius (6,378,137 m).
    distance = haversine_m(0.0, 0.0, 0.0, 1.0)
    assert distance == pytest.approx(111_319.49, rel=1e-4)


def test_local_enu_is_zero_at_origin_and_signed():
    east, north = local_enu(51.5, -0.12, 51.5, -0.12)
    assert (east, north) == pytest.approx((0.0, 0.0), abs=1e-6)

    east, north = local_enu(51.5, -0.119, 51.5, -0.12)
    assert east > 0
    assert abs(north) < 1e-6

    east, north = local_enu(51.501, -0.12, 51.5, -0.12)
    assert north > 0
    assert abs(east) < 1e-6


def test_normalize_footprint_closes_ring_and_rejects_degenerate_shapes():
    footprint, warnings = normalize_footprint(
        {
            "type": "Polygon",
            "coordinates": [
                [
                    [-0.1201, 51.4999],
                    [-0.1199, 51.4999],
                    [-0.1199, 51.5001],
                    [-0.1201, 51.5001],
                ]
            ],
        }
    )
    assert footprint is not None
    assert footprint["coordinates"][0][0] == footprint["coordinates"][0][-1]
    assert warnings == []

    degenerate, warnings = normalize_footprint(
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 0]]]}
    )
    assert degenerate is None
    assert warnings


def test_geometry_area_and_centroid_are_metres_and_wgs84():
    footprint = {
        "type": "Polygon",
        "coordinates": [
            [
                [-0.1201, 51.4999],
                [-0.1199, 51.4999],
                [-0.1199, 51.5001],
                [-0.1201, 51.5001],
                [-0.1201, 51.4999],
            ]
        ],
    }
    area = geometry_area_m2(footprint)
    # Roughly 14 m x 22 m at this latitude.
    assert 200 < area < 400
    centroid = geometry_centroid(footprint)
    assert centroid is not None
    assert centroid[0] == pytest.approx(51.5, abs=1e-4)
    assert centroid[1] == pytest.approx(-0.12, abs=1e-4)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12.5 m", 12.5),
        ("40 ft", 12.19),
        ("40'", 12.19),
        (18, 18.0),
    ],
)
def test_parse_height_accepts_explicit_values(raw, expected):
    value, note = parse_height_m(raw)
    assert value == pytest.approx(expected)
    assert note is None


def test_parse_height_rejects_ranges_and_implausible_values():
    assert parse_height_m("10-12 m") == (
        None,
        "Height range is ambiguous: '10-12 m'.",
    )
    assert parse_height_m("5000 m")[0] is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("4", 4), ("4 storeys", 4), ("12 floors", 12)],
)
def test_parse_floors_accepts_explicit_counts(raw, expected):
    assert parse_floors(raw) == (expected, None)


def test_parse_floors_rejects_ambiguity():
    assert parse_floors("3-5")[0] is None
    assert parse_floors("B+G+3")[0] is None
    assert parse_floors("301")[0] is None


def test_parse_year_extracts_plausible_year():
    assert parse_year("completed in 1898") == 1898
    assert parse_year("soon") is None


def test_clean_text_strips_markup_and_entities():
    assert clean_text("<p>Hello&nbsp; <b>world</b></p>") == "Hello world"


def test_extract_documented_facts_returns_exact_snippets():
    text = (
        "The Main Hall has 4 floors and stands 20 m tall. "
        "It was built in 1898. Architect: Jane Doe."
    )
    facts = extract_documented_facts(text)
    by_field = {fact["field"]: fact for fact in facts}
    assert by_field["floors"]["value"] == 4
    assert by_field["height_meters"]["value"] == pytest.approx(20.0)
    assert by_field["year_built"]["value"] == 1898
    assert by_field["height_meters"]["snippet"] in text
    assert all(0 < fact["confidence"] <= 1 for fact in facts)


def test_extract_documented_facts_does_not_guess():
    assert extract_documented_facts("The building is tall and important.") == []


def test_parse_room_schedule_only_returns_dimensioned_rooms():
    rooms = parse_room_schedule(
        "101 Lecture Hall 85.5 m2\nRoom 102 - Office - 6.0 x 4.5 m\nA corridor without dimensions\n"
    )
    assert [room["room_id"] for room in rooms] == ["101", "102"]
    assert rooms[0]["area_m2"] == pytest.approx(85.5)
    assert rooms[1]["dimensions_m"] == pytest.approx([6.0, 4.5])


def _source(kind: str, reliability: float) -> SourceRecord:
    return SourceRecord(
        kind=kind,  # type: ignore[arg-type]
        url=f"https://example.test/{kind}",
        title=f"{kind} source",
        reliability=reliability,
    )


def test_claim_confidence_rewards_corroboration_and_documents():
    single = claim_confidence([_source("wikipedia", 0.6)])
    corroborated = claim_confidence(
        [_source("wikipedia", 0.6), _source("official_website", 0.8)],
        corroborating_sources=1,
    )
    documented = claim_confidence([_source("document", 0.95)], document_backed=True)
    assert single < corroborated < documented
    assert documented <= 1.0


def test_combine_evidence_is_monotonic_and_bounded():
    assert combine_evidence([]) == 0.0
    first = combine_evidence([0.4])
    second = combine_evidence([0.4, 0.4])
    assert 0.0 <= first < second <= 1.0


def test_location_and_report_confidence_are_bounded():
    assert 0 <= location_confidence(0.0, 0) <= 1
    assert location_confidence(1.0, 2) <= 1

    claim = Claim(
        subject_type="location",
        subject_id="loc",
        field="name",
        value="Hall",
        status="verified",
        confidence=0.9,
        source_ids=["source-1"],
    )
    assert 0 <= report_confidence([claim], 0) <= 1
    assert report_confidence([claim], 1) <= report_confidence([claim], 0)
