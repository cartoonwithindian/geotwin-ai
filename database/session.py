"""Engine/session management.

Engines are cached per database URL so tests can point ``DATABASE_URL`` at a
temporary SQLite file without touching the process-wide application database.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings, get_settings
from database.base import Base

_ENGINES: dict[str, Engine] = {}
_SESSION_FACTORIES: dict[str, sessionmaker[Session]] = {}


def _sqlite_path(url: str) -> Path | None:
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return None
    raw = url[len(prefix) :]
    if raw in {":memory:", ""} or raw.startswith("file:"):
        return None
    return Path(raw).expanduser()


def _build_engine(settings: Settings) -> Engine:
    url = settings.database_url
    sqlite_path = _sqlite_path(url)
    if sqlite_path is not None:
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False, "timeout": 30},
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_connection, connection_record) -> None:  # type: ignore[no-untyped-def]
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()

    else:
        engine = create_engine(url, pool_pre_ping=True, future=True)
    return engine


def get_engine(settings: Settings | None = None) -> Engine:
    """Return a cached engine for the configured database URL."""
    settings = settings or get_settings()
    url = settings.database_url
    if url not in _ENGINES:
        _ENGINES[url] = _build_engine(settings)
    return _ENGINES[url]


def get_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    settings = settings or get_settings()
    url = settings.database_url
    if url not in _SESSION_FACTORIES:
        _SESSION_FACTORIES[url] = sessionmaker(
            bind=get_engine(settings),
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
    return _SESSION_FACTORIES[url]


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """Transactional session context manager for background jobs and scripts."""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db(settings: Settings | None = None) -> None:
    """Create tables if missing and verify connectivity."""
    settings = settings or get_settings()
    settings.ensure_directories()
    # Importing the models registers their tables on Base.metadata. Without
    # this, a CLI process that only imports ``init_db`` creates an empty schema.
    from database import models  # noqa: F401

    engine = get_engine(settings)
    Base.metadata.create_all(engine)
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))


def check_db(settings: Settings | None = None) -> bool:
    try:
        engine = get_engine(settings)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def dispose_engines() -> None:
    """Dispose cached engines (tests)."""
    for engine in _ENGINES.values():
        engine.dispose()
    _ENGINES.clear()
    _SESSION_FACTORIES.clear()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a read/write session."""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    finally:
        session.close()
