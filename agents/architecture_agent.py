"""Authorized architectural document processing.

PDFs are supplied by the project owner. Text is extracted locally with pypdf.
No OCR is attempted, no scanned drawing is interpreted, and facts are only
attached to a building when the document is explicitly linked to that building
or names it unambiguously.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from core.config import Settings
from core.domain import BuildingRef, Claim, DocumentFacts, ResearchBundle, SourceRecord
from core.errors import InvalidInputError
from core.security import ensure_within
from core.text import parse_floors, parse_height_m, parse_room_schedule, parse_year
from database.models import ArchitecturalDocument

logger = logging.getLogger(__name__)

MAX_PAGES = 200
MAX_TEXT_CHARS = 2_000_000


@dataclass
class DocumentUpdate:
    document_id: str
    status: str
    page_count: int | None = None
    facts: DocumentFacts | None = None
    error: str | None = None


@dataclass
class ArchitectureResult:
    bundle: ResearchBundle = field(default_factory=ResearchBundle)
    updates: list[DocumentUpdate] = field(default_factory=list)
    building_documents: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


class ArchitectureAgent:
    name = "architecture"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def process_documents(
        self,
        project_id: str,
        documents: list[ArchitecturalDocument],
        buildings: list[BuildingRef],
    ) -> ArchitectureResult:
        result = ArchitectureResult()
        buildings_by_id = {building.building_id: building for building in buildings}
        for document in documents:
            try:
                update = await self._process_one(
                    project_id, document, buildings, buildings_by_id, result
                )
            except Exception as exc:
                logger.exception("Document processing failed for %s", document.id)
                update = DocumentUpdate(
                    document_id=document.id,
                    status="failed",
                    page_count=document.page_count,
                    error=str(exc)[:2000],
                )
                result.bundle.warnings.append(
                    f"Document '{document.filename}' could not be processed: {exc}"
                )
            result.updates.append(update)
        return result

    async def _process_one(
        self,
        project_id: str,
        document: ArchitecturalDocument,
        buildings: list[BuildingRef],
        buildings_by_id: dict[str, BuildingRef],
        result: ArchitectureResult,
    ) -> DocumentUpdate:
        if document.content_type != "application/pdf" and not document.filename.lower().endswith(
            ".pdf"
        ):
            return DocumentUpdate(
                document_id=document.id,
                status="unsupported",
                error="Only PDF architectural documents are text-extracted.",
            )
        path = ensure_within(self.settings.data_dir, Path(document.storage_path))
        if not path.exists():
            return DocumentUpdate(
                document_id=document.id, status="failed", error="Stored file is missing."
            )
        page_texts, page_count = await asyncio.to_thread(_extract_text, path)
        facts = DocumentFacts(
            document_id=document.id,
            filename=document.filename,
            page_count=page_count,
            sha256=document.sha256,
            text_extracted=any(text.strip() for text in page_texts),
        )
        source = SourceRecord(
            kind="document",
            url=f"{self.settings.public_base_url.rstrip('/')}/api/v1/projects/{project_id}/documents/{document.id}/download",
            title=f"Authorized document: {document.filename}"[:500],
            publisher="Project owner upload",
            license="Authorized project document",
            attribution=f"Uploaded document: {document.filename}",
            reliability=0.95,
            metadata={
                "document_id": document.id,
                "sha256": document.sha256,
                "content_type": document.content_type,
                "size_bytes": document.size_bytes,
                "page_count": page_count,
            },
        )
        result.bundle.sources.append(source)

        explicit_name = _find_building_name(page_texts)
        facts.building_name = explicit_name
        target: BuildingRef | None = None
        if document.building_id and document.building_id in buildings_by_id:
            target = buildings_by_id[document.building_id]
        elif explicit_name:
            normalized = _norm(explicit_name)
            exact = [
                building
                for building in buildings
                if building.name and _norm(building.name) == normalized
            ]
            if len(exact) == 1:
                target = exact[0]

        collected: dict[tuple[str, str], Claim] = {}
        for page_number, text in enumerate(page_texts, start=1):
            if not text:
                continue
            if not facts.text_extracted:
                continue
            room_rows = parse_room_schedule(text)
            for room in room_rows:
                room["page"] = page_number
                facts.rooms.append(room)
            for label in _find_floor_labels(text):
                if label not in facts.floor_labels:
                    facts.floor_labels.append(label)
            for fact in _extract_labeled_facts(text):
                field_name, value, snippet = fact["field"], fact["value"], fact["snippet"]
                if field_name == "floors" and facts.floors is None:
                    facts.floors = int(value)
                elif field_name == "height_meters" and facts.height_meters is None:
                    facts.height_meters = float(value)
                elif field_name == "architect" and facts.architect is None:
                    facts.architect = str(value)[:200]
                elif field_name == "year_built" and facts.year_built is None:
                    facts.year_built = int(value)
                if target is None:
                    continue
                key = (field_name, str(value))
                if key in collected:
                    continue
                claim = Claim(
                    subject_type="building",
                    subject_id=target.building_id,
                    field=field_name,
                    value=value,
                    status="verified",
                    confidence=0.92,
                    source_ids=[source.source_id],
                    snippet=snippet[:1000],
                    notes=f"Authorized document '{document.filename}', page {page_number}.",
                )
                collected[key] = claim
                result.bundle.claims.append(claim)
                facts.claims.append(claim)

        if facts.rooms:
            facts.room_count = len(facts.rooms)
            facts.dimensions = [
                {
                    "room_id": room.get("room_id"),
                    "label": room.get("label"),
                    "width_m": (room.get("dimensions_m") or [None, None])[0],
                    "height_m": (room.get("dimensions_m") or [None, None])[1],
                    "area_m2": room.get("area_m2"),
                    "page": room.get("page"),
                }
                for room in facts.rooms
            ]
        if facts.floors is None and facts.floor_labels:
            result.bundle.warnings.append(
                f"Document '{document.filename}' contains floor labels "
                f"({', '.join(facts.floor_labels[:8])}) but no explicit total floor count. "
                "A count was not inferred."
            )
        if not facts.text_extracted:
            result.bundle.warnings.append(
                f"Document '{document.filename}' has no extractable text; it may be a scan. "
                "No OCR or visual inference was performed."
            )
        if target is None and any(
            value is not None for value in (facts.floors, facts.height_meters)
        ):
            result.bundle.warnings.append(
                f"Document '{document.filename}' contains building dimensions but is not linked "
                "to a specific building; values were not applied. Re-upload with a building_id "
                "or ensure the document names the building exactly."
            )
        if target is not None:
            result.building_documents.setdefault(target.building_id, []).append(
                {
                    "document_id": document.id,
                    "filename": document.filename,
                    "content_sha256": document.sha256,
                    "url": source.url,
                }
            )
            if facts.building_name is None:
                facts.building_name = target.name
        status = "processed" if facts.text_extracted else "processed_no_text"
        result.bundle.documents_processed += 1
        return DocumentUpdate(
            document_id=document.id,
            status=status,
            page_count=page_count,
            facts=facts,
        )


def _extract_text(path: Path) -> tuple[list[str], int]:
    reader = PdfReader(str(path), strict=False)
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:
            raise InvalidInputError(
                "Encrypted PDF cannot be processed without a password."
            ) from exc
    pages = list(reader.pages[:MAX_PAGES])
    texts: list[str] = []
    total_chars = 0
    for page in pages:
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        total_chars += len(text)
        if total_chars > MAX_TEXT_CHARS:
            text = text[: max(0, MAX_TEXT_CHARS - (total_chars - len(text)))]
        texts.append(text)
    return texts, len(reader.pages)


def _extract_labeled_facts(text: str) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for raw_line in re.split(r"[\r\n]+", text):
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line or len(line) > 300:
            continue
        floors = re.search(
            r"\b(?:total\s+)?(?:number\s+of\s+)?(?:floors?|storeys?|stories)\s*[:\-]\s*(\d{1,3})\b",
            line,
            flags=re.I,
        )
        if floors:
            value, _ = parse_floors(floors.group(1))
            if value is not None:
                output.append({"field": "floors", "value": value, "snippet": line})
        height = re.search(
            r"\b(?:building\s+)?height(?:\s+above\s+grade)?\s*[:\-]\s*"
            r"(\d+(?:\.\d+)?\s*(?:m|metres?|meters?|ft|feet|foot))\b",
            line,
            flags=re.I,
        )
        if height:
            value, _ = parse_height_m(height.group(1))
            if value is not None:
                output.append({"field": "height_meters", "value": value, "snippet": line})
        architect = re.search(r"\barchitect(?:s)?\s*[:\-]\s*(.{2,120})", line, flags=re.I)
        if architect:
            value = architect.group(1).strip(" .;,")
            if value and not re.search(r"[<>]", value):
                output.append({"field": "architect", "value": value, "snippet": line})
        year = re.search(
            r"\b(?:year\s+(?:built|completed|opened)|built|completed|opened)\s*[:\-]\s*(\d{4})\b",
            line,
            flags=re.I,
        )
        if year:
            value = parse_year(year.group(1))
            if value is not None:
                output.append({"field": "year_built", "value": value, "snippet": line})
    return output


def _find_building_name(page_texts: list[str]) -> str | None:
    for text in page_texts[:3]:
        for raw_line in re.split(r"[\r\n]+", text):
            line = re.sub(r"\s+", " ", raw_line).strip()
            match = re.match(
                r"^(?:building|project)\s*(?:name)?\s*[:\-]\s*(.{2,160})$", line, flags=re.I
            )
            if match:
                value = match.group(1).strip(" .;,")
                if 2 <= len(value) <= 160:
                    return value
    return None


def _find_floor_labels(text: str) -> list[str]:
    labels: list[str] = []
    for match in re.finditer(r"\b(?:floor|level)\s+([A-Z0-9]{1,3})\b", text, flags=re.I):
        label = match.group(1).upper()
        if label in {"PLAN", "PLANS", "AREA"}:
            continue
        if label not in labels:
            labels.append(label)
    return labels


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()
