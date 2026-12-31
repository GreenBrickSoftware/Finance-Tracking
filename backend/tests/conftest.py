from collections.abc import Generator
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.auth import reset_all_rate_limiters
from app.config import Settings, get_settings
from app.database import create_db_engine, get_db, init_db
from app.main import app


@pytest.fixture()
def test_db_engine(tmp_path: Path) -> Generator[Engine, None, None]:
    db_file = tmp_path / "test_finance.db"
    engine = create_db_engine(str(db_file))
    init_db(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db_session(test_db_engine: Engine) -> Generator[Session, None, None]:
    TestingSessionLocal = sessionmaker(
        bind=test_db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        DATABASE_PATH=str(tmp_path / "test_finance.db"),
        SECRET_KEY="test-secret-key-for-unit-tests-only-32bytes",
        ALLOW_REGISTRATION=True,
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
        LOGIN_RATE_LIMIT_ATTEMPTS=5,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=60,
        EMAIL_SCHEDULER_ENABLED=False,
    )


@pytest.fixture()
def client(
    test_db_engine: Engine,
    test_settings: Settings,
) -> Generator[TestClient, None, None]:
    TestingSessionLocal = sessionmaker(
        bind=test_db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    def override_get_settings() -> Settings:
        return test_settings

    reset_all_rate_limiters()
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_get_settings

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        reset_all_rate_limiters()
