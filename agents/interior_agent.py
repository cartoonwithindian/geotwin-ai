"""Interior geometry from authorized floor plans.

Only explicitly dimensioned rooms are turned into rectangles. Placement, corridor
layout and unlisted rooms are NOT inferred. Security-sensitive internal layouts
are never guessed from photographs or public sources.
"""

from __future__ import annotations

from typing import Any

from core.domain import DocumentFacts


class InteriorAgent:
    name = "interior"

    def build_spec(self, facts: DocumentFacts) -> dict[str, Any]:
        rooms: list[dict[str, Any]] = []
        corridors: list[dict[str, Any]] = []
        warnings: list[str] = []
        for room in facts.rooms:
            label = str(room.get("label") or "Room")
            dimensions = room.get("dimensions_m")
            area = room.get("area_m2")
            entry: dict[str, Any] = {
                "room_id": room.get("room_id"),
                "label": label,
                "area_m2": area,
                "dimensions_m": dimensions,
                "source_document_id": facts.document_id,
                "source_page": room.get("page"),
                "geometry_enu": None,
                "placement": "unplaced",
                "dimension_status": "verified" if dimensions or area else "unknown",
                "notes": (
                    "Dimensions explicitly listed in the authorized document."
                    if dimensions or area
                    else "No dimensions stated."
                ),
            }
            if dimensions and len(dimensions) == 2:
                width, height = float(dimensions[0]), float(dimensions[1])
                if width > 0 and height > 0:
                    entry["geometry_enu"] = [
                        [0.0, 0.0],
                        [width, 0.0],
                        [width, height],
                        [0.0, height],
                        [0.0, 0.0],
                    ]
                    entry["area_derived_m2"] = round(width * height, 2)
                    entry["notes"] = (
                        "Rectangle from explicitly listed dimensions; position on the floor "
                        "is not documented and remains unplaced."
                    )
            elif area and area > 0:
                warnings.append(
                    f"Room {room.get('room_id')} has an area but no dimensions; no rectangle "
                    "was invented."
                )
            if any(word in label.lower() for word in ("corridor", "hallway", "passage")):
                corridors.append(entry)
            else:
                rooms.append(entry)

        if not facts.rooms:
            warnings.append(
                "No explicitly dimensioned room schedule was found in the document; "
                "no interior geometry was generated."
            )
        else:
            warnings.append(
                "Room rectangles are unplaced. A verified room graph/coordinates is required "
                "before publishing an interior layout; corridors are never inferred."
            )
        if facts.rooms and not any(room.get("dimensions_m") for room in facts.rooms):
            warnings.append("Rooms lack stated dimensions; only areas were retained.")
        return {
            "document_id": facts.document_id,
            "filename": facts.filename,
            "floor_labels": facts.floor_labels[:50],
            "rooms": rooms,
            "corridors": corridors,
            "placement": "unplaced" if rooms or corridors else "unavailable",
            "dimension_policy": (
                "Only dimensions explicitly present in authorized documents are preserved. "
                "Estimated dimensions are labelled; no security-sensitive layout is inferred."
            ),
            "warnings": warnings,
        }
