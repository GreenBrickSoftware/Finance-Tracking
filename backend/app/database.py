from collections.abc import Generator
from pathlib import Path
import re
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateIndex, CreateTable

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


def _table_needs_migration(
    table_name: str,
    create_sql: str,
    existing_columns: set[str],
) -> bool:
    """Return True if an existing SQLite table lacks required columns or updated CHECK constraints."""
    if table_name == "debt_accounts":
        return (
            "'mortgage'" not in create_sql
            or "account_last4" not in existing_columns
            or "notes" not in existing_columns
            or "original_balance" not in existing_columns
        )
    if table_name == "debt_payments":
        return (
            "principal_amount" not in existing_columns
            or "interest_amount" not in existing_columns
            or "escrow_amount" not in existing_columns
            or "entry_type" not in existing_columns
            or "source_asset_id" not in existing_columns
            or "'interest_charge'" not in create_sql
        )
    if table_name == "asset_accounts":
        return (
            "'property'" not in create_sql
            or "'primary_home'" not in create_sql
            or "'rental_property'" not in create_sql
            or "'real_estate'" not in create_sql
            or "account_last4" not in existing_columns
            or "notes" not in existing_columns
        )
    if table_name == "scheduled_cashflows":
        return (
            "'transfer'" not in create_sql
            or "to_asset_account_id" not in existing_columns
        )
    if table_name == "cashflow_ledger":
        return (
            "'transfer'" not in create_sql
            or "to_asset_account_id" not in existing_columns
            or "linked_debt_id" not in existing_columns
            or "linked_payment_id" not in existing_columns
            or "is_recurring" not in existing_columns
            or "is_reversed" not in existing_columns
            or "reversed_entry_id" not in existing_columns
        )
    if table_name == "email_notification_settings":
        required = {
            "enabled",
            "smtp_host",
            "smtp_port",
            "smtp_security",
            "smtp_username",
            "smtp_password_encrypted",
            "from_email",
            "from_name",
            "to_email",
            "upcoming_enabled",
            "upcoming_days",
            "low_balance_enabled",
            "low_balance_days",
            "low_balance_threshold",
            "missed_items_enabled",
            "digest_hour_utc",
            "last_evaluated_at",
            "last_sent_at",
            "last_error",
            "created_at",
            "updated_at",
        }
        return not required.issubset(existing_columns)
    if table_name == "email_notification_logs":
        required = {
            "user_id",
            "notification_type",
            "dedupe_key",
            "subject",
            "recipient",
            "status",
            "error_message",
            "sent_at",
        }
        return not required.issubset(existing_columns)
    return False


def _migrate_sqlite_schema_if_needed(active_engine: Engine) -> None:
    """Idempotently migrate legacy SQLite tables (missing columns & updated CHECK constraints)."""
    if active_engine.dialect.name != "sqlite":
        return

    migratable_tables = (
        "debt_accounts",
        "debt_payments",
        "asset_accounts",
        "scheduled_cashflows",
        "cashflow_ledger",
        "email_notification_settings",
        "email_notification_logs",
    )

    with active_engine.connect() as conn:
        master_rows = dict(
            conn.execute(
                text("SELECT name, sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL")
            ).fetchall()
        )
        tables_to_rebuild: list[tuple[str, list[str]]] = []
        for table_name in migratable_tables:
            create_sql = master_rows.get(table_name)
            if not create_sql:
                continue
            col_rows = conn.execute(text(f'PRAGMA table_info("{table_name}");')).fetchall()
            existing_col_list = [row[1] for row in col_rows]
            if _table_needs_migration(table_name, create_sql, set(existing_col_list)):
                tables_to_rebuild.append((table_name, existing_col_list))

    if not tables_to_rebuild:
        return

    raw_conn = active_engine.raw_connection()
    driver_conn = getattr(raw_conn, "driver_connection", raw_conn)
    prev_isolation = driver_conn.isolation_level
    try:
        driver_conn.rollback()
        driver_conn.isolation_level = None
        cursor = driver_conn.cursor()
        try:
            # PRAGMA foreign_keys must be toggled outside an active transaction in SQLite.
            cursor.execute("PRAGMA foreign_keys = OFF;")
            cursor.execute("BEGIN IMMEDIATE;")
            try:
                for table_name, existing_cols in tables_to_rebuild:
                    table_obj = Base.metadata.tables[table_name]
                    temp_name = f"{table_name}__migration_new"
                    cursor.execute(f'DROP TABLE IF EXISTS "{temp_name}";')

                    ddl = str(CreateTable(table_obj).compile(dialect=active_engine.dialect)).strip()
                    temp_ddl = re.sub(
                        rf'^(CREATE\s+TABLE\s+)(["`]?){re.escape(table_name)}\2(\s*\()',
                        rf'\1"{temp_name}"\3',
                        ddl,
                        count=1,
                        flags=re.IGNORECASE,
                    )
                    if temp_ddl == ddl:
                        raise RuntimeError(f"Failed to rewrite CREATE TABLE DDL for {table_name}")

                    cursor.execute(temp_ddl)

                    target_cols = [col.name for col in table_obj.columns]
                    common_cols = [c for c in target_cols if c in existing_cols]
                    quoted_cols = ", ".join(f'"{c}"' for c in common_cols)
                    cursor.execute(
                        f'INSERT INTO "{temp_name}" ({quoted_cols}) '
                        f'SELECT {quoted_cols} FROM "{table_name}";'
                    )
                    cursor.execute(f'DROP TABLE "{table_name}";')
                    cursor.execute(f'ALTER TABLE "{temp_name}" RENAME TO "{table_name}";')

                    for idx in table_obj.indexes:
                        idx_ddl = str(
                            CreateIndex(idx, if_not_exists=True).compile(
                                dialect=active_engine.dialect
                            )
                        )
                        cursor.execute(idx_ddl)

                    if table_name == "cashflow_ledger" and "is_recurring" not in existing_cols:
                        cursor.execute(
                            """
                            UPDATE cashflow_ledger
                            SET is_recurring = 1
                            WHERE scheduled_id IS NOT NULL
                              AND EXISTS (
                                SELECT 1 FROM scheduled_cashflows sc
                                WHERE sc.id = cashflow_ledger.scheduled_id
                                  AND sc.frequency != 'one_time'
                              );
                            """
                        )

                rebuilt_map = dict(tables_to_rebuild)
                if (
                    "debt_payments" in rebuilt_map
                    and "source_asset_id" not in rebuilt_map["debt_payments"]
                ):
                    ledger_cols = {
                        row[1]
                        for row in cursor.execute('PRAGMA table_info("cashflow_ledger");').fetchall()
                    }
                    if "linked_payment_id" in ledger_cols and "is_reversed" in ledger_cols:
                        cursor.execute(
                            """
                            UPDATE debt_payments
                            SET source_asset_id = (
                                SELECT cl.asset_account_id
                                FROM cashflow_ledger cl
                                WHERE cl.linked_payment_id = debt_payments.id
                                  AND cl.is_reversed = 0
                                ORDER BY cl.id DESC
                                LIMIT 1
                            )
                            WHERE entry_type = 'payment'
                              AND source_asset_id IS NULL;
                            """
                        )

                fk_violations = cursor.execute("PRAGMA foreign_key_check;").fetchall()
                if fk_violations:
                    raise RuntimeError(
                        f"Foreign key check failed after SQLite schema migration: {fk_violations}"
                    )
                cursor.execute("COMMIT;")
            except Exception:
                cursor.execute("ROLLBACK;")
                raise
            finally:
                cursor.execute("PRAGMA foreign_keys = ON;")
        finally:
            cursor.close()
    finally:
        driver_conn.isolation_level = prev_isolation
        raw_conn.close()


def init_db(target_engine: Engine | None = None) -> None:
    """Idempotently create and migrate all database tables."""
    # Ensure ORM models are imported and registered on Base.metadata.
    import app.models  # noqa: F401

    active_engine = target_engine or engine
    Base.metadata.create_all(bind=active_engine)
    _migrate_sqlite_schema_if_needed(active_engine)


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
