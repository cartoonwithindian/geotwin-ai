"""Pure-Python geometry primitives used by both the core exporter and Blender.

The modules in this package intentionally avoid importing ``bpy`` at import time.
This lets the geometry engine run in CI and in a lightweight worker, while the
same mesh parts can be handed to Blender for advanced authoring.
"""
