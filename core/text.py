"""Conservative text parsing for publicly documented facts.

Every parser returns ``(value, note)`` and returns ``None`` when the text is
ambiguous. Ambiguity is never resolved by guessing.
"""

from __future__ import annotations

import html
import re
from typing import Any

_DIGITS = re.compile(r"\d+(?:[.,]\d+)?")


def clean_text(value: str | None) -> str:
    """Strip HTML and normalise whitespace, preserving sentence text."""
    if not value:
        return ""
    text = re.sub(r"<script\b[^>]*>.*?</script>", " ", value, flags=re.I | re.S)
    text = re.sub(r"<style\b[^>]*>.*?</style>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def parse_height_m(value: str | int | float | None) -> tuple[float | None, str | None]:
    """Parse an explicit height (metres or feet). Ranges are rejected as ambiguous."""
    if value is None:
        return None, None
    if isinstance(value, (int, float)):
        if 0 < float(value) <= 1000:
            return round(float(value), 2), None
        return None, "Height outside the plausible range 0–1000 m."
    raw = str(value).strip().lower().replace(",", ".")
    if not raw:
        return None, None
    if re.search(r"\d\s*(?:-|–|to)\s*\d", raw):
        return None, f"Height range is ambiguous: {value!r}."
    match = re.search(r"(\d+(?:\.\d+)?)\s*(m|metres?|meters?|ft|feet|foot|')?", raw)
    if not match:
        return None, f"Could not parse height from {value!r}."
    number = float(match.group(1))
    unit = (match.group(2) or "m").lower()
    if unit in {"ft", "feet", "foot", "'"}:
        number *= 0.3048
    if not 0 < number <= 1000:
        return None, f"Height outside the plausible range 0–1000 m: {value!r}."
    return round(number, 2), None


def parse_floors(value: str | int | float | None) -> tuple[int | None, str | None]:
    """Parse an explicit storey count. Rejects ranges, lists and basement notation."""
    if value is None:
        return None, None
    if isinstance(value, bool):
        return None, f"Invalid floor data: {value!r}."
    if isinstance(value, (int, float)):
        number = int(value)
        if 1 <= number <= 300:
            return number, None
        return None, f"Floor count outside the plausible range 1–300: {value!r}."
    raw = str(value).strip().lower()
    if not raw:
        return None, None
    if re.search(r"\d\s*(?:-|–|;|,|&|/|to)\s*\d", raw):
        return None, f"Multiple/ambiguous floor values: {value!r}."
    if re.search(r"[bg]\s*\+|basement|mezzanine", raw):
        return None, f"Basement/mezzanine notation is ambiguous: {value!r}."
    match = re.search(r"(\d{1,3})\s*(?:storeys?|stories|floors?|levels?)?\b", raw)
    if not match:
        return None, f"Could not parse floors from {value!r}."
    number = int(match.group(1))
    if 1 <= number <= 300:
        return number, None
    return None, f"Floor count outside the plausible range 1–300: {value!r}."


def parse_year(value: str | int | None, *, minimum: int = 1500, maximum: int = 2100) -> int | None:
    if value is None:
        return None
    match = re.search(r"\b(1[5-9]\d{2}|20\d{2}|2100)\b", str(value))
    if not match:
        return None
    year = int(match.group(1))
    return year if minimum <= year <= maximum else None


def parse_number(value: str | int | float | None) -> float | None:
    if value is None:
        return None
    match = _DIGITS.search(str(value).replace(",", "."))
    if not match:
        return None
    return float(match.group(0))


def extract_documented_facts(text: str) -> list[dict[str, Any]]:
    """Extract a small set of explicit architectural facts with the exact snippet.

    Only patterns that clearly state a fact are accepted. The caller attaches a
    source and marks these as at most "estimated" unless the source is an
    authorized document.
    """
    text = clean_text(text)
    if not text:
        return []
    facts: list[dict[str, Any]] = []
    seen: set[tuple[str, Any]] = set()

    def add(field: str, value: Any, match: re.Match[str], confidence: float) -> None:
        key = (field, value)
        if key in seen:
            return
        seen.add(key)
        start, end = max(0, match.start() - 120), min(len(text), match.end() + 120)
        facts.append(
            {
                "field": field,
                "value": value,
                "snippet": text[start:end].strip(),
                "confidence": confidence,
            }
        )

    for match in re.finditer(
        r"\b(?:has|with|comprises?|comprising|consists? of|total of)?\s*"
        r"(\d{1,3})[\s-]+(?:storeys?|stories|floors?|levels?)\b",
        text,
        flags=re.I,
    ):
        value, note = parse_floors(match.group(1))
        if value is not None:
            add("floors", value, match, 0.55 if "has" in match.group(0).lower() else 0.45)

    for match in re.finditer(
        r"\b(?:height|tall|stands?|rises?)\b[^.\n]{0,40}?"
        r"(\d+(?:\.\d+)?)\s*(?:m|metres?|meters?|ft|feet)\b",
        text,
        flags=re.I,
    ):
        value, note = parse_height_m(match.group(0))
        if value is not None:
            add("height_meters", value, match, 0.6)

    for match in re.finditer(
        r"\b(?:built|constructed|completed|opened|established|founded)\b"
        r"[^.\n]{0,30}?\b(1[5-9]\d{2}|20\d{2}|2100)\b",
        text,
        flags=re.I,
    ):
        add("year_built", int(match.group(1)), match, 0.5)

    for match in re.finditer(
        r"\b(?:architect|designed by)\b[^.\n]{0,20}?"
        r"((?:[A-Z][\w&.'-]+(?:\s+(?:of|and|de|van|von|al|bin|&))?\s*){1,6})",
        text,
    ):
        name = re.sub(r"\s+", " ", match.group(1)).strip(" .,-&")
        if 2 <= len(name) <= 80 and len(name.split()) <= 6:
            add("architect", name, match, 0.5)

    return facts


def parse_room_schedule(text: str) -> list[dict[str, Any]]:
    """Extract only explicitly dimensioned rooms from a floor-plan text layer.

    Accepted line patterns (case-insensitive):
      ``101 Lecture Hall 85.5 m2``
      ``Room 101 — Office — 6.0 x 4.5 m``
    A room without an explicit label AND an area/dimension is not emitted.
    """
    rooms: list[dict[str, Any]] = []
    for raw_line in re.split(r"[\r\n]+", text):
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line or len(line) > 220:
            continue
        match = re.match(
            r"^(?:room\s*)?([A-Za-z]?\d{1,4}[A-Za-z]?)\s*[—:-]\s*([A-Za-z][A-Za-z /&'-]{1,60})"
            r"\s*[—:-]\s*(.+)$",
            line,
            flags=re.I,
        )
        if not match:
            match = re.match(
                r"^([A-Za-z]?\d{1,4}[A-Za-z]?)\s+([A-Za-z][A-Za-z /&'-]{1,60}?)\s+"
                r"((?:\d+(?:\.\d+)?)\s*(?:m2|m²|sq\.? ?m))$",
                line,
                flags=re.I,
            )
        if not match:
            continue
        room_id, label, measurement = match.group(1), match.group(2).strip(), match.group(3).strip()
        area = None
        dimensions = None
        area_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:m2|m²|sq\.? ?m)\b", measurement, flags=re.I)
        dim_match = re.search(
            r"(\d+(?:\.\d+)?)\s*(?:m|metres?)?\s*[x×]\s*(\d+(?:\.\d+)?)\s*(?:m|metres?)?",
            measurement,
            flags=re.I,
        )
        if area_match:
            area = float(area_match.group(1))
        if dim_match:
            dimensions = [float(dim_match.group(1)), float(dim_match.group(2))]
        if area is None and dimensions is None:
            continue
        if area is not None and not 0 < area < 100_000:
            continue
        rooms.append(
            {
                "room_id": room_id,
                "label": label,
                "area_m2": area,
                "dimensions_m": dimensions,
                "snippet": line,
            }
        )
    return rooms
