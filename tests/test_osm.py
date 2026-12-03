"""OpenStreetMap/Overpass parsing without network access."""

from __future__ import annotations

import httpx
import pytest

from sources.http import SafeHttpClient
from sources.overpass import OverpassClient, build_query, parse_overpass_elements


def _ring(delta: float, lat: float = 51.5, lon: float = -0.12):
    return [
        {"lat": lat, "lon": lon - delta},
        {"lat": lat, "lon": lon + delta},
        {"lat": lat + delta, "lon": lon + delta},
        {"lat": lat + delta, "lon": lon - delta},
    ]


def test_parse_building_and_public_road():
    elements = [
        {
            "type": "way",
            "id": 10,
            "tags": {
                "building": "university",
                "name": "Main Hall",
                "building:levels": "4",
                "height": "12.5 m",
                "addr:city": "London",
                "addr:street": "Main Street",
            },
            "geometry": _ring(0.0002),
        },
        {
            "type": "way",
            "id": 11,
            "tags": {"highway": "primary", "name": "College Road"},
            "geometry": _ring(0.0003),
        },
        {"type": "node", "id": 12, "tags": {"building": "yes"}},
    ]
    result = parse_overpass_elements(elements, center=(51.5, -0.12))
    assert len(result.buildings) == 1
    building = result.buildings[0]
    assert building.osm_ref == "way/10"
    assert building.name == "Main Hall"
    assert building.floors == 4
    assert building.height_meters == 12.5
    assert building.address == {"city": "London", "street": "Main Street"}
    assert building.footprint is not None
    assert building.footprint["type"] == "Polygon"
    assert building.centroid is not None

    assert len(result.roads) == 1
    assert result.roads[0].highway == "primary"
    assert result.roads[0].geometry["type"] == "LineString"
    assert not result.truncated


def test_parse_relation_with_inner_courtyard():
    outer = _ring(0.0004)
    inner = _ring(0.0001)
    elements = [
        {
            "type": "relation",
            "id": 20,
            "tags": {"building": "university", "name": "Quad Building"},
            "members": [
                {"type": "way", "role": "outer", "geometry": outer},
                {"type": "way", "role": "inner", "geometry": inner},
            ],
        }
    ]
    result = parse_overpass_elements(elements, center=(51.5, -0.12))
    assert len(result.buildings) == 1
    footprint = result.buildings[0].footprint
    assert footprint is not None
    assert len(footprint["coordinates"]) == 2


def test_parse_skips_degenerate_footprints():
    result = parse_overpass_elements(
        [
            {
                "type": "way",
                "id": 30,
                "tags": {"building": "yes"},
                "geometry": [
                    {"lat": 51.5, "lon": -0.12},
                    {"lat": 51.5001, "lon": -0.12},
                ],
            }
        ],
        center=(51.5, -0.12),
    )
    assert result.buildings == []


def test_truncation_keeps_largest_footprints():
    elements = [
        {
            "type": "way",
            "id": index,
            "tags": {"building": "yes", "name": name},
            "geometry": _ring(delta),
        }
        for index, (delta, name) in enumerate(
            [(0.0001, "Small"), (0.0003, "Large"), (0.0002, "Medium")]
        )
    ]
    result = parse_overpass_elements(elements, center=(51.5, -0.12), max_buildings=2)
    assert result.truncated is True
    assert [building.name for building in result.buildings] == ["Large", "Medium"]
    assert any("truncated" in warning for warning in result.warnings)


def test_build_query_is_bounded_and_includes_roads():
    query = build_query(51.5, -0.12, 500)
    assert "around:500,51.5000000,-0.1200000" in query
    assert 'way["building"]' in query
    assert 'relation["building"]' in query
    assert 'way["highway"]' in query
    assert "out geom;" in query


@pytest.mark.asyncio
async def test_overpass_posts_form_encoded_query(settings):
    online = settings.model_copy(update={"offline": False})
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["content_type"] = request.headers.get("content-type")
        captured["body"] = request.content
        return httpx.Response(200, json={"elements": []})

    transport = httpx.MockTransport(handler)
    async with SafeHttpClient(
        online, resolver=lambda host: ["93.184.216.34"], transport=transport
    ) as http:
        result = await OverpassClient(online, http).collect(28.5244, 77.1854, radius_m=100)

    assert result.buildings == []
    assert captured["content_type"] == "application/x-www-form-urlencoded"
    body = captured["body"]
    assert isinstance(body, bytes)
    assert b"data=" in body
    assert b"around%3A100%2C28.5244000%2C77.1854000" in body
