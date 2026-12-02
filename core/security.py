"""Authentication and input-sanitisation helpers.

Write operations are protected by an API key. The browser sends either
``Authorization: Bearer <key>`` or ``X-API-Key: <key>``. Keys are compared in
constant time and never logged.
"""

from __future__ import annotations

import re
import secrets
from pathlib import Path

from core.config import Settings
from core.errors import ConfigurationError, UnauthorizedError

_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._ -]+")


def extract_api_key(authorization: str | None, x_api_key: str | None) -> str | None:
    """Extract an API key from common headers without trusting malformed input."""
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    if authorization:
        scheme, _, credential = authorization.partition(" ")
        if scheme.lower() == "bearer" and credential.strip():
            return credential.strip()
    return None


def verify_api_key(provided: str | None, settings: Settings) -> None:
    """Raise when the provided key is missing or does not match the configured key.

    In local development an explicit ``GEOTWIN_ALLOW_INSECURE_DEV=true`` permits
    unauthenticated writes; production startup forbids that combination.
    """
    if settings.api_key is None:
        if settings.allow_insecure_dev:
            return
        raise ConfigurationError(
            "Write authentication is not configured. Set GEOTWIN_API_KEY."
        )
    if not provided:
        raise UnauthorizedError("Missing API key for a protected operation.")
    expected = settings.api_key.get_secret_value()
    if not secrets.compare_digest(provided, expected):
        raise UnauthorizedError("Invalid API key.")


def sanitize_filename(filename: str, *, fallback: str = "upload.pdf") -> str:
    """Return a safe basename with no directories or control characters."""
    basename = Path(filename or "").name.strip()
    basename = _SAFE_FILENAME.sub("_", basename).strip(" .")
    if not basename:
        basename = fallback
    return basename[:180]


def ensure_within(base: Path, candidate: Path) -> Path:
    """Resolve ``candidate`` and ensure it stays inside ``base`` (path traversal)."""
    base_resolved = base.resolve()
    candidate_resolved = candidate.resolve()
    if candidate_resolved != base_resolved and base_resolved not in candidate_resolved.parents:
        raise UnauthorizedError("Path escapes its permitted storage directory.")
    return candidate_resolved
