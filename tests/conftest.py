"""Test environment and shared fixtures.

Environment variables are set before backend modules are imported so every test
uses an isolated SQLite database and data directory, never the developer's
``data/`` folder. No test performs public network access; offline mode is on by
default and integrations use fakes or mocked transports.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="geotwin-tests-"))
os.environ.update(
    {
        "DATABASE_URL": f"sqlite:///{_TMP_ROOT / 'test.db'}",
        "GEOTWIN_DATA_DIR": str(_TMP_ROOT / "data"),
        "GEOTWIN_ENV": "test",
        "GEOTWIN_ALLOW_INSECURE_DEV": "true",
        "GEOTWIN_OFFLINE": "true",
        "GEOTWIN_PUBLIC_BASE_URL": "http://testserver",
        "GEOTWIN_RATE_LIMIT_PER_MINUTE": "10000",
        "GEOTWIN_MAX_UPLOAD_MB": "2",
        "GEOTWIN_MAX_MODEL_UPLOAD_MB": "5",
    }
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import SecretStr  # noqa: E402

from backend.main import create_app  # noqa: E402
from core.config import get_settings  # noqa: E402
from database.base import Base  # noqa: E402
from database.session import dispose_engines, get_engine  # noqa: E402

API_KEY = "test-api-key"


@pytest.fixture(autouse=True)
def clean_database():
    """Give every test empty tables while keeping one shared SQLite URL."""
    dispose_engines()
    settings = get_settings()
    # Uploaded/generated artifacts are not stored in SQLite; remove them so a
    # stale file can never make a later test pass or fail for the wrong reason.
    if settings.data_dir.exists():
        shutil.rmtree(settings.data_dir)
    settings.ensure_directories()
    engine = get_engine(settings)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    dispose_engines()


@pytest.fixture()
def settings():
    return get_settings()


@pytest.fixture()
def client():
    """API client using explicit insecure dev mode (no key required)."""
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def auth_client():
    """API client whose app requires an API key; callers add headers."""
    base = get_settings()
    strict = base.model_copy(update={"api_key": SecretStr(API_KEY), "allow_insecure_dev": False})
    app = create_app(strict)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def auth_headers():
    return {"X-API-Key": API_KEY}
