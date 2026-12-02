"""End-to-end tests for the pure-Python GeoTwin geometry pipeline."""
from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
from pathlib import Path

from blender.exporter import export_scene, validate_geometry_document, validate_metadata_document
from blender.glb_writer import validate_glb, validate_gltf
from blender.geo_projection import LocalProjection, derive_origin, footprint_to_local
from blender.polygon_utils import (
    area,
    bounds,
    centroid,
    minimum_area_rectangle,
    signed_area,
    triangulate,
)
from blender.scene_builder import build_scene, load_input

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = {"lat": 28.545, "lon": 77.192}
_MISSING = object()


def _square_geo(lon: float, lat: float, width: float = 0.0002, height: float = 0.0001) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [[
            [lon, lat],
            [lon + width, lat],
            [lon + width, lat + height],
            [lon, lat + height],
            [lon, lat],
        ]],
    }


SENSITIVE_ROOM = {
    "id": "security",
    "name": "Security Office",
    "type": "security",
    "polygon": _square_geo(77.19209, 28.545066, 0.00004, 0.00002),
}


def _room(lon: float = 77.19204, lat: float = 28.54502) -> dict:
    return {
        "id": "reading-hall",
        "name": "Reading Hall",
        "type": "library",
        "polygon": _square_geo(lon, lat, 0.00004, 0.00003),
        "confidence": 0.9,
    }


def make_building(
    *,
    authorized: bool = True,
    document_ref: str | None = "docs/authorized_plan.json",
    footprint: dict | None = _MISSING,
    roof_type: str = "flat",
    include_sensitive: bool = False,
) -> dict:
    rooms = [_room()]
    if include_sensitive:
        rooms.append(SENSITIVE_ROOM)
    return {
        "id": "library",
        "name": "Central Library",
        "geometry_status": "estimated",
        "confidence": 0.55,
        "height_m": 12.0,
        "height_estimated": True,
        "floors_documented": 1,
        "floors_total": 2,
        "floor_height_m": 4.0,
        "roof_type": roof_type,
        "footprint": _square_geo(77.192, 28.545) if footprint is _MISSING else footprint,
        "windows": {"status": "estimated", "spacing_m": 4, "width_m": 1.2, "height_m": 1.3},
        "interior_authorization": (
            {"authorized": True, "document_ref": document_ref, "authorized_by": "Owner"} if authorized else None
        ),
        "floors": [{
            "level": 0,
            "name": "Ground floor",
            "elevation_m": 0,
            "height_m": 4.0,
            "plan_status": "authorized",
            "authorized": True,
            "rooms": rooms,
            "corridors": [],
        }],
        "sources": [{"id": "fixture", "title": "Synthetic fixture", "type": "fixture"}],
    }


def make_data(building: dict | None = None, **overrides) -> dict:
    data = {
        "origin": ORIGIN,
        "coordinate_system": "wgs84",
        "location": {"name": "Example University", "lat": ORIGIN["lat"], "lon": ORIGIN["lon"]},
        "buildings": [building or make_building()],
        "terrain": {
            "status": "estimated",
            "samples": [
                {"lon": ORIGIN["lon"], "lat": ORIGIN["lat"], "elevation_m": 3.5},
                {"lon": ORIGIN["lon"] + 0.0004, "lat": ORIGIN["lat"] + 0.0004, "elevation_m": 4.5},
            ],
        },
        "paths": [{
            "id": "main-path",
            "name": "Main path",
            "width_m": 3,
            "kind": "footway",
            "geometry": {
                "type": "MultiLineString",
                "coordinates": [
                    [[ORIGIN["lon"] + 0.00002, ORIGIN["lat"] + 0.00002], [ORIGIN["lon"] + 0.00018, ORIGIN["lat"] + 0.00002]],
                    [[ORIGIN["lon"] + 0.00018, ORIGIN["lat"] + 0.00002], [ORIGIN["lon"] + 0.00018, ORIGIN["lat"] + 0.00009]],
                ],
            },
        }],
        "sources": [{"id": "fixture", "title": "Synthetic fixture", "type": "fixture"}],
        "dataset": {"name": "Test fixture", "is_sample": True},
        "warnings": ["Test fixture only."],
    }
    data.update(overrides)
    return data


class ProjectionAndPolygonTests(unittest.TestCase):
    def test_projection_uses_metres(self) -> None:
        projection = LocalProjection(ORIGIN)
        x, _, z = projection.project(ORIGIN["lon"] + 0.001, ORIGIN["lat"] - 0.001)
        self.assertGreater(x, 95)
        self.assertLess(x, 100)
        self.assertGreater(z, 110)
        self.assertLess(z, 113)

    def test_footprint_projection_preserves_holes(self) -> None:
        footprint = _square_geo(77.192, 28.545, 0.0002, 0.0001)
        footprint["coordinates"].append([
            [77.19205, 28.54502],
            [77.1921, 28.54502],
            [77.1921, 28.54505],
            [77.19205, 28.54505],
            [77.19205, 28.54502],
        ])
        polygons, warnings = footprint_to_local(footprint, LocalProjection(ORIGIN), "wgs84")
        self.assertEqual(warnings, [])
        self.assertEqual(len(polygons[0]), 2)
        self.assertGreater(area(polygons[0]), 150)
        self.assertLess(area(polygons[0]), 250)

    def test_centroid_is_not_double_offset(self) -> None:
        ring = [(0, 0), (10, 0), (10, 4), (0, 4)]
        self.assertAlmostEqual(centroid(ring)[0], 5.0)
        self.assertAlmostEqual(centroid(ring)[1], 2.0)
        self.assertAlmostEqual(abs(signed_area(ring)), 40.0)
        self.assertEqual(bounds([ring])["width"], 10)

    def test_triangulates_polygons_with_a_hole(self) -> None:
        outer = [(0, 0), (20, 0), (20, 20), (0, 20)]
        hole = [(5, 5), (5, 15), (15, 15), (15, 5)]
        triangles = triangulate([outer, hole])
        self.assertGreater(len(triangles), 4)
        triangle_area = sum(abs(signed_area(list(triangle))) for triangle in triangles)
        self.assertAlmostEqual(triangle_area, 300.0, places=5)

    def test_minimum_area_rectangle(self) -> None:
        rectangle = minimum_area_rectangle([(0, 0), (10, 0), (10, 4), (0, 4)])
        self.assertIsNotNone(rectangle)
        self.assertAlmostEqual(rectangle["width"] * rectangle["depth"], 40.0, places=5)

    def test_origin_derivation(self) -> None:
        self.assertEqual(derive_origin({"origin": ORIGIN}).as_dict(), ORIGIN)


class AuthorizationTests(unittest.TestCase):
    def test_authorized_interior_requires_and_receives_document(self) -> None:
        scene = build_scene(make_data())
        building = scene.buildings[0]
        self.assertTrue(building["interior"]["authorized"])
        self.assertEqual(building["interior"]["authorized_floors"], [0])
        self.assertEqual(building["floors"][0]["room_count"], 1)
        self.assertIn("interiors", {part.layer for part in scene.graph.parts})
        self.assertEqual(building["floors"][0]["document_ref"], "docs/authorized_plan.json")

    def test_unauthorized_rooms_are_ignored_and_marked_unknown(self) -> None:
        scene = build_scene(make_data(make_building(authorized=False)))
        building = scene.buildings[0]
        self.assertFalse(building["interior"]["authorized"])
        self.assertEqual(building["floors"][0]["plan_status"], "unauthorized")
        self.assertEqual(building["floors"][0]["rooms"], [])
        self.assertNotIn("interiors", {part.layer for part in scene.graph.parts})
        self.assertTrue(any("ignored" in warning.lower() for warning in scene.warnings))

    def test_authorized_flag_without_a_document_is_insufficient(self) -> None:
        scene = build_scene(make_data(make_building(document_ref=None)))
        self.assertFalse(scene.buildings[0]["interior"]["authorized"])
        self.assertNotIn("interiors", {part.layer for part in scene.graph.parts})

    def test_sensitive_rooms_are_omitted(self) -> None:
        scene = build_scene(make_data(make_building(include_sensitive=True)))
        floor = scene.buildings[0]["floors"][0]
        names = [room["name"] for room in floor["rooms"]]
        self.assertIn("Reading Hall", names)
        self.assertNotIn("Security Office", names)
        self.assertTrue(any("sensitive" in warning.lower() for warning in scene.warnings))

    def test_missing_footprint_does_not_invent_geometry(self) -> None:
        scene = build_scene(make_data(make_building(footprint=None)))
        building = scene.buildings[0]
        self.assertFalse(building["has_geometry"])
        self.assertIsNone(building["centroid"])
        self.assertTrue(any("no usable footprint" in warning.lower() for warning in scene.warnings))

    def test_unknown_roof_generates_no_roof_surface(self) -> None:
        scene = build_scene(make_data(make_building(roof_type="unknown")))
        self.assertFalse(any(part.layer == "roofs" for part in scene.graph.parts))
        self.assertTrue(any("roof type is unknown" in warning.lower() for warning in scene.warnings))

    def test_building_uses_terrain_elevation(self) -> None:
        scene = build_scene(make_data())
        self.assertGreater(scene.buildings[0]["elevation_m"], 3.0)
        self.assertLess(scene.buildings[0]["elevation_m"], 4.6)

    def test_multi_line_paths_and_terrain_are_generated(self) -> None:
        scene = build_scene(make_data())
        self.assertTrue(any(part.layer == "paths" for part in scene.graph.parts))
        self.assertTrue(any(part.layer == "terrain" for part in scene.graph.parts))
        self.assertEqual(len(scene.paths_meta), 1)
        self.assertGreater(len(scene.terrain_meta["samples"]), 1)


class ExportTests(unittest.TestCase):
    def test_core_export_is_valid_and_contains_interiors(self) -> None:
        scene = build_scene(make_data(make_building(include_sensitive=True)))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            result = export_scene(scene, output, engine="core")
            self.assertTrue(result["validation"]["valid"])
            for name in (f"{scene.model_id}.glb", f"{scene.model_id}.gltf", "metadata.json", "geometry.json"):
                self.assertTrue((output / name).exists(), name)
            glb = validate_glb(output / f"{scene.model_id}.glb")
            gltf = validate_gltf(output / f"{scene.model_id}.gltf")
            self.assertTrue(glb["valid"])
            self.assertTrue(gltf["valid"])
            self.assertGreater(glb["triangles"], 10)
            metadata = json.loads((output / "metadata.json").read_text())
            geometry = json.loads((output / "geometry.json").read_text())
            self.assertTrue(validate_metadata_document(metadata)["valid"])
            self.assertTrue(validate_geometry_document(geometry, scene)["valid"])
            self.assertIn("interiors", metadata["included_layers"])
            self.assertNotIn("Security Office", (output / "metadata.json").read_text())
            self.assertEqual(geometry["buildings"][0]["floors"][0]["rooms"][0]["name"], "Reading Hall")
            room_polygon = geometry["buildings"][0]["floors"][0]["rooms"][0]["polygon_local"]
            self.assertGreaterEqual(len(room_polygon), 1)
            self.assertGreaterEqual(len(room_polygon[0]), 4)
            self.assertEqual(metadata["files"]["glb"], f"{scene.model_id}.glb")
            gltf_payload = json.loads((output / f"{scene.model_id}.gltf").read_text())
            self.assertTrue(gltf_payload["buffers"][0]["uri"].startswith("data:application/octet-stream;base64,"))
            primitive = gltf_payload["meshes"][0]["primitives"][0]
            index_accessor = gltf_payload["accessors"][primitive["indices"]]
            self.assertIn(index_accessor["componentType"], {5123, 5125})
            position_accessor = gltf_payload["accessors"][primitive["attributes"]["POSITION"]]
            if position_accessor["count"] <= 65535:
                self.assertEqual(index_accessor["componentType"], 5123)
            self.assertIn("optimization", gltf_payload["extras"])

    def test_glb_has_building_layer_and_floor_nodes(self) -> None:
        scene = build_scene(make_data())
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            export_scene(scene, output, engine="core")
            data = (output / f"{scene.model_id}.glb").read_bytes()
            json_length, _ = struct.unpack_from("<II", data, 12)
            payload = json.loads(data[20:20 + json_length].rstrip(b" \x00"))
            names = {node.get("name") for node in payload["nodes"]}
            self.assertIn("Building_library", names)
            self.assertIn("Walls_library", names)
            self.assertIn("Interior_library", names)
            self.assertIn("Floor_0_library", names)
            self.assertIn("Terrain", names)
            self.assertIn("Paths", names)
            self.assertTrue(payload["scenes"][0]["nodes"])

    def test_invalid_metadata_is_rejected(self) -> None:
        fixture = json.loads((ROOT / "samples" / "invalid_metadata.json").read_text())
        result = validate_metadata_document(fixture)
        self.assertFalse(result["valid"])
        self.assertTrue(result["errors"])

    def test_authorized_floor_without_document_fails_validation(self) -> None:
        scene = build_scene(make_data())
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            export_scene(scene, output, engine="core")
            metadata = json.loads((output / "metadata.json").read_text())
        metadata["buildings"][0]["floors"][0]["document_ref"] = None
        result = validate_metadata_document(metadata)
        self.assertFalse(result["valid"])
        self.assertTrue(any("document reference" in error for error in result["errors"]))

    def test_sample_fixture_builds_and_exports(self) -> None:
        data = load_input(ROOT / "samples" / "example_university_delhi.json")
        scene = build_scene(data, project_id="demo-example-university", model_id="demo-campus")
        self.assertEqual(len(scene.buildings), 10)
        self.assertEqual(sum(1 for building in scene.buildings if building["has_geometry"]), 9)
        library = next(building for building in scene.buildings if building["id"] == "library")
        self.assertTrue(library["interior"]["authorized"])
        with tempfile.TemporaryDirectory() as directory:
            result = export_scene(scene, Path(directory), engine="core")
            self.assertTrue(result["validation"]["valid"])
            self.assertGreater(result["bytes"]["glb"], 1000)


if __name__ == "__main__":
    unittest.main()
