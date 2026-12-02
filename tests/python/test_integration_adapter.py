"""Tests for Agent 1's geometry specification handoff and the worker entrypoint."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from blender.exporter import export_scene
from blender.glb_writer import validate_glb
from blender.scene_builder import build_scene
from blender.worker import run


def _ring(cx: float = 0.0, cz: float = 0.0, size: float = 10.0) -> list[list[float]]:
    return [
        [cx - size, cz - size],
        [cx + size, cz - size],
        [cx + size, cz + size],
        [cx - size, cz + size],
        [cx - size, cz - size],
    ]


def _spec() -> dict:
    return {
        "schema_version": "1.0.0",
        "model_id": "integration-model",
        "project_id": "integration-project",
        "crs": {"origin": {"latitude": 28.6, "longitude": 77.2}},
        "location": {
            "name": "Example University",
            "display_name": "Example University, Delhi",
            "latitude": 28.6,
            "longitude": 77.2,
        },
        "buildings": [
            {
                "building_id": "documented",
                "name": "Documented Hall",
                "footprint_enu": [_ring(0, 0)],
                "height_meters": 12.0,
                "height_status": "verified",
                "floors": 3,
                "floor_status": "verified",
                "confidence": 0.8,
            },
            {
                "building_id": "unknown-height",
                "name": "Unknown Height",
                "footprint_enu": [_ring(40, 0)],
                "height_meters": None,
                "height_status": "unknown",
                "floors": None,
                "floor_status": "unknown",
                "confidence": 0.3,
                "interior": [
                    {
                        "document_id": "doc-1",
                        "filename": "plan.pdf",
                        "placement": "unplaced",
                        "rooms": [{"label": "Room A"}],
                        "corridors": [],
                        "warnings": [],
                    }
                ],
            },
            {
                "building_id": "estimated-height",
                "name": "Estimated Height",
                "footprint_geojson": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [77.2, 28.6],
                            [77.201, 28.6],
                            [77.201, 28.601],
                            [77.2, 28.601],
                            [77.2, 28.6],
                        ]
                    ],
                },
                "height_meters": None,
                "estimated_height_meters": 8.0,
                "height_estimation_basis": "ESTIMATE ONLY: 2 storeys x 4 m.",
                "floors": 2,
                "floor_status": "estimated",
            },
        ],
        "roads": [
            {
                "name": "College Road",
                "highway": "primary",
                "geometry_geojson": {
                    "type": "LineString",
                    "coordinates": [[77.19, 28.6], [77.21, 28.6]],
                },
            }
        ],
    }


class GeometrySpecAdapterTests(unittest.TestCase):
    def test_reads_documented_fields_without_inventing_heights_or_floors(self) -> None:
        scene = build_scene(_spec())
        by_id = {building["id"]: building for building in scene.buildings}

        documented = by_id["documented"]
        self.assertEqual(documented["height_m"], 12.0)
        self.assertEqual(documented["floors_total"], 3)
        self.assertEqual(documented["floors_documented"], 3)

        unknown = by_id["unknown-height"]
        self.assertIsNone(unknown["height_m"])
        self.assertTrue(unknown["height_unknown"])
        self.assertIsNone(unknown["floors_total"])
        self.assertEqual(unknown["mesh_part_count"], 1)
        self.assertEqual(len(unknown["interior_documents"]), 1)

        estimated = by_id["estimated-height"]
        self.assertEqual(estimated["height_m"], 8.0)
        self.assertTrue(estimated["height_estimated"])
        self.assertIn("ESTIMATE ONLY", " ".join(estimated["warnings"]))

    def test_unplaced_interiors_are_not_positioned(self) -> None:
        scene = build_scene(_spec())
        self.assertNotIn("interiors", {part.layer for part in scene.graph.parts})
        unknown = next(building for building in scene.buildings if building["id"] == "unknown-height")
        self.assertEqual(unknown["interior"]["room_count"], 0)
        self.assertTrue(any("unplaced" in warning for warning in scene.warnings))

    def test_enu_footprints_map_to_local_south_axis(self) -> None:
        scene = build_scene(_spec())
        documented = next(building for building in scene.buildings if building["id"] == "documented")
        ring = documented["footprint_local"][0][0]
        self.assertEqual(ring[0], [-10.0, 10.0])

    def test_adapted_scene_exports_a_valid_glb(self) -> None:
        scene = build_scene(_spec())
        with tempfile.TemporaryDirectory() as directory:
            result = export_scene(scene, Path(directory), engine="core")
            self.assertTrue(result["validation"]["valid"])
            self.assertTrue(validate_glb(Path(result["files"]["glb"]))["valid"])


class WorkerTests(unittest.TestCase):
    def test_worker_reads_env_contract_and_writes_model_glb(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec_path = Path(directory) / "geometry.json"
            spec_path.write_text(json.dumps(_spec()), encoding="utf-8")
            output_path = Path(directory) / "model.glb"
            exit_code = run(
                spec_path,
                output_path,
                project_id="integration-project",
                model_id="integration-model",
                engine="core",
            )
            self.assertEqual(exit_code, 0)
            self.assertTrue(output_path.is_file())
            self.assertTrue(validate_glb(output_path)["valid"])


if __name__ == "__main__":
    unittest.main()
