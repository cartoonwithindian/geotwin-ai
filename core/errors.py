"""Typed application errors mapped to consistent HTTP responses."""

from __future__ import annotations

from typing import Any


class GeoTwinError(Exception):
    """Base error with a stable machine-readable code and HTTP status."""

    code = "internal_error"
    status_code = 500

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": {"code": self.code, "message": self.message}
        }
        if self.details:
            payload["error"]["details"] = self.details
        return payload


class NotFoundError(GeoTwinError):
    code = "not_found"
    status_code = 404


class UnauthorizedError(GeoTwinError):
    code = "unauthorized"
    status_code = 401


class ForbiddenError(GeoTwinError):
    code = "forbidden"
    status_code = 403


class InvalidInputError(GeoTwinError):
    code = "invalid_input"
    status_code = 422


class StateConflictError(GeoTwinError):
    code = "state_conflict"
    status_code = 409


class PayloadTooLargeError(GeoTwinError):
    code = "payload_too_large"
    status_code = 413


class UnsupportedMediaTypeError(GeoTwinError):
    code = "unsupported_media_type"
    status_code = 415


class RateLimitedError(GeoTwinError):
    code = "rate_limited"
    status_code = 429


class UpstreamSourceError(GeoTwinError):
    """A permitted external source failed. The pipeline records this and may
    continue with partial results; it must never invent data to compensate."""

    code = "upstream_source_error"
    status_code = 502


class SourceUnavailableError(UpstreamSourceError):
    code = "source_unavailable"


class OfflineModeError(GeoTwinError):
    code = "offline_mode"
    status_code = 503


class ConfigurationError(GeoTwinError):
    code = "configuration_error"
    status_code = 503


class StorageError(GeoTwinError):
    code = "storage_error"
    status_code = 500
