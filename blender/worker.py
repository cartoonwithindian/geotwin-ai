#!/usr/bin/env python3
"""Backend-managed Blender worker entry point.

Agent 1 starts a configured ``BLENDER_RUNNER_COMMAND`` with these variables
(see ``docs/AGENT2_INTEGRATION.md``):

    GEOTWIN_GEOMETRY_SPEC   absolute path to geometry.json
    GEOTWIN_OUTPUT_PATH     path the worker must write (model.glb)
    GEOTWIN_MODEL_ID        model/job id
    GEOTWIN_PROJECT_ID      project id
    GEOTWIN_JOB_DIR         job directory

Run directly with ``python3 -m blender.worker`` after installing the backend, or
inside Blender with ``blender -b -P blender/worker.py``. The script exits non-zero
when the export is invalid, so the backend marks the job failed instead of
publishing a broken GLB.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blender.exporter import ExportError, export_scene
from blender.scene_builder import build_scene


def run(
    spec_path: Path,
    output_path: Path,
    *,
    project_id: str | None = None,
    model_id: str | None = None,
    engine: str = "core",
) -> int:
    import json

    data = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    scene = build_scene(
        data,
        project_id=project_id or data.get("project_id"),
        model_id=model_id or data.get("model_id"),
    )
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="geotwin-worker-") as directory:
        try:
            export = export_scene(scene, Path(directory), engine=engine)
        except ExportError as error:
            print(f"Export failed: {error}", file=sys.stderr)
            return 1
        produced = Path(export["files"]["glb"])
        shutil.copyfile(produced, output_path)
    if not output_path.is_file() or output_path.stat().st_size < 20:
        print("Worker did not produce a usable GLB.", file=sys.stderr)
        return 1
    print(f"Wrote {output_path} ({output_path.stat().st_size} bytes)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render an Agent 1 geometry spec into a GLB.")
    parser.add_argument("--input", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--project-id", default=None)
    parser.add_argument("--model-id", default=None)
    parser.add_argument("--engine", choices=["core", "auto", "blender"], default="core")
    args = parser.parse_args(argv)

    spec_path = args.input or _env_path("GEOTWIN_GEOMETRY_SPEC")
    output_path = args.output or _env_path("GEOTWIN_OUTPUT_PATH")
    if spec_path is None or output_path is None:
        parser.error(
            "Provide --input/--output or set GEOTWIN_GEOMETRY_SPEC and GEOTWIN_OUTPUT_PATH."
        )
    engine = args.engine
    if engine == "auto":
        try:
            import bpy  # noqa: F401

            engine = "blender"
        except ImportError:
            engine = "core"
    return run(
        spec_path,
        output_path,
        project_id=args.project_id or os.environ.get("GEOTWIN_PROJECT_ID"),
        model_id=args.model_id or os.environ.get("GEOTWIN_MODEL_ID"),
        engine=engine,
    )


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else None


if __name__ == "__main__":
    raise SystemExit(main())
