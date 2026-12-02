"""Blender entry point.

Run headless with:
    blender -b -P blender/run_blender.py -- \
        --input samples/example_university_delhi.json \
        --output frontend/public/models/demo \
        --project-id demo-example-university \
        --model-id demo-campus --engine blender
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from blender.generate import main  # noqa: E402


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--" in args:
        args = args[args.index("--") + 1:]
    raise SystemExit(main(args))
