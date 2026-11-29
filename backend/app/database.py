from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings


class Base(DeclarativeBase):
    """SQLAlchemy declarative base for all ORM models."""


def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enforce WAL mode, foreign keys, and busy timeout on every SQLite connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")
    finally:
        cursor.close()


def build_sqlite_url(database_path: str) -> str:
    """Convert a filesystem path or :memory: into a SQLAlchemy SQLite URL."""
    if database_path == ":memory:":
        return "sqlite:///:memory:"
    db_file = Path(database_path)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_file.as_posix()}"


def create_db_engine(database_path: str) -> Engine:
    """Create a SQLite SQLAlchemy engine with required PRAGMA enforcement."""
    url = build_sqlite_url(database_path)
    engine_kwargs: dict[str, Any] = {
        "connect_args": {"check_same_thread": False},
        "future": True,
    }
    if database_path == ":memory:":
        engine_kwargs["poolclass"] = StaticPool

    db_engine = create_engine(url, **engine_kwargs)
    event.listen(db_engine, "connect", _set_sqlite_pragmas)
    return db_engine


engine: Engine = create_db_engine(get_settings().DATABASE_PATH)
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def init_db(target_engine: Engine | None = None) -> None:
    """Idempotently create all database tables."""
    # Ensure ORM models are imported and registered on Base.metadata.
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=target_engine or engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_connection(db: Session) -> bool:
    """Verify database connectivity using a lightweight query."""
    result = db.execute(text("SELECT 1")).scalar()
    return result == 1
