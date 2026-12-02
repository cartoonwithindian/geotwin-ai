#!/usr/bin/env python3
"""CLI for the GeoTwin geometry pipeline.

Examples:
    python -m blender.generate --input samples/example_university_delhi.json \
        --output frontend/public/models/demo \
        --project-id demo-example-university --model-id demo-campus

Inside Blender:
    blender -b -P blender/run_blender.py -- \
        --input samples/example_university_delhi.json \
        --output frontend/public/models/demo \
        --project-id demo-example-university --model-id demo-campus --engine blender
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blender.exporter import ExportError, export_scene
from blender.scene_builder import build_scene, load_input


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a GeoTwin GLB/glTF campus export.")
    parser.add_argument("--input", required=True, type=Path, help="Researched GeoJSON/provenance JSON.")
    parser.add_argument("--output", required=True, type=Path, help="Directory for model exports.")
    parser.add_argument("--project-id", default=None)
    parser.add_argument("--model-id", default=None)
    parser.add_argument("--engine", choices=["core", "blender", "auto"], default="auto")
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    data = load_input(args.input)
    scene = build_scene(data, project_id=args.project_id, model_id=args.model_id)
    engine = args.engine
    if engine == "auto":
        try:
            import bpy  # noqa: F401

            engine = "blender"
        except ImportError:
            engine = "core"
    if engine == "blender":
        try:
            import bpy  # noqa: F401
        except ImportError:
            print(
                "Blender was requested but bpy is not importable. Run this command with:\n"
                "  blender -b -P blender/run_blender.py -- ...\n"
                "or pass --engine core.",
                file=sys.stderr,
            )
            return 2
    try:
        export = export_scene(scene, args.output, engine=engine)
    except ExportError as error:
        print(f"Export failed: {error}", file=sys.stderr)
        return 1
    if not args.quiet:
        summary = {
            "model_id": scene.model_id,
            "engine": engine,
            "buildings": len(scene.buildings),
            "warnings": len(scene.warnings),
            "files": export["files"],
            "bytes": export["bytes"],
            "validation": export["validation"].get("valid"),
            "stats": scene.graph.stats(),
        }
        print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
