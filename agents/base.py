"""Shared agent helpers."""

from __future__ import annotations

import logging
from typing import Any

from core.config import Settings
from core.domain import SourceRecord
from core.provenance import attribution_for, reliability_for


class BaseAgent:
    """Common logging/source helpers. Agents do not write to the database."""

    name = "base"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.logger = logging.getLogger(f"agents.{self.name}")

    def source(
        self,
        *,
        kind: str,
        url: str,
        title: str,
        publisher: str | None = None,
        license: str | None = None,
        attribution: str | None = None,
        metadata: dict[str, Any] | None = None,
        reliability: float | None = None,
    ) -> SourceRecord:
        return SourceRecord(
            kind=kind,  # type: ignore[arg-type]
            url=url[:2000],
            title=title[:500],
            publisher=publisher[:300] if publisher else None,
            license=license,
            attribution=attribution or attribution_for(kind),
            metadata=metadata or {},
            reliability=reliability if reliability is not None else reliability_for(kind),
        )
