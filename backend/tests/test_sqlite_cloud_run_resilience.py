"""Regression tests for FT-31: SQLite Cloud Run / GCS FUSE disk I/O error resilience."""

from __future__ import annotations

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError as SQLAlchemyOperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings
from app.database import (
    _set_sqlite_pragmas,
    create_db_engine,
    get_db,
    get_engine_sqlite_config,
    init_db,
    is_fuse_or_network_mount,
    is_transient_sqlite_error,
    resolve_sqlite_journal_mode,
    should_serialize_sqlite_writes,
)
from app.main import SqliteResilienceMiddleware, create_app


def test_local_sqlite_engine_defaults_to_wal_memory_temp_and_busy_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("K_REVISION", raising=False)
    monkeypatch.delenv("SQLITE_JOURNAL_MODE", raising=False)

    fake_mounts = tmp_path / "proc_mounts"
    fake_mounts.write_text("/dev/sda1 / ext4 rw,relatime 0 0\n", encoding="utf-8")

    db_file = tmp_path / "local.db"
    eng = create_db_engine(str(db_file), proc_mounts_path=fake_mounts)
    try:
        cfg = get_engine_sqlite_config(eng)
        assert cfg["sqlite_journal_mode"] == "WAL"
        assert cfg["sqlite_use_null_pool"] is False
        assert not isinstance(eng.pool, NullPool)
        assert should_serialize_sqlite_writes(eng) is False

        with eng.connect() as conn:
            assert str(conn.execute(text("PRAGMA journal_mode;")).scalar()).lower() == "wal"
            assert conn.execute(text("PRAGMA foreign_keys;")).scalar() == 1
            # PRAGMA temp_store returns 2 for MEMORY
            assert conn.execute(text("PRAGMA temp_store;")).scalar() == 2
            assert conn.execute(text("PRAGMA busy_timeout;")).scalar() == 30000
    finally:
        eng.dispose()


@pytest.mark.parametrize("env_var", ["K_SERVICE", "K_REVISION"])
def test_cloud_run_env_switches_sqlite_to_delete_and_null_pool(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    env_var: str,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("K_REVISION", raising=False)
    monkeypatch.delenv("SQLITE_JOURNAL_MODE", raising=False)
    monkeypatch.setenv(env_var, "finance-tracking-00042")

    db_file = tmp_path / "cloudrun.db"
    eng = create_db_engine(str(db_file))
    try:
        cfg = get_engine_sqlite_config(eng)
        assert cfg["sqlite_journal_mode"] == "DELETE"
        assert cfg["sqlite_use_null_pool"] is True
        assert isinstance(eng.pool, NullPool)
        assert should_serialize_sqlite_writes(eng) is True

        init_db(eng)
        with eng.connect() as conn:
            assert str(conn.execute(text("PRAGMA journal_mode;")).scalar()).lower() == "delete"
            assert conn.execute(text("PRAGMA foreign_keys;")).scalar() == 1
            assert conn.execute(text("PRAGMA temp_store;")).scalar() == 2
            assert conn.execute(text("PRAGMA busy_timeout;")).scalar() == 30000
    finally:
        eng.dispose()


def test_fuse_and_network_mount_detection_uses_longest_mount_prefix(tmp_path: Path) -> None:
    mounts = tmp_path / "mounts"
    mounts.write_text(
        "\n".join(
            [
                "/dev/root / ext4 rw,relatime 0 0",
                "finance-bucket /data gcsfuse rw,nosuid,nodev,allow_other 0 0",
                "other-bucket /mnt/cloud\\040data fuse.gcsfuse rw 0 0",
                "10.0.0.5:/vol /nfsdata nfs4 rw 0 0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    assert is_fuse_or_network_mount("/data/finance.db", proc_mounts_path=mounts) is True
    assert is_fuse_or_network_mount("/data/nested/finance.db", proc_mounts_path=mounts) is True
    assert is_fuse_or_network_mount("/mnt/cloud data/finance.db", proc_mounts_path=mounts) is True
    assert is_fuse_or_network_mount("/nfsdata/finance.db", proc_mounts_path=mounts) is True
    assert is_fuse_or_network_mount("/app/local.db", proc_mounts_path=mounts) is False
    assert is_fuse_or_network_mount(":memory:", proc_mounts_path=mounts) is False


def test_sqlite_journal_mode_override_and_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("K_SERVICE", "finance-tracking")
    monkeypatch.setenv("SQLITE_JOURNAL_MODE", "truncate")

    db_file = tmp_path / "override.db"
    assert resolve_sqlite_journal_mode(str(db_file)) == "TRUNCATE"

    eng = create_db_engine(str(db_file))
    try:
        assert get_engine_sqlite_config(eng)["sqlite_journal_mode"] == "TRUNCATE"
        with eng.connect() as conn:
            assert str(conn.execute(text("PRAGMA journal_mode;")).scalar()).lower() == "truncate"
    finally:
        eng.dispose()

    # Explicit override back to WAL works if operator requests it
    monkeypatch.setenv("SQLITE_JOURNAL_MODE", "WAL")
    assert resolve_sqlite_journal_mode(str(db_file)) == "WAL"

    # Invalid override raises clear ValueError
    monkeypatch.setenv("SQLITE_JOURNAL_MODE", "INVALID_MODE")
    with pytest.raises(ValueError, match="Invalid SQLITE_JOURNAL_MODE"):
        resolve_sqlite_journal_mode(str(db_file))


def test_pragma_wal_operational_error_falls_back_gracefully_to_delete() -> None:
    executed: list[str] = []

    class _FakeCursor:
        def execute(self, sql: str) -> "_FakeCursor":
            executed.append(sql)
            if sql == "PRAGMA journal_mode=WAL;":
                raise sqlite3.OperationalError("disk I/O error")
            return self

        def fetchone(self) -> tuple[str]:
            return ("delete",)

        def close(self) -> None:
            pass

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    # Must not raise; should fall back to PRAGMA journal_mode=DELETE;
    _set_sqlite_pragmas(_FakeConn(), None, journal_mode="WAL", busy_timeout_ms=30000)

    assert executed[0] == "PRAGMA busy_timeout=30000;"
    assert "PRAGMA foreign_keys=ON;" in executed
    assert "PRAGMA temp_store=MEMORY;" in executed
    assert "PRAGMA journal_mode=WAL;" in executed
    assert "PRAGMA journal_mode=DELETE;" in executed


def test_init_db_transitions_existing_wal_database_with_uncheckpointed_data_and_stale_shm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify upgrading an existing WAL DB on Cloud Run checkpoints -wal, cleans -shm, and switches to DELETE."""
    # 1. Seed a realistic DB in WAL mode with uncheckpointed rows in -wal and a -shm file
    src_db = tmp_path / "src_wal.db"
    c1 = sqlite3.connect(str(src_db), isolation_level=None)
    try:
        c1.execute("PRAGMA journal_mode=WAL;")
        c1.execute("PRAGMA wal_autocheckpoint=0;")
        c1.execute("CREATE TABLE legacy_note (id INTEGER PRIMARY KEY, body TEXT NOT NULL);")
        c1.execute("INSERT INTO legacy_note (body) VALUES ('saved-in-wal-frame');")

        # Snapshot main db + -wal + -shm while c1 still holds uncheckpointed WAL frames
        prod_db = tmp_path / "prod_gcs_finance.db"
        prod_db.write_bytes(src_db.read_bytes())
        Path(f"{prod_db}-wal").write_bytes(Path(f"{src_db}-wal").read_bytes())
        Path(f"{prod_db}-shm").write_bytes(Path(f"{src_db}-shm").read_bytes())
    finally:
        c1.close()

    assert list(prod_db.read_bytes()[18:20]) == [2, 2]
    assert Path(f"{prod_db}-wal").stat().st_size > 0
    assert Path(f"{prod_db}-shm").exists()

    # 2. Boot under Cloud Run (K_SERVICE set -> DELETE + NullPool)
    monkeypatch.setenv("K_SERVICE", "finance-tracking")
    monkeypatch.delenv("SQLITE_JOURNAL_MODE", raising=False)

    cloud_engine = create_db_engine(str(prod_db))
    try:
        init_db(cloud_engine)

        # Header switched cleanly from WAL [2, 2] to DELETE [1, 1], sidecars removed
        assert list(prod_db.read_bytes()[18:20]) == [1, 1]
        assert not Path(f"{prod_db}-wal").exists()
        assert not Path(f"{prod_db}-shm").exists()

        # Uncheckpointed WAL row was preserved losslessly AND canonical app tables were created
        with cloud_engine.connect() as conn:
            assert str(conn.execute(text("PRAGMA journal_mode;")).scalar()).lower() == "delete"
            note = conn.execute(text("SELECT body FROM legacy_note")).scalar()
            assert note == "saved-in-wal-frame"
            assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar() == 0
    finally:
        cloud_engine.dispose()


def test_is_transient_sqlite_error_classification() -> None:
    io_err = SQLAlchemyOperationalError(
        "SELECT 1", {}, sqlite3.OperationalError("disk I/O error")
    )
    lock_err = SQLAlchemyOperationalError(
        "SELECT 1", {}, sqlite3.OperationalError("database is locked")
    )
    schema_err = SQLAlchemyOperationalError(
        "SELECT 1", {}, sqlite3.OperationalError("no such table: missing")
    )
    assert is_transient_sqlite_error(io_err) is True
    assert is_transient_sqlite_error(lock_err) is True
    assert is_transient_sqlite_error(sqlite3.OperationalError("disk I/O error")) is True
    assert is_transient_sqlite_error(schema_err) is False
    assert is_transient_sqlite_error(RuntimeError("boom")) is False


def test_resilience_middleware_retries_transient_get_but_never_replays_post() -> None:
    mini_app = FastAPI()
    mini_app.add_middleware(
        SqliteResilienceMiddleware,
        serialize_writes_predicate=lambda: True,
        retry_delays=(0.001, 0.001),
    )

    get_attempts = 0
    post_attempts = 0

    @mini_app.get("/api/analytics/dashboard")
    def flaky_dashboard() -> dict[str, Any]:
        nonlocal get_attempts
        get_attempts += 1
        if get_attempts == 1:
            raise SQLAlchemyOperationalError(
                "SELECT * FROM asset_accounts",
                {},
                sqlite3.OperationalError("disk I/O error"),
            )
        return {"ok": True, "attempts": get_attempts}

    @mini_app.post("/api/debts")
    def flaky_post() -> dict[str, Any]:
        nonlocal post_attempts
        post_attempts += 1
        raise SQLAlchemyOperationalError(
            "INSERT INTO debt_accounts",
            {},
            sqlite3.OperationalError("disk I/O error"),
        )

    with TestClient(mini_app, raise_server_exceptions=False) as test_client:
        resp = test_client.get("/api/analytics/dashboard")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "attempts": 2}
        assert get_attempts == 2

        post_resp = test_client.post("/api/debts", json={})
        assert post_resp.status_code == 500
        assert post_attempts == 1


def test_concurrent_dashboard_payoff_settings_requests_under_cloud_run_delete_nullpool(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise Dashboard, Payoff Plan, Settings, Debts, and Banking concurrently in Cloud Run mode."""
    monkeypatch.setenv("K_SERVICE", "finance-tracking")
    monkeypatch.delenv("SQLITE_JOURNAL_MODE", raising=False)

    db_file = tmp_path / "cloudrun_concurrent.db"
    cloud_engine = create_db_engine(str(db_file))
    init_db(cloud_engine)

    CloudSessionLocal = sessionmaker(
        bind=cloud_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    test_settings = Settings(
        DATABASE_PATH=str(db_file),
        SECRET_KEY="cloudrun-regression-test-secret-32bytes",
        ALLOW_REGISTRATION=True,
        EMAIL_SCHEDULER_ENABLED=False,
    )

    app_instance = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        db = CloudSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app_instance.dependency_overrides[get_db] = override_get_db
    app_instance.dependency_overrides[get_settings] = lambda: test_settings

    try:
        with TestClient(app_instance) as client:
            reg = client.post(
                "/api/auth/register",
                json={
                    "username": "cloudrun_user",
                    "email": "cloudrun@example.com",
                    "password": "StrongPassword123!",
                },
            )
            assert reg.status_code == 201

            # Seed realistic data: checking, property, active $0 debt, active positive card, mortgage,
            # bank-sourced payment, scheduled cashflow, saved payoff plan, and notification settings.
            chk = client.post(
                "/api/assets",
                json={"name": "Checking", "account_type": "checking", "balance": 5000.0},
            ).json()
            client.post(
                "/api/assets",
                json={
                    "name": "Home",
                    "account_type": "property",
                    "subtype": "primary_home",
                    "balance": 420000.0,
                },
            )
            zero_debt = client.post(
                "/api/debts",
                json={
                    "name": "Zero Active Card",
                    "category": "credit_card",
                    "balance": 100.0,
                    "apr": 24.99,
                    "min_payment": 25.0,
                    "due_day": 15,
                    "credit_limit": 4000.0,
                },
            ).json()
            assert (
                client.post(
                    f"/api/debts/{zero_debt['id']}/payments",
                    json={
                        "amount": 100.0,
                        "payment_date": "2026-12-10",
                        "source_asset_id": chk["id"],
                    },
                ).status_code
                == 201
            )
            card = client.post(
                "/api/debts",
                json={
                    "name": "Visa Card",
                    "category": "credit_card",
                    "balance": 2400.0,
                    "apr": 19.99,
                    "min_payment": 75.0,
                    "due_day": 20,
                    "credit_limit": 8000.0,
                },
            ).json()
            client.post(
                "/api/debts",
                json={
                    "name": "Mortgage",
                    "category": "mortgage",
                    "balance": 300000.0,
                    "original_balance": 340000.0,
                    "apr": 6.125,
                    "min_payment": 2100.0,
                    "due_day": 1,
                },
            )
            client.post(
                "/api/cashflows",
                json={
                    "asset_account_id": chk["id"],
                    "linked_debt_id": card["id"],
                    "title": "Visa Autopay",
                    "flow_type": "transfer",
                    "amount": 150.0,
                    "frequency": "monthly",
                    "next_date": "2026-12-20",
                },
            )
            assert (
                client.put(
                    "/api/analytics/payoff-plan",
                    json={"strategy": "avalanche", "extra_monthly_payment": 200.0},
                ).status_code
                == 200
            )
            assert (
                client.put(
                    "/api/notifications/settings",
                    json={"enabled": False, "low_balance_threshold": 250.0},
                ).status_code
                == 200
            )

            # Fire concurrent page-load bursts matching Dashboard, Payoff Plan, Settings, Debts, Banking
            burst_requests: list[tuple[str, str, dict[str, Any] | None]] = [
                ("GET", "/api/analytics/dashboard", None),
                ("GET", "/api/analytics/cashflow-forecast?days=60", None),
                ("GET", "/api/assets", None),
                ("GET", f"/api/assets/{chk['id']}/transactions", None),
                ("GET", "/api/debts?include_inactive=false", None),
                ("GET", "/api/cashflows?include_inactive=false", None),
                ("GET", "/api/cashflows/ledger?limit=50", None),
                ("GET", "/api/analytics/debt-summary", None),
                ("GET", "/api/analytics/payoff-plan", None),
                ("GET", "/api/analytics/payoff-plan/comparison", None),
                (
                    "POST",
                    "/api/analytics/payoff-simulation",
                    {"strategy": "avalanche", "extra_monthly_payment": 200.0},
                ),
                ("GET", "/api/notifications/settings", None),
                ("POST", "/api/notifications/run-now", {"dry_run": True}),
                ("GET", "/api/users/export?format=json", None),
            ]

            def _hit(item: tuple[str, str, dict[str, Any] | None]) -> tuple[str, int]:
                method, path, payload = item
                r = client.request(method, path, json=payload)
                return f"{method} {path}", r.status_code

            with ThreadPoolExecutor(max_workers=6) as pool:
                outcomes = list(pool.map(_hit, burst_requests))

            for label, status_code in outcomes:
                assert status_code == 200, f"{label} returned {status_code}"

            # Confirm no -wal or -shm files were created in Cloud Run DELETE mode
            assert not Path(f"{db_file}-wal").exists()
            assert not Path(f"{db_file}-shm").exists()
    finally:
        app_instance.dependency_overrides.clear()
        cloud_engine.dispose()
