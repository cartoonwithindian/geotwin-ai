#!/usr/bin/env python3
"""Generate the synthetic Example University fixture used by tests and the demo.

This fixture is deliberately synthetic. It must never be represented as a real
campus survey. All coordinates are near Delhi only to exercise geographic
projection; the place is fictional.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

R = 6378137.0
LAT0, LON0 = 28.5450, 77.1920
COSLAT = math.cos(math.radians(LAT0))
ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


def ll(x: float, z: float) -> list[float]:
    lon = LON0 + x / (R * math.radians(1) * COSLAT)
    lat = LAT0 - z / (R * math.radians(1))
    return [round(lon, 7), round(lat, 7)]


def poly(local: list[tuple[float, float]]) -> dict:
    ring = [ll(x, z) for x, z in local]
    return {"type": "Polygon", "coordinates": [ring + [ring[0]]]}


def rect(cx: float, cz: float, w: float, d: float) -> list[tuple[float, float]]:
    return [(cx - w / 2, cz - d / 2), (cx + w / 2, cz - d / 2), (cx + w / 2, cz + d / 2), (cx - w / 2, cz + d / 2)]


def chamfer(cx: float, cz: float, w: float, d: float, cut: float = 4) -> list[tuple[float, float]]:
    hw, hd = w / 2, d / 2
    return [
        (cx - hw + cut, cz - hd), (cx + hw - cut, cz - hd), (cx + hw, cz - hd + cut),
        (cx + hw, cz + hd - cut), (cx + hw - cut, cz + hd), (cx - hw + cut, cz + hd),
        (cx - hw, cz + hd - cut), (cx - hw, cz - hd + cut),
    ]


def lshape(cx: float, cz: float, w: float, d: float, cut_w: float, cut_d: float) -> list[tuple[float, float]]:
    hw, hd = w / 2, d / 2
    return [
        (cx - hw, cz - hd), (cx + hw - cut_w, cz - hd), (cx + hw - cut_w, cz - hd + cut_d),
        (cx + hw, cz - hd + cut_d), (cx + hw, cz + hd), (cx - hw, cz + hd),
    ]


def building(
    bid: str, name: str, local_poly: list[tuple[float, float]], height: float,
    documented_floors: int, status: str = "estimated", confidence: float = 0.44,
    roof: str = "flat", **extra,
) -> dict:
    result = {
        "id": bid,
        "name": name,
        "footprint": poly(local_poly),
        "geometry_status": status,
        "height_m": height,
        "height_estimated": status != "documented",
        "floors_documented": documented_floors,
        "floors_total": documented_floors,
        "floor_height_m": round(height / documented_floors, 2),
        "elevation_m": 0.0,
        "roof_type": roof,
        "confidence": confidence,
        "windows": {
            "status": "estimated",
            "style": "punched",
            "enabled": True,
            "spacing_m": 4.2,
            "width_m": 1.35,
            "height_m": 1.45,
            "sill_height_m": 1.2,
        },
        "doors": {"status": "estimated", "entrance": {"wall_index": 0, "position": 0.5, "width_m": 2.0}},
        "sources": [{
            "id": f"src-{bid}",
            "title": "GeoTwin synthetic demonstration fixture",
            "type": "generated sample",
            "url": None,
            "provider": "GeoTwin AI",
            "retrieved_at": "2026-01-15T00:00:00Z",
            "license": "CC0-1.0",
            "confidence": 0.35,
        }],
        "warnings": [f"{name}: synthetic footprint and dimensions supplied for demonstration only."],
    }
    result.update(extra)
    return result


def main() -> None:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    library_floor = {
        "id": "library-l0",
        "level": 0,
        "name": "Ground floor",
        "elevation_m": 0.0,
        "height_m": 4.2,
        "plan_status": "authorized",
        "confidence": 0.92,
        "rooms": [
            {"id": "reading-hall", "name": "Reading Hall", "type": "library", "polygon": poly(rect(38, -60, 20, 20)), "confidence": 0.92, "label": "Reading Hall"},
            {"id": "service-desk", "name": "Service Desk", "type": "office", "polygon": poly(rect(57, -60, 12, 14)), "confidence": 0.92, "label": "Service Desk"},
            {"id": "archive", "name": "Archive", "type": "library", "polygon": poly(rect(38, -44, 20, 8)), "confidence": 0.92, "label": "Archive"},
            {"id": "quiet-room", "name": "Quiet Room", "type": "room", "polygon": poly(rect(57, -44, 12, 8)), "confidence": 0.92, "label": "Quiet Room"},
        ],
        "corridors": [{"id": "library-corridor", "name": "Main corridor", "polygon": poly(rect(45, -51, 42, 3.2))}],
    }

    buildings = [
        building("main-academic", "Main Academic Block", chamfer(-55, -35, 82, 40, 4), 22.5, 5, "estimated", 0.52, "flat", architecture_style="modern institutional"),
        building("library", "Central Library", chamfer(45, -55, 52, 34, 3), 17.4, 4, "estimated", 0.56, "flat",
                 interior_authorization={"authorized": True, "basis": "Synthetic owner-supplied demonstration plan", "document_ref": "samples/authorized_demo_plan.json", "authorized_by": "Demo Facilities Office", "authorized_at": "2026-01-15"},
                 floors=[library_floor]),
        building("science-center", "Science Centre", lshape(120, 10, 56, 48, 20, 22), 19.2, 4, "incomplete", 0.36, "unknown",
                 warnings=["Science Centre: east wing footprint is incomplete; volume is shown as an estimate."]),
        building("student-center", "Student Commons", chamfer(-35, 55, 48, 34, 5), 12.8, 3, "estimated", 0.41, "flat"),
        building("hostel-a", "Hostel A", rect(100, 100, 34, 58), 25.2, 7, "estimated", 0.39, "flat"),
        building("hostel-b", "Hostel B", rect(58, 102, 30, 52), 24.0, 7, "estimated", 0.37, "flat"),
        building("admin", "Administration", chamfer(-105, 70, 36, 28, 2), 11.0, 2, "estimated", 0.45, "flat"),
        building("sports-pavilion", "Sports Pavilion", rect(-100, -100, 52, 30), 8.5, 2, "estimated", 0.34, "unknown"),
        building("workshop", "Facilities Workshop", rect(10, 100, 28, 22), 7.0, 1, "estimated", 0.31, "flat", windows=None),
        {
            "id": "unmapped-annex",
            "name": "North Annex (footprint unavailable)",
            "footprint": None,
            "geometry_status": "missing",
            "height_m": None,
            "floors_documented": None,
            "confidence": 0.0,
            "sources": [],
            "warnings": ["North Annex: mentioned in research but no footprint was available. No geometry was invented."],
        },
    ]

    paths = [
        {"id": "main-axis", "name": "Main axis", "kind": "footway", "width_m": 4.0, "status": "estimated", "geometry": {"type": "LineString", "coordinates": [ll(-110, 0), ll(-60, 0), ll(-15, 0), ll(50, 0), ll(120, 0)]}},
        {"id": "library-walk", "name": "Library walk", "kind": "footway", "width_m": 2.6, "status": "estimated", "geometry": {"type": "LineString", "coordinates": [ll(-10, 0), ll(20, -25), ll(45, -36)]}},
        {"id": "hostel-walk", "name": "Hostel walk", "kind": "footway", "width_m": 2.4, "status": "estimated", "geometry": {"type": "LineString", "coordinates": [ll(55, 0), ll(75, 55), ll(80, 105)]}},
        {"id": "service-lane", "name": "Service lane", "kind": "service", "width_m": 5.0, "status": "estimated", "geometry": {"type": "LineString", "coordinates": [ll(-120, 90), ll(-80, 90), ll(-20, 120), ll(80, 120)]}},
    ]
    terrain_samples = [
        {"lon": ll(x, z)[0], "lat": ll(x, z)[1], "elevation_m": e}
        for x, z, e in [(-140, -120, 0.2), (-80, -130, 0.5), (0, -120, 0.35), (100, -120, 0.15),
                        (150, 0, 0.0), (100, 120, 0.25), (0, 140, 0.4), (-100, 130, 0.55),
                        (-150, 20, 0.3), (-20, -20, 0.1), (70, 60, 0.05)]
    ]
    sources = [
        {"id": "sample-dataset", "title": "GeoTwin synthetic campus fixture", "type": "generated sample", "url": None, "provider": "GeoTwin AI", "retrieved_at": "2026-01-15T00:00:00Z", "license": "CC0-1.0", "confidence": 0.4},
        {"id": "sample-plan", "title": "Synthetic authorized library plan", "type": "owner-supplied demo document", "url": None, "provider": "Demo Facilities Office", "retrieved_at": "2026-01-15T00:00:00Z", "license": "Demo use only", "confidence": 0.9},
        {"id": "sample-terrain", "title": "Synthetic terrain elevation samples", "type": "generated sample", "url": None, "provider": "GeoTwin AI", "retrieved_at": "2026-01-15T00:00:00Z", "license": "CC0-1.0", "confidence": 0.25},
    ]
    data = {
        "project_id": "demo-example-university",
        "location": {
            "name": "Example University, Delhi",
            "display_name": "Example University",
            "address": "Synthetic campus fixture · Delhi, India",
            "country": "India",
            "lat": LAT0,
            "lon": LON0,
            "elevation_m": 0.0,
            "bbox": [ll(-120, 110)[0], ll(-120, 110)[1], ll(150, -110)[0], ll(150, -110)[1]],
            "timezone": "Asia/Kolkata",
        },
        "origin": {"lat": LAT0, "lon": LON0},
        "confidence": 0.42,
        "buildings": buildings,
        "terrain": {"status": "estimated", "samples": terrain_samples, "bbox": {"minX": -120, "maxX": 150, "minZ": -110, "maxZ": 130, "width": 270, "depth": 240}},
        "paths": paths,
        "sources": sources,
        "warnings": [
            "Synthetic demonstration fixture. This is not a survey of a real university and the location is illustrative.",
            "Heights, facades, windows and doors are estimated where not supplied by the sample authorization.",
            "No security-sensitive interior layout is included. The library rooms are a synthetic authorized-plan example.",
        ],
        "dataset": {"name": "Example University (synthetic demo)", "is_sample": True, "license": "CC0-1.0", "note": "Synthetic data authored for the GeoTwin prototype. Not a real campus survey."},
    }

    (SAMPLES / "example_university_delhi.json").write_text(json.dumps(data, indent=2) + "\n")
    (SAMPLES / "authorized_demo_plan.json").write_text(json.dumps({
        "document": "Synthetic authorized library ground-floor plan",
        "authorization": {"authorized_by": "Demo Facilities Office", "authorized_at": "2026-01-15", "basis": "Demo fixture; not for real-world use"},
        "floor": library_floor,
    }, indent=2) + "\n")
    invalid = {
        "buildings": [{
            "id": "bad", "name": "Broken", "geometry_status": "estimated", "height_m": -4,
            "floors_documented": 2, "windows": {"status": "unknown"},
            "footprint": {"type": "Polygon", "coordinates": [[[0, 0], [1, 1]]]},
            "floors": [{"level": 0, "name": "bad", "plan_status": "authorized", "rooms": [{"id": "x", "name": "Room", "polygon": [[1, 2]]}]}],
        }],
        "warnings": [],
    }
    (SAMPLES / "invalid_metadata.json").write_text(json.dumps(invalid, indent=2) + "\n")
    print(f"Wrote {len(buildings)} building entries to {SAMPLES}")


if __name__ == "__main__":
    main()
