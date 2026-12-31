"""Tests for FT-36: External PostgreSQL database support via DATABASE_URL."""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
import logging
from pathlib import Path
import sqlite3
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError, OperationalError as SQLAlchemyOperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool, QueuePool
from sqlalchemy.schema import CreateIndex, CreateTable

import app.database as database_module
import app.main as main_module
import app.models as models_module  # noqa: F401
from app.auth import hash_password
from app.config import Settings
from app.database import (
    Base,
    _compile_add_column_ddl,
    _migrate_non_sqlite_schema_if_needed,
    create_db_engine,
    format_safe_database_url,
    get_engine_sqlite_config,
    init_db,
    is_postgresql_engine,
    is_sqlite_engine,
    normalize_database_url,
    resolve_database_url,
    should_serialize_sqlite_writes,
)
from app.main import SqliteResilienceMiddleware, lifespan
from app.models import AssetAccount, DebtAccount, User


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        (
            "postgres://finance:SecretPass@postgres:5432/finance_tracking",
            "postgresql+psycopg://finance:SecretPass@postgres:5432/finance_tracking",
        ),
        (
            "postgresql://finance:SecretPass@postgres:5432/finance_tracking?sslmode=require",
            "postgresql+psycopg://finance:SecretPass@postgres:5432/finance_tracking?sslmode=require",
        ),
        (
            "POSTGRES://FinanceUser:MiXeD@db.internal:5432/AppDB",
            "postgresql+psycopg://FinanceUser:MiXeD@db.internal:5432/AppDB",
        ),
        (
            "PostgreSQL://FinanceUser:MiXeD@db.internal:5432/AppDB",
            "postgresql+psycopg://FinanceUser:MiXeD@db.internal:5432/AppDB",
        ),
        (
            "postgresql+psycopg://finance:SecretPass@postgres:5432/finance_tracking",
            "postgresql+psycopg://finance:SecretPass@postgres:5432/finance_tracking",
        ),
        (
            "postgresql+psycopg2://finance:SecretPass@postgres:5432/finance_tracking",
            "postgresql+psycopg2://finance:SecretPass@postgres:5432/finance_tracking",
        ),
        (
            "sqlite:///:memory:",
            "sqlite:///:memory:",
        ),
        (
            "  postgresql://finance:pw@pg:5432/ft  ",
            "postgresql+psycopg://finance:pw@pg:5432/ft",
        ),
        (None, None),
        ("", None),
        ("   \t\n  ", None),
    ],
)
def test_normalize_database_url(raw_url: str | None, expected: str | None) -> None:
    assert normalize_database_url(raw_url) == expected


def test_settings_treats_blank_database_url_as_unset_and_falls_back_to_sqlite(
    tmp_path: Path,
) -> None:
    blank_settings = Settings(DATABASE_URL="   ", DATABASE_PATH=str(tmp_path / "fallback.db"))
    assert blank_settings.DATABASE_URL is None

    resolved = resolve_database_url(
        database_url=blank_settings.DATABASE_URL,
        database_path=blank_settings.DATABASE_PATH,
        create_sqlite_parent_dir=False,
    )
    assert resolved.startswith("sqlite:///")
    assert resolved.endswith("fallback.db")


def test_format_safe_database_url_masks_credentials() -> None:
    raw = "postgresql+psycopg://finance:UltraSecretP4ss!@postgres:5432/finance_tracking"
    masked_from_str = format_safe_database_url(raw)
    assert "UltraSecretP4ss!" not in masked_from_str
    assert masked_from_str == "postgresql+psycopg://finance:***@postgres:5432/finance_tracking"

    pg_engine = create_db_engine(database_url=raw)
    try:
        masked_from_engine = format_safe_database_url(pg_engine)
        assert "UltraSecretP4ss!" not in masked_from_engine
        assert (
            masked_from_engine
            == "postgresql+psycopg://finance:***@postgres:5432/finance_tracking"
        )
    finally:
        pg_engine.dispose()


def test_create_db_engine_for_postgresql_configuration_and_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Even if Cloud Run env vars are set, PostgreSQL must not enable SQLite FUSE behavior.
    monkeypatch.setenv("K_SERVICE", "finance-tracking")

    unused_sqlite_dir = tmp_path / "should_not_be_created"
    unused_sqlite_path = unused_sqlite_dir / "finance.db"

    pg_engine = create_db_engine(
        database_path=str(unused_sqlite_path),
        database_url="postgresql://finance:MySecret99@postgres:5432/finance_tracking",
    )
    try:
        assert pg_engine.dialect.name == "postgresql"
        assert pg_engine.dialect.driver == "psycopg"
        assert is_postgresql_engine(pg_engine) is True
        assert is_sqlite_engine(pg_engine) is False
        assert isinstance(pg_engine.pool, QueuePool)
        assert pg_engine.pool._pre_ping is True
        assert pg_engine.pool._recycle == 1800
        assert pg_engine.pool.size() == 5
        assert pg_engine.pool._max_overflow == 10

        # No SQLite metadata, no SQLite write serialization, no app-level SQLite PRAGMA connect listener.
        assert get_engine_sqlite_config(pg_engine) == {}
        assert should_serialize_sqlite_writes(pg_engine) is False
        assert all(
            getattr(listener, "__module__", "") != "app.database"
            for listener in pg_engine.pool.dispatch.connect
        )

        # Must NOT create the SQLite parent directory when DATABASE_URL targets PostgreSQL.
        assert not unused_sqlite_dir.exists()
    finally:
        pg_engine.dispose()

    # Verify create_engine is called without SQLite connect_args and without attaching PRAGMA listeners.
    captured_kwargs: dict[str, Any] = {}
    real_create_engine = database_module.create_engine

    def _spy_create_engine(url: Any, **kwargs: Any) -> Any:
        captured_kwargs.update(kwargs)
        return real_create_engine(url, **kwargs)

    with patch.object(database_module, "create_engine", side_effect=_spy_create_engine):
        spied_engine = create_db_engine(
            database_url="postgresql://finance:MySecret99@postgres:5432/finance_tracking"
        )
        try:
            assert all(
                getattr(listener, "__module__", "") != "app.database"
                for listener in spied_engine.pool.dispatch.connect
            )
        finally:
            spied_engine.dispose()

    assert "connect_args" not in captured_kwargs
    assert captured_kwargs["pool_pre_ping"] is True
    assert captured_kwargs["pool_recycle"] == 1800

    # Contrast with SQLite: SQLite engine DOES register an app.database PRAGMA connect listener.
    sqlite_engine = create_db_engine(":memory:")
    try:
        assert any(
            getattr(listener, "__module__", "") == "app.database"
            for listener in sqlite_engine.pool.dispatch.connect
        )
    finally:
        sqlite_engine.dispose()


def test_create_db_engine_for_postgresql_supports_custom_pool_and_null_pool() -> None:
    pg_engine = create_db_engine(
        database_url="postgres://finance:pw@postgres:5432/ft",
        pool_size=8,
        max_overflow=16,
        pool_recycle=900,
    )
    try:
        assert isinstance(pg_engine.pool, QueuePool)
        assert pg_engine.pool.size() == 8
        assert pg_engine.pool._max_overflow == 16
        assert pg_engine.pool._recycle == 900
    finally:
        pg_engine.dispose()

    pg_null_engine = create_db_engine(
        database_url="postgres://finance:pw@postgres:5432/ft",
        use_null_pool=True,
    )
    try:
        assert isinstance(pg_null_engine.pool, NullPool)
        assert pg_null_engine.pool._pre_ping is True
    finally:
        pg_null_engine.dispose()


def test_all_orm_tables_and_indexes_compile_cleanly_under_postgresql_dialect() -> None:
    pg_dialect = postgresql.dialect()
    sqlite_dialect = sqlite.dialect()

    assert len(Base.metadata.sorted_tables) == 15

    for table in Base.metadata.sorted_tables:
        pg_ddl = str(CreateTable(table).compile(dialect=pg_dialect))
        sqlite_ddl = str(CreateTable(table).compile(dialect=sqlite_dialect))

        # No SQLite-only GLOB operator in compiled DDL.
        assert "GLOB" not in pg_ddl.upper(), f"SQLite-only GLOB found in PG DDL for {table.name}"
        assert "GLOB" not in sqlite_ddl.upper(), f"GLOB found in SQLite DDL for {table.name}"

        # Boolean server defaults must compile as true/false on PostgreSQL, never 0/1.
        assert "BOOLEAN DEFAULT 0" not in pg_ddl.upper(), (
            f"Invalid integer boolean default 0 in PG DDL for {table.name}:\n{pg_ddl}"
        )
        assert "BOOLEAN DEFAULT 1" not in pg_ddl.upper(), (
            f"Invalid integer boolean default 1 in PG DDL for {table.name}:\n{pg_ddl}"
        )

        for idx in table.indexes:
            pg_idx_ddl = str(CreateIndex(idx, if_not_exists=True).compile(dialect=pg_dialect))
            assert "CREATE" in pg_idx_ddl.upper()
            assert idx.name in pg_idx_ddl

    # Spot-check boolean defaults and portable account_last4 constraint on PostgreSQL.
    ledger_pg_ddl = str(CreateTable(Base.metadata.tables["cashflow_ledger"]).compile(dialect=pg_dialect))
    assert "default false" in ledger_pg_ddl.lower()

    charges_pg_ddl = str(
        CreateTable(Base.metadata.tables["scheduled_debt_charges"]).compile(dialect=pg_dialect)
    )
    assert "default true" in charges_pg_ddl.lower()

    debts_pg_ddl = str(CreateTable(Base.metadata.tables["debt_accounts"]).compile(dialect=pg_dialect))
    assert "substr(account_last4, 1, 1)" in debts_pg_ddl


def test_compile_add_column_ddl_produces_valid_postgresql_syntax() -> None:
    pg_dialect = postgresql.dialect()

    is_recurring_col = Base.metadata.tables["cashflow_ledger"].c.is_recurring
    ddl_bool = _compile_add_column_ddl("cashflow_ledger", is_recurring_col, pg_dialect)
    assert ddl_bool == (
        "ALTER TABLE cashflow_ledger ADD COLUMN is_recurring BOOLEAN DEFAULT false NOT NULL"
    )

    entry_type_col = Base.metadata.tables["debt_payments"].c.entry_type
    ddl_str = _compile_add_column_ddl("debt_payments", entry_type_col, pg_dialect)
    assert ddl_str == (
        "ALTER TABLE debt_payments ADD COLUMN entry_type VARCHAR(32) DEFAULT 'payment' NOT NULL"
    )

    orig_bal_col = Base.metadata.tables["debt_accounts"].c.original_balance
    ddl_num = _compile_add_column_ddl("debt_accounts", orig_bal_col, pg_dialect)
    assert ddl_num == "ALTER TABLE debt_accounts ADD COLUMN original_balance NUMERIC(12, 2)"


def test_init_db_on_postgresql_executes_zero_pragmas_and_adds_missing_columns() -> None:
    executed_sql: list[str] = []

    class _FakeConn:
        def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
            executed_sql.append(str(statement))
            return MagicMock()

    fake_conn = _FakeConn()

    class _FakeInspector:
        def get_table_names(self) -> list[str]:
            return ["debt_accounts"]

        def get_columns(self, table_name: str) -> list[dict[str, Any]]:
            assert table_name == "debt_accounts"
            # Omit "notes" and "original_balance" to verify dialect-aware ALTER TABLE generation.
            return [
                {"name": col.name}
                for col in Base.metadata.tables["debt_accounts"].columns
                if col.name not in {"notes", "original_balance"}
            ]

        def get_indexes(self, table_name: str) -> list[dict[str, Any]]:
            assert table_name == "debt_accounts"
            return []

    pg_engine = create_db_engine(database_url="postgresql://finance:pw@postgres:5432/ft")
    try:

        @contextmanager
        def _fake_begin() -> Any:
            yield fake_conn

        with (
            patch.object(Base.metadata, "create_all") as mock_create_all,
            patch.object(database_module, "_transition_wal_to_rollback_if_needed") as mock_wal,
            patch.object(database_module, "_migrate_sqlite_schema_if_needed") as mock_sqlite_mig,
            patch.object(pg_engine, "begin", _fake_begin),
            patch.object(database_module, "inspect", return_value=_FakeInspector()),
        ):
            init_db(pg_engine)

        mock_create_all.assert_called_once_with(bind=pg_engine)
        mock_wal.assert_not_called()
        mock_sqlite_mig.assert_not_called()

        assert any(
            "ALTER TABLE debt_accounts ADD COLUMN notes TEXT" in stmt for stmt in executed_sql
        )
        assert any(
            "ALTER TABLE debt_accounts ADD COLUMN original_balance NUMERIC(12, 2)" in stmt
            for stmt in executed_sql
        )
        assert all("PRAGMA" not in stmt.upper() for stmt in executed_sql)
        assert all("sqlite_master" not in stmt.lower() for stmt in executed_sql)
    finally:
        pg_engine.dispose()


def test_migrate_non_sqlite_schema_noop_when_up_to_date() -> None:
    executed_sql: list[str] = []

    class _FakeConn:
        def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
            executed_sql.append(str(statement))
            return MagicMock()

    class _UpToDateInspector:
        def get_table_names(self) -> list[str]:
            return [t.name for t in Base.metadata.sorted_tables]

        def get_columns(self, table_name: str) -> list[dict[str, Any]]:
            return [{"name": col.name} for col in Base.metadata.tables[table_name].columns]

        def get_indexes(self, table_name: str) -> list[dict[str, Any]]:
            return [{"name": idx.name} for idx in Base.metadata.tables[table_name].indexes]

        def get_check_constraints(self, table_name: str) -> list[dict[str, Any]]:
            if table_name == "email_notification_logs":
                return [
                    {
                        "name": "ck_email_notification_logs_type",
                        "sqltext": "notification_type IN ('test', 'digest', 'upcoming', 'low_balance', 'missed', 'weekly_summary')",
                    }
                ]
            if table_name == "email_notification_settings":
                return [
                    {
                        "name": "ck_email_notification_settings_weekly_summary_day",
                        "sqltext": "weekly_summary_day >= 0 AND weekly_summary_day <= 6",
                    }
                ]
            return []

    pg_engine = create_db_engine(database_url="postgresql://finance:pw@postgres:5432/ft")
    try:

        @contextmanager
        def _fake_begin() -> Any:
            yield _FakeConn()

        with (
            patch.object(pg_engine, "begin", _fake_begin),
            patch.object(database_module, "inspect", return_value=_UpToDateInspector()),
        ):
            _migrate_non_sqlite_schema_if_needed(pg_engine)

        assert executed_sql == []
    finally:
        pg_engine.dispose()


def test_migrate_non_sqlite_schema_updates_weekly_summary_check_constraints() -> None:
    executed_sql: list[str] = []

    class _FakeConn:
        def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
            executed_sql.append(str(statement))
            return MagicMock()

    class _LegacyWeeklyInspector:
        def get_table_names(self) -> list[str]:
            return ["email_notification_settings", "email_notification_logs"]

        def get_columns(self, table_name: str) -> list[dict[str, Any]]:
            return [{"name": col.name} for col in Base.metadata.tables[table_name].columns]

        def get_indexes(self, table_name: str) -> list[dict[str, Any]]:
            return [{"name": idx.name} for idx in Base.metadata.tables[table_name].indexes]

        def get_check_constraints(self, table_name: str) -> list[dict[str, Any]]:
            if table_name == "email_notification_logs":
                return [
                    {
                        "name": "ck_email_notification_logs_type",
                        "sqltext": "notification_type IN ('test', 'digest', 'upcoming', 'low_balance', 'missed')",
                    }
                ]
            return []

    pg_engine = create_db_engine(database_url="postgresql://finance:pw@postgres:5432/ft")
    try:

        @contextmanager
        def _fake_begin() -> Any:
            yield _FakeConn()

        with (
            patch.object(pg_engine, "begin", _fake_begin),
            patch.object(database_module, "inspect", return_value=_LegacyWeeklyInspector()),
        ):
            _migrate_non_sqlite_schema_if_needed(pg_engine)

        assert any(
            'ALTER TABLE "email_notification_logs" DROP CONSTRAINT IF EXISTS "ck_email_notification_logs_type"'
            in stmt
            for stmt in executed_sql
        )
        assert any(
            'ALTER TABLE "email_notification_logs" ADD CONSTRAINT "ck_email_notification_logs_type" '
            "CHECK (notification_type IN ('test', 'digest', 'upcoming', 'low_balance', 'missed', 'weekly_summary'))"
            in stmt
            for stmt in executed_sql
        )
        assert any(
            'ALTER TABLE "email_notification_settings" ADD CONSTRAINT "ck_email_notification_settings_weekly_summary_day" '
            "CHECK (weekly_summary_day >= 0 AND weekly_summary_day <= 6)"
            in stmt
            for stmt in executed_sql
        )
    finally:
        pg_engine.dispose()


def test_sqlite_resilience_middleware_is_bypassed_for_postgresql() -> None:
    pg_engine = create_db_engine(database_url="postgresql://finance:pw@postgres:5432/ft")
    try:
        serialize_predicate_calls = 0

        def _serialize_predicate() -> bool:
            nonlocal serialize_predicate_calls
            serialize_predicate_calls += 1
            return True

        mini_app = FastAPI()
        mini_app.add_middleware(
            SqliteResilienceMiddleware,
            enabled_predicate=lambda: is_sqlite_engine(pg_engine),
            serialize_writes_predicate=_serialize_predicate,
            retry_delays=(0.001, 0.001),
        )

        get_attempts = 0
        post_attempts = 0

        @mini_app.get("/api/analytics/dashboard")
        def flaky_get() -> dict[str, Any]:
            nonlocal get_attempts
            get_attempts += 1
            raise SQLAlchemyOperationalError(
                "SELECT 1", {}, sqlite3.OperationalError("disk I/O error")
            )

        @mini_app.post("/api/debts")
        def post_debt() -> dict[str, Any]:
            nonlocal post_attempts
            post_attempts += 1
            return {"ok": True}

        with TestClient(mini_app, raise_server_exceptions=False) as test_client:
            get_resp = test_client.get("/api/analytics/dashboard")
            assert get_resp.status_code == 500
            # Must NOT retry on PostgreSQL.
            assert get_attempts == 1

            post_resp = test_client.post("/api/debts", json={})
            assert post_resp.status_code == 200
            assert post_attempts == 1
            # Write serialization predicate must never be consulted on PostgreSQL.
            assert serialize_predicate_calls == 0
    finally:
        pg_engine.dispose()


def test_lifespan_logs_masked_postgresql_url(caplog: pytest.LogCaptureFixture) -> None:
    pg_engine = create_db_engine(
        database_url="postgresql://finance:SuperSecret987@postgres:5432/finance_tracking"
    )
    mini_app = FastAPI(lifespan=lifespan)
    mini_app.dependency_overrides[main_module.get_settings] = lambda: Settings(
        EMAIL_SCHEDULER_ENABLED=False
    )

    try:
        with (
            patch.object(main_module, "engine", pg_engine),
            patch.object(main_module, "init_db") as mock_init_db,
            caplog.at_level(logging.INFO, logger=main_module.logger.name),
        ):
            with TestClient(mini_app):
                pass

        mock_init_db.assert_called_once_with()
        log_output = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "PostgreSQL initialized" in log_output
        assert "postgresql+psycopg://finance:***@postgres:5432/finance_tracking" in log_output
        assert "pool=QueuePool" in log_output
        assert "SuperSecret987" not in log_output
    finally:
        pg_engine.dispose()


def test_portable_account_last4_constraint_enforces_exact_4_ascii_digits(
    db_session: Session,
) -> None:
    user = User(
        username="last4_user",
        email="last4@example.com",
        password_hash=hash_password("StrongPass123!"),
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    # Valid 4-digit strings and NULL succeed on both DebtAccount and AssetAccount.
    db_session.add_all(
        [
            DebtAccount(
                user_id=user.id,
                name="Valid Card",
                category="credit_card",
                account_last4="0429",
                balance=Decimal("100.00"),
                apr=Decimal("15.000"),
                min_payment=Decimal("25.00"),
                due_day=10,
            ),
            AssetAccount(
                user_id=user.id,
                name="Valid Checking",
                account_type="checking",
                account_last4="9012",
                balance=Decimal("500.00"),
            ),
        ]
    )
    db_session.commit()

    # Invalid values must be rejected by the portable CHECK constraint.
    for bad_last4 in ("12ab", "123", "12345", " 123", "12.4"):
        db_session.add(
            DebtAccount(
                user_id=user.id,
                name="Bad Card",
                category="credit_card",
                account_last4=bad_last4,
                balance=Decimal("100.00"),
                apr=Decimal("15.000"),
                min_payment=Decimal("25.00"),
                due_day=10,
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

        db_session.add(
            AssetAccount(
                user_id=user.id,
                name="Bad Checking",
                account_type="checking",
                account_last4=bad_last4,
                balance=Decimal("500.00"),
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()
