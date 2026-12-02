"""Logging setup with request correlation ids and secret-safe formatting."""

from __future__ import annotations

import contextvars
import logging
import re
import sys
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)

_SECRET_PATTERNS = (
    re.compile(r"(gh[pousr]_[A-Za-z0-9]{10,})"),
    re.compile(r"(github_pat_[A-Za-z0-9_]{10,})"),
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
)


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub("<redacted>", text)
        return text


def configure_logging(level: str = "INFO") -> None:
    """Configure a single stdout handler; idempotent for test reloads."""
    root = logging.getLogger()
    if getattr(root, "_geotwin_configured", False):
        root.setLevel(level)
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_RequestIdFilter())
    handler.setFormatter(
        _RedactingFormatter(
            "%(asctime)s %(levelname)-8s [%(request_id)s] %(name)s: %(message)s"
        )
    )
    root.handlers = [handler]
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    root._geotwin_configured = True  # type: ignore[attr-defined]


def redact_url(url: str) -> str:
    """Remove credential-like query parameters before logging a URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    sensitive = {"key", "api_key", "apikey", "token", "access_token", "secret"}
    query = [
        (k, "<redacted>" if k.lower() in sensitive else v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def log_event(logger: logging.Logger, event: str, **fields: Any) -> None:
    """Log a structured key/value event without dumping request bodies."""
    safe = " ".join(f"{key}={value!r}" for key, value in fields.items())
    logger.info("%s %s", event, safe)
