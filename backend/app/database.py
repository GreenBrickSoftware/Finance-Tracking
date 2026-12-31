from collections.abc import Generator
import logging
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import (
    IntegrityError as SQLAlchemyIntegrityError,
    OperationalError as SQLAlchemyOperationalError,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateIndex, CreateTable

from app.config import get_settings

logger = logging.getLogger(__name__)

_ENGINE_SQLITE_CONFIG: WeakKeyDictionary[Engine, dict[str, Any]] = WeakKeyDictionary()

ALLOWED_SQLITE_JOURNAL_MODES: frozenset[str] = frozenset(
    {"WAL", "DELETE", "TRUNCATE", "PERSIST", "MEMORY", "OFF"}
)
_FUSE_OR_NETWORK_FSTYPES: frozenset[str] = frozenset(
    {"gcsfuse", "nfs", "nfs4", "cifs", "smb3", "9p"}
)
_SQLITE_HEADER_MAGIC = b"SQLite format 3\x00"
_TRANSIENT_SQLITE_ERROR_SUBSTRINGS: tuple[str, ...] = (
    "disk i/o error",
    "database is locked",
    "database table is locked",
)


class Base(DeclarativeBase):
    """SQLAlchemy declarative base for all ORM models."""


def is_cloud_run_environment() -> bool:
    """Return True when running inside Google Cloud Run (K_SERVICE or K_REVISION set)."""
    return bool(os.environ.get("K_SERVICE") or os.environ.get("K_REVISION"))


def _unescape_proc_mount_path(raw_path: str) -> str:
    return (
        raw_path.replace(r"\040", " ")
        .replace(r"\011", "\t")
        .replace(r"\012", "\n")
        .replace(r"\134", "\\")
    )


def _find_mount_fstype(
    target_posix_path: str,
    *,
    proc_mounts_path: Path = Path("/proc/mounts"),
) -> str | None:
    """Find the filesystem type of the longest matching mount point in /proc/mounts."""
    if not proc_mounts_path.is_file():
        return None
    try:
        lines = proc_mounts_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None

    target = PurePosixPath(target_posix_path)
    best_depth = -1
    best_fstype: str | None = None

    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        mount_point_str = _unescape_proc_mount_path(parts[1])
        fstype = parts[2].strip().lower()
        if not mount_point_str.startswith("/"):
            continue
        mount_path = PurePosixPath(mount_point_str)
        if target == mount_path or target.is_relative_to(mount_path):
            depth = len(mount_path.parts)
            if depth >= best_depth:
                best_depth = depth
                best_fstype = fstype

    return best_fstype


def _is_fuse_or_network_fstype(fstype: str | None) -> bool:
    if not fstype:
        return False
    normalized = fstype.strip().lower()
    return (
        normalized.startswith("fuse")
        or "gcsfuse" in normalized
        or normalized in _FUSE_OR_NETWORK_FSTYPES
    )


def is_fuse_or_network_mount(
    path: Path | str,
    *,
    proc_mounts_path: Path = Path("/proc/mounts"),
) -> bool:
    """Return True if `path` resides on a FUSE or network filesystem (e.g., GCS FUSE, NFS)."""
    raw_str = str(path)
    if raw_str == ":memory:":
        return False

    # If a caller supplies a POSIX path on non-POSIX hosts (e.g., unit tests with fake /proc/mounts),
    # match it directly; on POSIX hosts, resolve the nearest existing ancestor to follow symlinks.
    if os.name == "posix":
        p = Path(raw_str)
        existing = p
        tail_parts: list[str] = []
        while not existing.exists() and existing != existing.parent:
            tail_parts.append(existing.name)
            existing = existing.parent
        try:
            resolved = existing.resolve()
        except OSError:
            resolved = existing
        for part in reversed(tail_parts):
            resolved = resolved / part
        posix_target = resolved.as_posix()
    else:
        posix_target = raw_str.replace("\\", "/")
        if not posix_target.startswith("/"):
            return False

    fstype = _find_mount_fstype(posix_target, proc_mounts_path=proc_mounts_path)
    return _is_fuse_or_network_fstype(fstype)


def is_fuse_or_cloud_run_sqlite(
    database_path: str,
    *,
    proc_mounts_path: Path = Path("/proc/mounts"),
) -> bool:
    """Return True when SQLite runs on Cloud Run or a FUSE/network mount where WAL & pooling are unsafe."""
    if database_path == ":memory:":
        return False
    return is_cloud_run_environment() or is_fuse_or_network_mount(
        database_path,
        proc_mounts_path=proc_mounts_path,
    )


def resolve_sqlite_journal_mode(
    database_path: str,
    configured_mode: str | None = None,
    *,
    proc_mounts_path: Path = Path("/proc/mounts"),
) -> str:
    """Resolve the effective SQLite journal mode (explicit override > Cloud Run/FUSE DELETE > local WAL)."""
    raw_override = configured_mode
    if raw_override is None:
        raw_override = os.environ.get("SQLITE_JOURNAL_MODE")
    if raw_override is None:
        raw_override = get_settings().SQLITE_JOURNAL_MODE

    if raw_override is not None and raw_override.strip():
        normalized = raw_override.strip().upper()
        if normalized not in ALLOWED_SQLITE_JOURNAL_MODES:
            allowed = ", ".join(sorted(ALLOWED_SQLITE_JOURNAL_MODES))
            raise ValueError(
                f"Invalid SQLITE_JOURNAL_MODE {raw_override!r}; expected one of: {allowed}"
            )
        return normalized

    if database_path == ":memory:":
        return "WAL"

    if is_fuse_or_cloud_run_sqlite(database_path, proc_mounts_path=proc_mounts_path):
        return "DELETE"

    return "WAL"


def is_transient_sqlite_error(exc: BaseException) -> bool:
    """Return True if `exc` (or its wrapped cause) is a transient SQLite I/O or lock error."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (sqlite3.OperationalError, SQLAlchemyOperationalError)):
            msg = str(current).lower()
            if any(token in msg for token in _TRANSIENT_SQLITE_ERROR_SUBSTRINGS):
                return True
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException) and id(orig) not in seen:
            current = orig
            continue
        current = current.__cause__ or current.__context__
    return False


def _set_sqlite_pragmas(
    dbapi_connection: Any,
    _connection_record: Any,
    *,
    journal_mode: str = "WAL",
    busy_timeout_ms: int = 30000,
) -> None:
    """Enforce busy timeout, foreign keys, in-memory temp store, and journal mode on every SQLite connection."""
    target_mode = journal_mode.strip().upper()
    if target_mode not in ALLOWED_SQLITE_JOURNAL_MODES:
        target_mode = "DELETE"
    timeout_ms = max(1000, int(busy_timeout_ms))

    cursor = dbapi_connection.cursor()
    try:
        # Set busy_timeout FIRST so any subsequent PRAGMA waits instead of failing immediately.
        cursor.execute(f"PRAGMA busy_timeout={timeout_ms};")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA temp_store=MEMORY;")

        # Read current journal_mode first to avoid unnecessary write locks on every pooled open.
        current_mode = ""
        try:
            row = cursor.execute("PRAGMA journal_mode;").fetchone()
            if row and row[0] is not None:
                current_mode = str(row[0]).strip().upper()
        except sqlite3.OperationalError as exc:
            logger.warning("Failed to inspect SQLite journal_mode (%s).", exc)

        if current_mode != target_mode:
            try:
                cursor.execute(f"PRAGMA journal_mode={target_mode};")
            except sqlite3.OperationalError as exc:
                if target_mode == "WAL":
                    logger.warning(
                        "Failed to enable SQLite WAL mode (%s); falling back to DELETE journal mode.",
                        exc,
                    )
                    try:
                        cursor.execute("PRAGMA journal_mode=DELETE;")
                    except sqlite3.OperationalError as fallback_exc:
                        logger.warning(
                            "Fallback PRAGMA journal_mode=DELETE also failed (%s).",
                            fallback_exc,
                        )
                else:
                    logger.warning(
                        "Failed to set SQLite journal_mode=%s (%s); keeping current mode %r.",
                        target_mode,
                        exc,
                        current_mode,
                    )
    finally:
        cursor.close()


def _db_file_has_wal_state(db_file: Path) -> bool:
    """Return True if a SQLite DB file header indicates WAL mode or -wal/-shm sidecars exist."""
    wal_file = Path(f"{db_file}-wal")
    shm_file = Path(f"{db_file}-shm")
    if wal_file.exists() or shm_file.exists():
        return True
    try:
        with db_file.open("rb") as fh:
            header = fh.read(20)
        return (
            len(header) >= 20
            and header[:16] == _SQLITE_HEADER_MAGIC
            and (header[18] == 2 or header[19] == 2)
        )
    except OSError:
        return False


def _transition_wal_to_rollback_if_needed(
    database_path: str,
    target_journal_mode: str,
    busy_timeout_ms: int = 30000,
) -> None:
    """Safely checkpoint and convert an existing WAL-mode DB to a rollback journal mode without -shm mmap.

    Using PRAGMA locking_mode=EXCLUSIVE prior to checkpointing instructs SQLite to keep the
    WAL index in heap memory instead of mmapping a -shm file, which prevents `disk I/O error`
    on GCS FUSE / Cloud Run volumes when upgrading an existing WAL-mode production database.
    """
    if database_path == ":memory:":
        return
    target = target_journal_mode.strip().upper()
    if target == "WAL" or target not in ALLOWED_SQLITE_JOURNAL_MODES:
        return

    db_file = Path(database_path)
    if not db_file.exists() or not _db_file_has_wal_state(db_file):
        return

    timeout_ms = max(1000, int(busy_timeout_ms))
    wal_file = Path(f"{db_file}-wal")
    shm_file = Path(f"{db_file}-shm")

    logger.info(
        "Transitioning existing SQLite database %s from WAL to %s mode (exclusive no-shm checkpoint).",
        db_file,
        target,
    )

    conn: sqlite3.Connection | None = None
    switched_mode = ""
    try:
        conn = sqlite3.connect(
            str(db_file),
            timeout=timeout_ms / 1000.0,
            isolation_level=None,
        )
        cur = conn.cursor()
        try:
            cur.execute(f"PRAGMA busy_timeout={timeout_ms};")
            cur.execute("PRAGMA temp_store=MEMORY;")
            cur.execute("PRAGMA locking_mode=EXCLUSIVE;")
            try:
                cur.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.OperationalError as exc:
                logger.warning("WAL checkpoint prior to mode switch reported: %s", exc)
            row = cur.execute(f"PRAGMA journal_mode={target};").fetchone()
            switched_mode = str(row[0]).strip().upper() if row and row[0] is not None else ""
            cur.execute("PRAGMA locking_mode=NORMAL;")
            # Perform a lightweight read so SQLite releases the exclusive lock before closing.
            cur.execute("SELECT 1;").fetchone()
        finally:
            cur.close()
    except sqlite3.OperationalError as exc:
        logger.warning(
            "Unable to transition SQLite database %s from WAL to %s (%s); continuing startup.",
            db_file,
            target,
            exc,
        )
    finally:
        if conn is not None:
            conn.close()

    # After cleanly leaving WAL mode (and once -wal is gone or empty), remove any leftover -shm file.
    if switched_mode and switched_mode != "WAL":
        wal_empty_or_absent = (not wal_file.exists()) or wal_file.stat().st_size == 0
        if wal_empty_or_absent and shm_file.exists():
            try:
                shm_file.unlink()
            except OSError as exc:
                logger.warning("Could not remove stale SQLite -shm file %s: %s", shm_file, exc)


def build_sqlite_url(database_path: str, *, create_parent_dir: bool = True) -> str:
    """Convert a filesystem path or :memory: into a SQLAlchemy SQLite URL."""
    if database_path == ":memory:":
        return "sqlite:///:memory:"
    db_file = Path(database_path)
    if create_parent_dir:
        db_file.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_file.as_posix()}"


def normalize_database_url(database_url: str | None) -> str | None:
    """Normalize an explicit DATABASE_URL for SQLAlchemy + psycopg v3.

    Empty or whitespace-only values return None so callers cleanly fall back to SQLite.
    ``postgres://`` and ``postgresql://`` are normalized to ``postgresql+psycopg://``,
    while explicit driver URLs (e.g., ``postgresql+psycopg://`` or ``sqlite:///``) are
    preserved intact.
    """
    if database_url is None:
        return None
    cleaned = database_url.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if lower.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if lower.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def resolve_database_url(
    *,
    database_url: str | None = None,
    database_path: str | None = None,
    create_sqlite_parent_dir: bool = True,
) -> str:
    """Resolve the effective SQLAlchemy database URL (non-empty DATABASE_URL > DATABASE_PATH)."""
    normalized_url = normalize_database_url(database_url)
    if normalized_url is not None:
        parsed = make_url(normalized_url)
        if (
            create_sqlite_parent_dir
            and parsed.get_backend_name() == "sqlite"
            and parsed.database
            and parsed.database != ":memory:"
        ):
            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
        return normalized_url

    effective_path = database_path if database_path is not None else get_settings().DATABASE_PATH
    return build_sqlite_url(effective_path, create_parent_dir=create_sqlite_parent_dir)


def format_safe_database_url(url_or_engine: Engine | URL | str) -> str:
    """Format a database URL with credentials masked so passwords are never logged."""
    if isinstance(url_or_engine, Engine):
        url_obj = url_or_engine.url
    elif isinstance(url_or_engine, URL):
        url_obj = url_or_engine
    else:
        url_obj = make_url(url_or_engine)
    return url_obj.render_as_string(hide_password=True)


def create_db_engine(
    database_path: str | None = None,
    *,
    database_url: str | None = None,
    journal_mode: str | None = None,
    busy_timeout_ms: int | None = None,
    use_null_pool: bool | None = None,
    proc_mounts_path: Path = Path("/proc/mounts"),
    pool_size: int | None = None,
    max_overflow: int | None = None,
    pool_recycle: int | None = None,
) -> Engine:
    """Create a SQLAlchemy engine for PostgreSQL (via DATABASE_URL) or SQLite (via DATABASE_PATH)."""
    effective_url_input = database_url
    effective_path_input = database_path
    if effective_url_input is None and effective_path_input is None:
        app_settings = get_settings()
        effective_url_input = app_settings.DATABASE_URL
        effective_path_input = app_settings.DATABASE_PATH

    resolved_url = resolve_database_url(
        database_url=effective_url_input,
        database_path=effective_path_input,
        create_sqlite_parent_dir=True,
    )
    parsed_url = make_url(resolved_url)
    backend_name = parsed_url.get_backend_name()

    if backend_name != "sqlite":
        app_settings = get_settings()
        engine_kwargs: dict[str, Any] = {
            "future": True,
            "pool_pre_ping": True,
        }
        if use_null_pool:
            engine_kwargs["poolclass"] = NullPool
        else:
            effective_pool_size = max(
                1,
                int(pool_size if pool_size is not None else app_settings.DATABASE_POOL_SIZE),
            )
            effective_max_overflow = max(
                0,
                int(
                    max_overflow
                    if max_overflow is not None
                    else app_settings.DATABASE_MAX_OVERFLOW
                ),
            )
            effective_pool_recycle = int(
                pool_recycle
                if pool_recycle is not None
                else app_settings.DATABASE_POOL_RECYCLE_SECONDS
            )
            engine_kwargs["pool_size"] = effective_pool_size
            engine_kwargs["max_overflow"] = effective_max_overflow
            engine_kwargs["pool_recycle"] = effective_pool_recycle
        return create_engine(resolved_url, **engine_kwargs)

    effective_sqlite_path = (
        effective_path_input
        if normalize_database_url(effective_url_input) is None and effective_path_input is not None
        else (parsed_url.database or ":memory:")
    )
    effective_journal_mode = resolve_sqlite_journal_mode(
        effective_sqlite_path,
        configured_mode=journal_mode,
        proc_mounts_path=proc_mounts_path,
    )
    effective_busy_timeout = max(
        1000,
        int(
            busy_timeout_ms
            if busy_timeout_ms is not None
            else get_settings().SQLITE_BUSY_TIMEOUT_MS
        ),
    )
    is_fuse_or_cloud_run = is_fuse_or_cloud_run_sqlite(
        effective_sqlite_path,
        proc_mounts_path=proc_mounts_path,
    )
    effective_null_pool = (
        use_null_pool
        if use_null_pool is not None
        else (
            effective_sqlite_path != ":memory:"
            and (is_fuse_or_cloud_run or effective_journal_mode != "WAL")
        )
    )

    sqlite_engine_kwargs: dict[str, Any] = {
        "connect_args": {
            "check_same_thread": False,
            "timeout": max(1.0, effective_busy_timeout / 1000.0),
        },
        "future": True,
    }
    if effective_sqlite_path == ":memory:":
        sqlite_engine_kwargs["poolclass"] = StaticPool
    elif effective_null_pool:
        # On Cloud Run / GCS FUSE, NullPool closes file handles after each request so
        # GCS object replacements on write never leave stale open fds (ESTALE -> disk I/O error).
        sqlite_engine_kwargs["poolclass"] = NullPool
    else:
        sqlite_engine_kwargs["pool_pre_ping"] = True

    db_engine = create_engine(resolved_url, **sqlite_engine_kwargs)
    _ENGINE_SQLITE_CONFIG[db_engine] = {
        "sqlite_database_path": effective_sqlite_path,
        "sqlite_journal_mode": effective_journal_mode,
        "sqlite_busy_timeout_ms": effective_busy_timeout,
        "sqlite_use_null_pool": effective_null_pool,
        "sqlite_is_fuse_or_cloud_run": is_fuse_or_cloud_run,
    }

    def _on_connect(dbapi_connection: Any, connection_record: Any) -> None:
        _set_sqlite_pragmas(
            dbapi_connection,
            connection_record,
            journal_mode=effective_journal_mode,
            busy_timeout_ms=effective_busy_timeout,
        )

    event.listen(db_engine, "connect", _on_connect)
    return db_engine


def is_sqlite_engine(target_engine: Engine | None = None) -> bool:
    """Return True if the active engine uses the SQLite dialect."""
    active_engine = target_engine or engine
    return active_engine.dialect.name == "sqlite"


def is_postgresql_engine(target_engine: Engine | None = None) -> bool:
    """Return True if the active engine uses the PostgreSQL dialect."""
    active_engine = target_engine or engine
    return active_engine.dialect.name == "postgresql"


def get_engine_sqlite_config(target_engine: Engine | None = None) -> dict[str, Any]:
    """Return resolved SQLite runtime configuration metadata for the given engine."""
    active_engine = target_engine or engine
    return dict(_ENGINE_SQLITE_CONFIG.get(active_engine, {}))


_startup_settings = get_settings()
engine: Engine = create_db_engine(
    database_path=_startup_settings.DATABASE_PATH,
    database_url=_startup_settings.DATABASE_URL,
    pool_size=_startup_settings.DATABASE_POOL_SIZE,
    max_overflow=_startup_settings.DATABASE_MAX_OVERFLOW,
    pool_recycle=_startup_settings.DATABASE_POOL_RECYCLE_SECONDS,
)
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def should_serialize_sqlite_writes(target_engine: Engine | None = None) -> bool:
    """Return True when the active engine is SQLite so concurrent mutating requests serialize cleanly."""
    return is_sqlite_engine(target_engine)


def lock_for_update(stmt: Any, db: Session) -> Any:
    """Apply SELECT ... FOR UPDATE on dialects that support row-level locking (e.g. PostgreSQL)."""
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        return stmt.with_for_update()
    return stmt


def _table_needs_migration(
    table_name: str,
    create_sql: str,
    existing_columns: set[str],
) -> bool:
    """Return True if an existing SQLite table lacks required columns or updated CHECK constraints."""
    if table_name == "users":
        return (
            "role" not in existing_columns
            or "workspace_owner_id" not in existing_columns
            or "token_version" not in existing_columns
            or "default_forecast_asset_ids_json" not in existing_columns
            or "'read_only'" not in create_sql
        )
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
            or "applied_balance_delta" not in existing_columns
            or "entry_type" not in existing_columns
            or "source_asset_id" not in existing_columns
            or "'interest_charge'" not in create_sql
            or "'charge'" not in create_sql
        )
    if table_name == "scheduled_debt_charges":
        required = {
            "id",
            "user_id",
            "debt_account_id",
            "title",
            "estimated_amount",
            "frequency",
            "next_date",
            "end_date",
            "is_active",
            "note",
            "last_reconciled_date",
            "created_at",
            "updated_at",
        }
        return not required.issubset(existing_columns)
    if table_name == "asset_accounts":
        return (
            "'property'" not in create_sql
            or "'annuity'" not in create_sql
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
            "weekly_summary_enabled",
            "weekly_summary_day",
            "last_evaluated_at",
            "last_sent_at",
            "last_error",
            "created_at",
            "updated_at",
        }
        return not required.issubset(existing_columns) or "weekly_summary_day" not in create_sql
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
        return not required.issubset(existing_columns) or "'weekly_summary'" not in create_sql
    if table_name == "in_app_notifications":
        required = {
            "workspace_owner_id",
            "notification_type",
            "dedupe_key",
            "title",
            "body",
            "severity",
            "is_read",
            "is_dismissed",
            "read_at",
            "created_at",
        }
        return not required.issubset(existing_columns)
    if table_name == "ai_assistant_settings":
        return "system_instructions" not in existing_columns
    return False


def _migrate_sqlite_schema_if_needed(active_engine: Engine) -> None:
    """Idempotently migrate legacy SQLite tables (missing columns & updated CHECK constraints)."""
    if active_engine.dialect.name != "sqlite":
        return

    migratable_tables = (
        "users",
        "debt_accounts",
        "debt_payments",
        "scheduled_debt_charges",
        "asset_accounts",
        "scheduled_cashflows",
        "cashflow_ledger",
        "email_notification_settings",
        "email_notification_logs",
        "in_app_notifications",
        "ai_assistant_settings",
    )

    existing_columns_by_table: dict[str, set[str]] = {}
    with active_engine.connect() as conn:
        inspector = inspect(conn)
        existing_tables = set(inspector.get_table_names())
        tables_to_rebuild: list[tuple[str, list[str]]] = []
        for table_name in migratable_tables:
            if table_name not in existing_tables:
                continue
            existing_col_list = [col["name"] for col in inspector.get_columns(table_name)]
            existing_columns_by_table[table_name] = set(existing_col_list)
            check_constraints_sql = " ".join(
                str(ck.get("sqltext") or "")
                for ck in inspector.get_check_constraints(table_name)
            )
            if _table_needs_migration(table_name, check_constraints_sql, set(existing_col_list)):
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
            in_txn = False
            try:
                cursor.execute("BEGIN IMMEDIATE;")
                in_txn = True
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
                    ledger_cols = (
                        {col.name for col in Base.metadata.tables["cashflow_ledger"].columns}
                        if "cashflow_ledger" in rebuilt_map
                        else existing_columns_by_table.get("cashflow_ledger", set())
                    )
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
                in_txn = False
            except Exception:
                if in_txn:
                    cursor.execute("ROLLBACK;")
                raise
            finally:
                cursor.execute("PRAGMA foreign_keys = ON;")
        finally:
            cursor.close()
    finally:
        driver_conn.isolation_level = prev_isolation
        raw_conn.close()


def _compile_add_column_ddl(table_name: str, column: Any, dialect: Any) -> str:
    """Compile a dialect-aware ALTER TABLE ... ADD COLUMN DDL statement."""
    preparer = dialect.identifier_preparer
    quoted_table = preparer.quote(table_name)
    quoted_col = preparer.quote(column.name)
    col_type = column.type.compile(dialect=dialect)

    parts = [f"ALTER TABLE {quoted_table} ADD COLUMN {quoted_col} {col_type}"]
    if column.server_default is not None:
        default_arg = column.server_default.arg
        if isinstance(default_arg, str):
            default_sql = default_arg
        else:
            default_sql = str(
                default_arg.compile(
                    dialect=dialect,
                    compile_kwargs={"literal_binds": True},
                )
            )
        parts.append(f"DEFAULT {default_sql}")

    if not column.nullable and column.server_default is not None:
        parts.append("NOT NULL")
    return " ".join(parts)


def _migrate_non_sqlite_schema_if_needed(active_engine: Engine) -> None:
    """Idempotently add missing columns and indexes on PostgreSQL / non-SQLite dialects."""
    with active_engine.begin() as conn:
        inspector = inspect(conn)
        existing_tables = set(inspector.get_table_names())

        for table_obj in Base.metadata.sorted_tables:
            table_name = table_obj.name
            if table_name not in existing_tables:
                continue

            existing_columns = {col["name"] for col in inspector.get_columns(table_name)}
            for column in table_obj.columns:
                if column.name not in existing_columns:
                    ddl = _compile_add_column_ddl(table_name, column, active_engine.dialect)
                    conn.execute(text(ddl))

            existing_indexes = {
                idx["name"]
                for idx in inspector.get_indexes(table_name)
                if idx.get("name")
            }
            for idx in table_obj.indexes:
                if idx.name and idx.name not in existing_indexes:
                    idx_ddl = str(
                        CreateIndex(idx, if_not_exists=True).compile(
                            dialect=active_engine.dialect
                        )
                    )
                    try:
                        with conn.begin_nested():
                            conn.execute(text(idx_ddl))
                    except SQLAlchemyIntegrityError:
                        logger.error(
                            "Could not create unique index %s on %s due to existing duplicate rows; "
                            "resolve case-variant duplicates manually to enable DB-level enforcement.",
                            idx.name,
                            table_name,
                        )

        if "email_notification_logs" in existing_tables:
            log_checks = inspector.get_check_constraints("email_notification_logs")
            log_type_ck = next(
                (ck for ck in log_checks if ck.get("name") == "ck_email_notification_logs_type"),
                None,
            )
            log_type_sql = str((log_type_ck or {}).get("sqltext") or "")
            if "'weekly_summary'" not in log_type_sql:
                conn.execute(
                    text(
                        'ALTER TABLE "email_notification_logs" '
                        'DROP CONSTRAINT IF EXISTS "ck_email_notification_logs_type"'
                    )
                )
                conn.execute(
                    text(
                        'ALTER TABLE "email_notification_logs" '
                        'ADD CONSTRAINT "ck_email_notification_logs_type" '
                        "CHECK (notification_type IN ('test', 'digest', 'upcoming', 'low_balance', 'missed', 'weekly_summary'))"
                    )
                )

        if "email_notification_settings" in existing_tables:
            settings_checks = inspector.get_check_constraints("email_notification_settings")
            settings_check_names = {
                ck.get("name") for ck in settings_checks if ck.get("name")
            }
            if "ck_email_notification_settings_weekly_summary_day" not in settings_check_names:
                conn.execute(
                    text(
                        'ALTER TABLE "email_notification_settings" '
                        'ADD CONSTRAINT "ck_email_notification_settings_weekly_summary_day" '
                        "CHECK (weekly_summary_day >= 0 AND weekly_summary_day <= 6)"
                    )
                )


def _ensure_sqlite_indexes(active_engine: Engine) -> None:
    """Idempotently create any missing metadata indexes on existing SQLite tables."""
    with active_engine.connect() as conn:
        inspector = inspect(conn)
        existing_tables = set(inspector.get_table_names())
        missing_indexes: list[tuple[str, Any]] = []
        for table_obj in Base.metadata.sorted_tables:
            table_name = table_obj.name
            if table_name not in existing_tables:
                continue
            existing_indexes = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT name FROM sqlite_master "
                        "WHERE type = 'index' AND tbl_name = :table_name"
                    ),
                    {"table_name": table_name},
                )
                if row[0]
            }
            for idx in table_obj.indexes:
                if idx.name and idx.name not in existing_indexes:
                    missing_indexes.append((table_name, idx))

    for table_name, idx in missing_indexes:
        idx_ddl = str(
            CreateIndex(idx, if_not_exists=True).compile(dialect=active_engine.dialect)
        )
        try:
            with active_engine.begin() as conn:
                conn.execute(text(idx_ddl))
        except SQLAlchemyIntegrityError:
            logger.error(
                "Could not create unique index %s on %s due to existing duplicate rows; "
                "resolve case-variant duplicates manually to enable DB-level enforcement.",
                idx.name,
                table_name,
            )


def init_db(target_engine: Engine | None = None) -> None:
    """Idempotently create and migrate all database tables."""
    # Ensure ORM models are imported and registered on Base.metadata.
    import app.models  # noqa: F401

    active_engine = target_engine or engine
    if active_engine.dialect.name == "sqlite":
        cfg = get_engine_sqlite_config(active_engine)
        db_path = cfg.get("sqlite_database_path") or active_engine.url.database
        target_journal = str(cfg.get("sqlite_journal_mode") or "WAL")
        busy_timeout = int(
            cfg.get("sqlite_busy_timeout_ms") or get_settings().SQLITE_BUSY_TIMEOUT_MS
        )
        if db_path and db_path != ":memory:":
            _transition_wal_to_rollback_if_needed(
                str(db_path),
                target_journal,
                busy_timeout_ms=busy_timeout,
            )

    Base.metadata.create_all(bind=active_engine)
    if active_engine.dialect.name == "sqlite":
        _migrate_sqlite_schema_if_needed(active_engine)
        _ensure_sqlite_indexes(active_engine)
    else:
        _migrate_non_sqlite_schema_if_needed(active_engine)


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
