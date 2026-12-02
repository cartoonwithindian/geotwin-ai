"""Application configuration loaded from environment variables.

Secrets live only in the process environment. Nothing in this module is exposed
to the browser; ``/api/v1/health`` reports only boolean "configured" flags.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Typed runtime settings.

    Environment names are explicit (no prefix) so operators can use conventional
    names such as ``DATABASE_URL`` and ``YOUTUBE_API_KEY``.
    """

    model_config = SettingsConfigDict(
        env_file=(".env",),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Runtime
    app_name: str = Field(default="GeoTwin AI", validation_alias="GEOTWIN_APP_NAME")
    app_version: str = Field(default="0.1.0", validation_alias="GEOTWIN_APP_VERSION")
    environment: Literal["development", "test", "production"] = Field(
        default="development", validation_alias="GEOTWIN_ENV"
    )
    public_base_url: str = Field(
        default="http://localhost:8000", validation_alias="GEOTWIN_PUBLIC_BASE_URL"
    )
    database_url: str = Field(
        default="sqlite:///./data/geotwin.db", validation_alias="DATABASE_URL"
    )
    data_dir: Path = Field(default=Path("./data"), validation_alias="GEOTWIN_DATA_DIR")

    # Authentication for write operations
    api_key: SecretStr | None = Field(default=None, validation_alias="GEOTWIN_API_KEY")
    allow_insecure_dev: bool = Field(default=False, validation_alias="GEOTWIN_ALLOW_INSECURE_DEV")

    # Browser integration
    cors_origins_raw: str = Field(
        default="http://localhost:3000,http://localhost:5173",
        validation_alias="GEOTWIN_CORS_ORIGINS",
    )
    trusted_hosts_raw: str = Field(
        default="localhost,127.0.0.1,testserver", validation_alias="GEOTWIN_TRUSTED_HOSTS"
    )

    # External sources
    user_agent: str = Field(
        default="GeoTwinAI/0.1 (+https://github.com/geotwin-ai/geotwin-ai)",
        validation_alias="GEOTWIN_USER_AGENT",
    )
    contact_email: str = Field(
        default="admin@example.com", validation_alias="GEOTWIN_CONTACT_EMAIL"
    )
    nominatim_base_url: str = Field(
        default="https://nominatim.openstreetmap.org",
        validation_alias="NOMINATIM_BASE_URL",
    )
    overpass_url: str = Field(
        default="https://overpass-api.de/api/interpreter",
        validation_alias="OVERPASS_URL",
    )
    wikipedia_api_url: str = Field(
        default="https://en.wikipedia.org/w/api.php",
        validation_alias="WIKIPEDIA_API_URL",
    )
    wikidata_api_url: str = Field(
        default="https://www.wikidata.org/w/api.php",
        validation_alias="WIKIDATA_API_URL",
    )
    commons_api_url: str = Field(
        default="https://commons.wikimedia.org/w/api.php",
        validation_alias="WIKIMEDIA_COMMONS_API_URL",
    )

    google_maps_api_key: SecretStr | None = Field(
        default=None, validation_alias="GOOGLE_MAPS_API_KEY"
    )
    google_places_api_key: SecretStr | None = Field(
        default=None, validation_alias="GOOGLE_PLACES_API_KEY"
    )
    youtube_api_key: SecretStr | None = Field(default=None, validation_alias="YOUTUBE_API_KEY")

    # Research tuning
    research_radius_m: int = Field(
        default=500, ge=25, le=5000, validation_alias="GEOTWIN_RESEARCH_RADIUS_M"
    )
    max_buildings: int = Field(default=500, ge=1, le=5000, validation_alias="GEOTWIN_MAX_BUILDINGS")
    max_upload_mb: int = Field(default=25, ge=1, le=200, validation_alias="GEOTWIN_MAX_UPLOAD_MB")
    max_model_upload_mb: int = Field(
        default=100, ge=1, le=500, validation_alias="GEOTWIN_MAX_MODEL_UPLOAD_MB"
    )
    http_timeout_s: float = Field(
        default=20.0, ge=1.0, le=120.0, validation_alias="GEOTWIN_HTTP_TIMEOUT_S"
    )
    max_download_mb: int = Field(
        default=10, ge=1, le=100, validation_alias="GEOTWIN_MAX_DOWNLOAD_MB"
    )
    max_research_pages: int = Field(
        default=3, ge=1, le=10, validation_alias="GEOTWIN_MAX_RESEARCH_PAGES"
    )
    offline: bool = Field(default=False, validation_alias="GEOTWIN_OFFLINE")
    rate_limit_per_minute: int = Field(
        default=60, ge=1, le=10_000, validation_alias="GEOTWIN_RATE_LIMIT_PER_MINUTE"
    )

    # Agent 2 / Blender integration
    blender_runner_command: str | None = Field(
        default=None, validation_alias="BLENDER_RUNNER_COMMAND"
    )
    blender_timeout_s: int = Field(
        default=300, ge=10, le=3600, validation_alias="GEOTWIN_BLENDER_TIMEOUT_S"
    )

    @field_validator("data_dir", mode="before")
    @classmethod
    def _expand_data_dir(cls, value: object) -> object:
        if isinstance(value, str):
            return Path(value).expanduser()
        return value

    @model_validator(mode="after")
    def _production_safety(self) -> Settings:
        if self.environment == "production":
            if self.allow_insecure_dev:
                raise ValueError("GEOTWIN_ALLOW_INSECURE_DEV must be false in production")
            if self.api_key is None:
                raise ValueError("GEOTWIN_API_KEY is required in production")
        return self

    @property
    def cors_origins(self) -> list[str]:
        """Browser origins allowed by CORS, parsed from a comma-separated value."""
        return [part.strip() for part in self.cors_origins_raw.split(",") if part.strip()]

    @property
    def trusted_hosts(self) -> list[str]:
        return [part.strip() for part in self.trusted_hosts_raw.split(",") if part.strip()]

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def model_jobs_dir(self) -> Path:
        return self.data_dir / "model_jobs"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"

    @property
    def research_dir(self) -> Path:
        return self.data_dir / "research"

    @property
    def auth_configured(self) -> bool:
        return self.api_key is not None or self.allow_insecure_dev

    def ensure_directories(self) -> None:
        """Create writable runtime directories (safe to call repeatedly)."""
        for directory in (
            self.data_dir,
            self.uploads_dir,
            self.models_dir,
            self.model_jobs_dir,
            self.projects_dir,
            self.images_dir,
            self.research_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def provider_status(self) -> dict[str, bool]:
        """Non-secret provider availability summary for health endpoints."""
        return {
            "nominatim": True,
            "overpass": True,
            "wikipedia": True,
            "wikidata": True,
            "wikimedia_commons": True,
            "google_places": self.google_places_api_key is not None,
            "google_maps": self.google_maps_api_key is not None,
            "youtube": self.youtube_api_key is not None,
            "blender_worker": bool(self.blender_runner_command),
            "offline_mode": self.offline,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached process settings.

    Tests override environment variables and call ``get_settings.cache_clear()``.
    """
    return Settings()


def reset_settings_cache() -> None:
    """Clear cached settings (used by tests and the CLI after env changes)."""
    get_settings.cache_clear()
