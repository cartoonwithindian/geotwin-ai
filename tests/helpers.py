"""Reusable builders for tests (GLB, PDF, database seeds)."""

from __future__ import annotations

import json
import struct
from typing import Any
from uuid import uuid4

from core.time import utcnow
from database.models import Building, Location, ModelJob, Project
from database.session import session_scope

ORIGIN_LAT = 51.5000
ORIGIN_LON = -0.1200

FOOTPRINT = {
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


def make_pdf(body: str = "GeoTwin authorized document") -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"
        + body.encode("utf-8")
        + b"\ntrailer\n<<>>\n%%EOF\n"
    )


def make_glb(*, valid: bool = True, bin_bytes: bytes = b"\x00\x00\x00\x00") -> bytes:
    """Build a minimal self-contained glTF 2.0 binary container."""
    document: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "geotwin-tests"},
        "buffers": [{"byteLength": len(bin_bytes)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(bin_bytes)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
        "scene": 0,
        "materials": [{}],
    }
    if not valid:
        document = {"asset": {"version": "1.0"}}
    json_bytes = json.dumps(document, separators=(",", ":")).encode("utf-8")
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    padded_bin = bin_bytes + b"\x00" * ((4 - len(bin_bytes) % 4) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(padded_bin)
    header = struct.pack("<4sII", b"glTF", 2, total)
    json_header = struct.pack("<II", len(json_bytes), 0x4E4F534A)
    bin_header = struct.pack("<II", len(padded_bin), 0x004E4942)
    return header + json_header + json_bytes + bin_header + padded_bin


def create_project_record(*, status: str = "created") -> str:
    project_id = str(uuid4())
    with session_scope() as session:
        session.add(
            Project(
                id=project_id,
                name="Test University",
                query="Test University",
                description="Seeded by tests",
                status=status,
                stage="queued",
                research_progress=0,
            )
        )
    return project_id


def seed_location_and_building(project_id: str) -> tuple[str, str]:
    location_id = str(uuid4())
    building_id = str(uuid4())
    with session_scope() as session:
        session.add(
            Location(
                id=location_id,
                project_id=project_id,
                name="Test University",
                display_name="Test University, London",
                query="Test University",
                latitude=ORIGIN_LAT,
                longitude=ORIGIN_LON,
                address={"city": "London"},
                bbox=[-0.121, 51.499, -0.119, 51.501],
                confidence=0.8,
                attributions=["© OpenStreetMap contributors"],
                roads=[],
            )
        )
        session.flush()
        session.add(
            Building(
                id=building_id,
                project_id=project_id,
                location_id=location_id,
                osm_type="way",
                osm_id=1,
                osm_ref="way/1",
                name="Main Hall",
                building_type="university",
                footprint=FOOTPRINT,
                latitude=ORIGIN_LAT,
                longitude=ORIGIN_LON,
                floors=4,
                height_meters=None,
                floor_information={
                    "verified": False,
                    "status": "estimated",
                    "source": "https://www.openstreetmap.org/way/1",
                    "sources": ["https://www.openstreetmap.org/way/1"],
                    "notes": "Mapped OSM building:levels value.",
                },
                height_information={
                    "verified": False,
                    "status": "unknown",
                    "source": None,
                    "sources": [],
                    "notes": "No height mapped in OSM.",
                },
                attributes={"osm_tags": {"building": "university", "building:levels": "4"}},
                architectural_documents=[],
                provenance={"claims": [], "sources": [], "warnings": []},
                confidence=0.7,
            )
        )
    return location_id, building_id


def seed_model_job(project_id: str, *, status: str = "awaiting_worker") -> str:
    job_id = str(uuid4())
    with session_scope() as session:
        session.add(
            ModelJob(
                id=job_id,
                project_id=project_id,
                status=status,
                progress=40,
                stage="awaiting_worker",
                options={},
                warnings=[],
                created_at=utcnow(),
            )
        )
    return job_id
