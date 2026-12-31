from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.database import create_db_engine, init_db
from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    DebtPayment,
    ScheduledCashflow,
    User,
)

EXPECTED_TABLES = {
    "users": {"id", "username", "email", "password_hash", "created_at"},
    "debt_accounts": {
        "id",
        "user_id",
        "name",
        "category",
        "account_last4",
        "notes",
        "balance",
        "original_balance",
        "apr",
        "min_payment",
        "due_day",
        "credit_limit",
        "is_active",
        "updated_at",
    },
    "debt_payments": {
        "id",
        "debt_account_id",
        "user_id",
        "source_asset_id",
        "entry_type",
        "amount",
        "principal_amount",
        "interest_amount",
        "escrow_amount",
        "payment_date",
        "note",
        "created_at",
    },
    "scheduled_debt_charges": {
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
    },
    "asset_accounts": {
        "id",
        "user_id",
        "name",
        "account_type",
        "subtype",
        "account_last4",
        "notes",
        "balance",
        "updated_at",
    },
    "scheduled_cashflows": {
        "id",
        "user_id",
        "asset_account_id",
        "to_asset_account_id",
        "linked_debt_id",
        "title",
        "flow_type",
        "amount",
        "frequency",
        "next_date",
        "end_date",
        "is_active",
    },
    "cashflow_ledger": {
        "id",
        "user_id",
        "asset_account_id",
        "to_asset_account_id",
        "linked_debt_id",
        "linked_payment_id",
        "scheduled_id",
        "title",
        "flow_type",
        "amount",
        "posted_date",
        "is_recurring",
        "is_reversed",
        "reversed_entry_id",
    },
    "payoff_plans": {
        "id",
        "user_id",
        "strategy",
        "goal_date",
        "extra_monthly_payment",
        "target_monthly_payment",
        "baseline_total_debt",
        "plan_start_date",
        "plan_snapshot_json",
        "created_at",
        "updated_at",
    },
    "email_notification_settings": {
        "id",
        "user_id",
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
    },
    "email_notification_logs": {
        "id",
        "user_id",
        "notification_type",
        "dedupe_key",
        "subject",
        "recipient",
        "status",
        "error_message",
        "sent_at",
    },
    "audit_logs": {
        "id",
        "workspace_owner_id",
        "actor_user_id",
        "actor_username",
        "action",
        "entity_type",
        "entity_id",
        "summary",
        "created_at",
    },
    "in_app_notifications": {
        "id",
        "workspace_owner_id",
        "notification_type",
        "dedupe_key",
        "title",
        "body",
        "severity",
        "is_read",
        "read_at",
        "created_at",
    },
    "api_tokens": {
        "id",
        "workspace_owner_id",
        "created_by_user_id",
        "name",
        "token_prefix",
        "token_hash",
        "scopes_json",
        "expires_at",
        "last_used_at",
        "revoked_at",
        "created_at",
    },
    "ai_assistant_settings": {
        "id",
        "user_id",
        "enabled",
        "provider_name",
        "base_url",
        "model",
        "api_key_encrypted",
        "allow_member_access",
        "system_instructions",
        "updated_at",
    },
}


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "connected"}


def test_sqlite_pragmas_wal_and_foreign_keys(db_session: Session) -> None:
    journal_mode = db_session.execute(text("PRAGMA journal_mode;")).scalar()
    foreign_keys = db_session.execute(text("PRAGMA foreign_keys;")).scalar()
    assert str(journal_mode).lower() == "wal"
    assert foreign_keys == 1


def test_canonical_six_table_schema_and_idempotent_init(test_db_engine: Engine) -> None:
    # Calling init_db again must be completely idempotent.
    init_db(test_db_engine)

    inspector = inspect(test_db_engine)
    actual_tables = set(inspector.get_table_names())
    assert set(EXPECTED_TABLES.keys()).issubset(actual_tables)

    for table_name, expected_columns in EXPECTED_TABLES.items():
        actual_columns = {col["name"] for col in inspector.get_columns(table_name)}
        assert expected_columns == actual_columns, f"Column mismatch on {table_name}"


def test_database_constraints_reject_invalid_values(db_session: Session) -> None:
    user = User(
        username="constraint_user",
        email="constraint@example.com",
        password_hash=hash_password("StrongPass123!"),
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    # Invalid debt category
    db_session.add(
        DebtAccount(
            user_id=user.id,
            name="Bad Category",
            category="payday_loan",
            balance=Decimal("1000.00"),
            apr=Decimal("5.500"),
            min_payment=Decimal("50.00"),
            due_day=15,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Valid mortgage debt category and property asset subtype succeed
    mortgage = DebtAccount(
        user_id=user.id,
        name="Primary Home Mortgage",
        category="mortgage",
        balance=Decimal("320000.00"),
        apr=Decimal("6.125"),
        min_payment=Decimal("2100.00"),
        due_day=1,
    )
    home = AssetAccount(
        user_id=user.id,
        name="Primary Residence",
        account_type="property",
        subtype="primary_home",
        balance=Decimal("450000.00"),
    )
    db_session.add_all([mortgage, home])
    db_session.commit()

    # Invalid due_day (out of 1..31 range)
    for bad_due_day in (0, 32):
        db_session.add(
            DebtAccount(
                user_id=user.id,
                name="Bad Due Day",
                category="credit_card",
                balance=Decimal("500.00"),
                apr=Decimal("19.990"),
                min_payment=Decimal("25.00"),
                due_day=bad_due_day,
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

    # Invalid asset subtype
    db_session.add(
        AssetAccount(
            user_id=user.id,
            name="Bad Subtype",
            account_type="investment",
            subtype="crypto_wallet",
            balance=Decimal("100.00"),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Valid parent records for child constraint checks
    debt = DebtAccount(
        user_id=user.id,
        name="Chase Card",
        category="credit_card",
        balance=Decimal("1200.00"),
        apr=Decimal("22.490"),
        min_payment=Decimal("35.00"),
        due_day=15,
        credit_limit=Decimal("5000.00"),
    )
    asset = AssetAccount(
        user_id=user.id,
        name="Main Checking",
        account_type="checking",
        balance=Decimal("3200.50"),
    )
    db_session.add_all([debt, asset])
    db_session.commit()

    # Non-positive debt payment must fail
    db_session.add(
        DebtPayment(
            debt_account_id=debt.id,
            user_id=user.id,
            amount=Decimal("0.00"),
            payment_date=date(2026, 11, 1),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Invalid debt entry_type must fail
    db_session.add(
        DebtPayment(
            debt_account_id=debt.id,
            user_id=user.id,
            entry_type="mystery_charge",
            amount=Decimal("25.00"),
            payment_date=date(2026, 11, 1),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Breakdown columns on non-payment entry_type must fail
    db_session.add(
        DebtPayment(
            debt_account_id=debt.id,
            user_id=user.id,
            entry_type="interest_charge",
            amount=Decimal("25.00"),
            principal_amount=Decimal("0.00"),
            interest_amount=Decimal("25.00"),
            payment_date=date(2026, 11, 1),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Valid negative adjustment succeeds, while zero adjustment fails
    db_session.add(
        DebtPayment(
            debt_account_id=debt.id,
            user_id=user.id,
            entry_type="adjustment",
            amount=Decimal("-15.00"),
            payment_date=date(2026, 11, 2),
        )
    )
    db_session.commit()

    db_session.add(
        DebtPayment(
            debt_account_id=debt.id,
            user_id=user.id,
            entry_type="adjustment",
            amount=Decimal("0.00"),
            payment_date=date(2026, 11, 2),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Invalid cashflow frequency must fail
    db_session.add(
        ScheduledCashflow(
            user_id=user.id,
            asset_account_id=asset.id,
            title="Bad Freq",
            flow_type="debit",
            amount=Decimal("50.00"),
            frequency="daily",
            next_date=date(2026, 12, 1),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Invalid ledger flow_type must fail
    db_session.add(
        CashflowLedger(
            user_id=user.id,
            asset_account_id=asset.id,
            title="Bad Flow",
            flow_type="refund",
            amount=Decimal("50.00"),
            posted_date=date(2026, 11, 15),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Valid transfer flow_type succeeds
    db_session.add(
        CashflowLedger(
            user_id=user.id,
            asset_account_id=asset.id,
            linked_debt_id=debt.id,
            title="Card Transfer",
            flow_type="transfer",
            amount=Decimal("50.00"),
            posted_date=date(2026, 11, 15),
        )
    )
    db_session.commit()


def test_idempotent_sqlite_migration_upgrades_legacy_database(tmp_path: Path) -> None:
    """Verify init_db() cleanly migrates a pre-enhancement SQLite database without data loss."""
    legacy_db_file = tmp_path / "legacy_finance.db"
    legacy_engine = create_db_engine(str(legacy_db_file))
    try:
        # Build exact pre-PR schema with old CHECK constraints and without new transfer columns.
        with legacy_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        username VARCHAR(100) NOT NULL UNIQUE,
                        email VARCHAR(255) NOT NULL UNIQUE,
                        password_hash VARCHAR(255) NOT NULL,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_accounts (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        category VARCHAR(32) NOT NULL,
                        balance NUMERIC(12, 2) NOT NULL,
                        apr NUMERIC(6, 3) NOT NULL,
                        min_payment NUMERIC(12, 2) NOT NULL,
                        due_day INTEGER NOT NULL,
                        credit_limit NUMERIC(12, 2),
                        is_active BOOLEAN NOT NULL,
                        updated_at DATETIME NOT NULL,
                        CONSTRAINT ck_debt_accounts_category CHECK (
                            category IN ('credit_card', 'personal_loan', 'auto_loan', 'student_loan', 'line_of_credit')
                        )
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_payments (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        debt_account_id INTEGER NOT NULL REFERENCES debt_accounts(id) ON DELETE CASCADE,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        amount NUMERIC(12, 2) NOT NULL,
                        payment_date DATE NOT NULL,
                        note TEXT,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE asset_accounts (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        account_type VARCHAR(32) NOT NULL,
                        subtype VARCHAR(32),
                        balance NUMERIC(12, 2) NOT NULL,
                        updated_at DATETIME NOT NULL,
                        CONSTRAINT ck_asset_accounts_account_type CHECK (
                            account_type IN ('checking', 'savings', 'investment')
                        ),
                        CONSTRAINT ck_asset_accounts_subtype CHECK (
                            subtype IS NULL OR subtype IN ('401k', 'ira', 'roth_ira', 'brokerage')
                        )
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE scheduled_cashflows (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        asset_account_id INTEGER NOT NULL REFERENCES asset_accounts(id) ON DELETE CASCADE,
                        linked_debt_id INTEGER REFERENCES debt_accounts(id) ON DELETE SET NULL,
                        title VARCHAR(150) NOT NULL,
                        flow_type VARCHAR(16) NOT NULL,
                        amount NUMERIC(12, 2) NOT NULL,
                        frequency VARCHAR(32) NOT NULL,
                        next_date DATE NOT NULL,
                        end_date DATE,
                        is_active BOOLEAN NOT NULL,
                        CONSTRAINT ck_scheduled_cashflows_flow_type CHECK (flow_type IN ('deposit', 'debit'))
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE cashflow_ledger (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        asset_account_id INTEGER NOT NULL REFERENCES asset_accounts(id) ON DELETE CASCADE,
                        scheduled_id INTEGER REFERENCES scheduled_cashflows(id) ON DELETE SET NULL,
                        title VARCHAR(150) NOT NULL,
                        flow_type VARCHAR(16) NOT NULL,
                        amount NUMERIC(12, 2) NOT NULL,
                        posted_date DATE NOT NULL,
                        CONSTRAINT ck_cashflow_ledger_flow_type CHECK (flow_type IN ('deposit', 'debit'))
                    )
                    """
                )
            )

            # Seed pre-existing records in every legacy table
            conn.execute(
                text(
                    "INSERT INTO users (id, username, email, password_hash, created_at) "
                    "VALUES (1, 'legacy_u', 'legacy@example.com', 'hash', '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_accounts (id, user_id, name, category, balance, apr, min_payment, due_day, credit_limit, is_active, updated_at) "
                    "VALUES (10, 1, 'Legacy Card', 'credit_card', 1500.00, 19.990, 50.00, 15, 5000.00, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_payments (id, debt_account_id, user_id, amount, payment_date, note, created_at) "
                    "VALUES (20, 10, 1, 100.00, '2026-01-10', 'Legacy pmt', '2026-01-10 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO asset_accounts (id, user_id, name, account_type, subtype, balance, updated_at) "
                    "VALUES (30, 1, 'Legacy Checking', 'checking', NULL, 2500.00, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO scheduled_cashflows (id, user_id, asset_account_id, linked_debt_id, title, flow_type, amount, frequency, next_date, end_date, is_active) "
                    "VALUES (40, 1, 30, 10, 'Legacy Autopay', 'debit', 100.00, 'monthly', '2026-02-15', NULL, 1)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO cashflow_ledger (id, user_id, asset_account_id, scheduled_id, title, flow_type, amount, posted_date) "
                    "VALUES (50, 1, 30, 40, 'Legacy Paycheck', 'deposit', 3000.00, '2026-01-15')"
                )
            )

        # Run init_db twice to verify idempotency
        init_db(legacy_engine)
        init_db(legacy_engine)

        inspector = inspect(legacy_engine)
        for table_name, expected_columns in EXPECTED_TABLES.items():
            actual_columns = {col["name"] for col in inspector.get_columns(table_name)}
            assert expected_columns == actual_columns, f"Migrated column mismatch on {table_name}"

        with legacy_engine.begin() as conn:
            assert str(conn.execute(text("PRAGMA journal_mode;")).scalar()).lower() == "wal"
            assert conn.execute(text("PRAGMA foreign_keys;")).scalar() == 1
            assert conn.execute(text("PRAGMA foreign_key_check;")).fetchall() == []

            # Existing rows preserved verbatim with NULL defaults for new optional columns
            assert conn.execute(text("SELECT name FROM debt_accounts WHERE id = 10")).scalar() == "Legacy Card"
            assert conn.execute(text("SELECT account_last4 FROM debt_accounts WHERE id = 10")).scalar() is None
            assert conn.execute(text("SELECT notes FROM debt_accounts WHERE id = 10")).scalar() is None
            assert conn.execute(text("SELECT name FROM asset_accounts WHERE id = 30")).scalar() == "Legacy Checking"
            assert conn.execute(text("SELECT account_last4 FROM asset_accounts WHERE id = 30")).scalar() is None
            assert conn.execute(text("SELECT notes FROM asset_accounts WHERE id = 30")).scalar() is None
            assert conn.execute(text("SELECT title FROM scheduled_cashflows WHERE id = 40")).scalar() == "Legacy Autopay"
            assert conn.execute(text("SELECT title FROM cashflow_ledger WHERE id = 50")).scalar() == "Legacy Paycheck"
            assert conn.execute(text("SELECT is_recurring FROM cashflow_ledger WHERE id = 50")).scalar() == 1
            assert conn.execute(text("SELECT is_reversed FROM cashflow_ledger WHERE id = 50")).scalar() == 0
            assert conn.execute(text("SELECT linked_payment_id FROM cashflow_ledger WHERE id = 50")).scalar() is None
            assert conn.execute(text("SELECT reversed_entry_id FROM cashflow_ledger WHERE id = 50")).scalar() is None

            # New enum values and columns now work on the migrated DB
            conn.execute(
                text(
                    "INSERT INTO debt_accounts (user_id, name, category, account_last4, notes, balance, apr, min_payment, due_day, credit_limit, is_active, updated_at) "
                    "VALUES (1, 'Home Mortgage', 'mortgage', '0429', 'Fixed 30yr loan', 300000.00, 6.250, 1950.00, 1, NULL, 1, '2026-02-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO asset_accounts (user_id, name, account_type, subtype, account_last4, notes, balance, updated_at) "
                    "VALUES (1, 'Primary Home', 'property', 'primary_home', '8812', 'County parcel ref', 425000.00, '2026-02-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO asset_accounts (id, user_id, name, account_type, subtype, balance, updated_at) "
                    "VALUES (32, 1, 'Savings', 'savings', NULL, 5000.00, '2026-02-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO scheduled_cashflows (user_id, asset_account_id, to_asset_account_id, linked_debt_id, title, flow_type, amount, frequency, next_date, end_date, is_active) "
                    "VALUES (1, 30, 32, NULL, 'Savings Transfer', 'transfer', 250.00, 'monthly', '2026-03-01', NULL, 1)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO cashflow_ledger (user_id, asset_account_id, to_asset_account_id, linked_debt_id, scheduled_id, title, flow_type, amount, posted_date) "
                    "VALUES (1, 30, 32, NULL, NULL, 'Savings Transfer', 'transfer', 250.00, '2026-02-01')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO email_notification_settings (user_id, enabled, smtp_host, smtp_port, smtp_security, smtp_username, from_email, from_name, to_email, upcoming_enabled, upcoming_days, low_balance_enabled, low_balance_days, low_balance_threshold, missed_items_enabled, digest_hour_utc, created_at, updated_at) "
                    "VALUES (1, 1, 'smtp.example.com', 587, 'starttls', 'u', 'alerts@example.com', 'Tracker', '', 1, '[1, 3, 7]', 1, '[7, 14, 21, 30]', 100.00, 1, 13, '2026-02-01 00:00:00', '2026-02-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO email_notification_logs (user_id, notification_type, dedupe_key, subject, recipient, status, error_message, sent_at) "
                    "VALUES (1, 'test', NULL, 'Test', 'legacy@example.com', 'sent', NULL, '2026-02-01 00:00:00')"
                )
            )

            # Verify foreign key cascade still works after table rebuilds
            conn.execute(text("DELETE FROM users WHERE id = 1"))
            assert conn.execute(text("SELECT COUNT(*) FROM debt_accounts")).scalar() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM debt_payments")).scalar() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM asset_accounts")).scalar() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM scheduled_cashflows")).scalar() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM cashflow_ledger")).scalar() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM email_notification_settings")).scalar() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM email_notification_logs")).scalar() == 0
    finally:
        legacy_engine.dispose()


def test_idempotent_migration_adds_account_last4_and_notes_to_pre_gre23_db(
    tmp_path: Path,
) -> None:
    """Pre-GRE-23 DBs (already having mortgage/property) must gain account_last4 & notes losslessly."""
    db_path = tmp_path / "pre_gre23.db"
    pre_engine = create_db_engine(str(db_path))
    try:
        with pre_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username VARCHAR(100) NOT NULL UNIQUE,
                        email VARCHAR(255) NOT NULL UNIQUE,
                        password_hash VARCHAR(255) NOT NULL,
                        created_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        category VARCHAR(32) NOT NULL CHECK (category IN ('credit_card', 'personal_loan', 'auto_loan', 'student_loan', 'line_of_credit', 'mortgage')),
                        balance NUMERIC(12, 2) NOT NULL CHECK (balance >= 0),
                        apr NUMERIC(6, 3) NOT NULL CHECK (apr >= 0),
                        min_payment NUMERIC(12, 2) NOT NULL CHECK (min_payment >= 0),
                        due_day INTEGER NOT NULL CHECK (due_day >= 1 AND due_day <= 31),
                        credit_limit NUMERIC(12, 2) CHECK (credit_limit IS NULL OR credit_limit >= 0),
                        is_active BOOLEAN NOT NULL,
                        updated_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE asset_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        account_type VARCHAR(32) NOT NULL CHECK (account_type IN ('checking', 'savings', 'investment', 'property')),
                        subtype VARCHAR(32) CHECK (subtype IS NULL OR subtype IN ('401k', 'ira', 'roth_ira', 'brokerage', 'primary_home', 'rental_property', 'real_estate')),
                        balance NUMERIC(12, 2) NOT NULL,
                        updated_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    "INSERT INTO users (id, username, email, password_hash, created_at) "
                    "VALUES (1, 'pre23', 'pre23@example.com', 'hash', '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_accounts (id, user_id, name, category, balance, apr, min_payment, due_day, credit_limit, is_active, updated_at) "
                    "VALUES (100, 1, 'Chase Sapphire', 'credit_card', 2400.00, 21.990, 75.00, 15, 10000.00, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO asset_accounts (id, user_id, name, account_type, subtype, balance, updated_at) "
                    "VALUES (200, 1, 'Main Checking', 'checking', NULL, 4200.00, '2026-01-01 00:00:00')"
                )
            )

        init_db(pre_engine)
        init_db(pre_engine)

        inspector = inspect(pre_engine)
        debt_cols = {col["name"] for col in inspector.get_columns("debt_accounts")}
        asset_cols = {col["name"] for col in inspector.get_columns("asset_accounts")}
        assert {"account_last4", "notes"}.issubset(debt_cols)
        assert {"account_last4", "notes"}.issubset(asset_cols)

        with pre_engine.begin() as conn:
            debt_row = conn.execute(
                text("SELECT name, balance, account_last4, notes FROM debt_accounts WHERE id = 100")
            ).one()
            assert debt_row[0] == "Chase Sapphire"
            assert Decimal(str(debt_row[1])) == Decimal("2400.00")
            assert debt_row[2] is None
            assert debt_row[3] is None

            asset_row = conn.execute(
                text("SELECT name, balance, account_last4, notes FROM asset_accounts WHERE id = 200")
            ).one()
            assert asset_row[0] == "Main Checking"
            assert Decimal(str(asset_row[1])) == Decimal("4200.00")
            assert asset_row[2] is None
            assert asset_row[3] is None

            # Update migrated rows with last4 & notes and verify DB CHECK constraint rejects bad last4
            conn.execute(
                text(
                    "UPDATE debt_accounts SET account_last4 = '0429', notes = 'Primary travel card' WHERE id = 100"
                )
            )
            conn.execute(
                text(
                    "UPDATE asset_accounts SET account_last4 = '9012', notes = 'Joint household checking' WHERE id = 200"
                )
            )

        with pytest.raises(IntegrityError):
            with pre_engine.begin() as conn:
                conn.execute(
                    text("UPDATE debt_accounts SET account_last4 = '12ab' WHERE id = 100")
                )
    finally:
        pre_engine.dispose()


def test_pre_gre24_sqlite_migration_adds_mortgage_original_balance_and_payment_breakdown(
    tmp_path: Path,
) -> None:
    """Verify legacy DBs missing original_balance and P/I/E payment columns migrate losslessly."""
    legacy_db = tmp_path / "pre_gre24_finance.db"
    pre_engine = create_db_engine(str(legacy_db))
    try:
        with pre_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username VARCHAR(100) NOT NULL UNIQUE,
                        email VARCHAR(255) NOT NULL UNIQUE,
                        password_hash VARCHAR(255) NOT NULL,
                        created_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        category VARCHAR(32) NOT NULL CHECK (category IN ('credit_card', 'personal_loan', 'auto_loan', 'student_loan', 'line_of_credit', 'mortgage')),
                        account_last4 VARCHAR(4),
                        notes TEXT,
                        balance NUMERIC(12, 2) NOT NULL CHECK (balance >= 0),
                        apr NUMERIC(6, 3) NOT NULL CHECK (apr >= 0),
                        min_payment NUMERIC(12, 2) NOT NULL CHECK (min_payment >= 0),
                        due_day INTEGER NOT NULL CHECK (due_day >= 1 AND due_day <= 31),
                        credit_limit NUMERIC(12, 2) CHECK (credit_limit IS NULL OR credit_limit >= 0),
                        is_active BOOLEAN NOT NULL,
                        updated_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_payments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        debt_account_id INTEGER NOT NULL REFERENCES debt_accounts(id) ON DELETE CASCADE,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        amount NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
                        payment_date DATE NOT NULL,
                        note TEXT,
                        created_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    "INSERT INTO users (id, username, email, password_hash, created_at) "
                    "VALUES (1, 'pre24', 'pre24@example.com', 'hash', '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_accounts (id, user_id, name, category, account_last4, notes, balance, apr, min_payment, due_day, credit_limit, is_active, updated_at) "
                    "VALUES (10, 1, 'Home Mortgage', 'mortgage', '4321', '30yr fixed', 310000.00, 6.250, 2150.00, 1, NULL, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_payments (id, debt_account_id, user_id, amount, payment_date, note, created_at) "
                    "VALUES (20, 10, 1, 2150.00, '2026-02-01', 'Legacy mortgage payment', '2026-02-01 12:00:00')"
                )
            )

        # Idempotent migration runs cleanly twice
        init_db(pre_engine)
        init_db(pre_engine)

        inspector = inspect(pre_engine)
        debt_cols = {col["name"] for col in inspector.get_columns("debt_accounts")}
        payment_cols = {col["name"] for col in inspector.get_columns("debt_payments")}
        assert "original_balance" in debt_cols
        assert {"principal_amount", "interest_amount", "escrow_amount"}.issubset(payment_cols)

        with pre_engine.begin() as conn:
            debt_row = conn.execute(
                text("SELECT name, balance, original_balance FROM debt_accounts WHERE id = 10")
            ).one()
            assert debt_row[0] == "Home Mortgage"
            assert Decimal(str(debt_row[1])) == Decimal("310000.00")
            assert debt_row[2] is None

            pmt_row = conn.execute(
                text(
                    "SELECT amount, principal_amount, interest_amount, escrow_amount, note "
                    "FROM debt_payments WHERE id = 20"
                )
            ).one()
            assert Decimal(str(pmt_row[0])) == Decimal("2150.00")
            assert pmt_row[1] is None
            assert pmt_row[2] is None
            assert pmt_row[3] is None
            assert pmt_row[4] == "Legacy mortgage payment"

            conn.execute(
                text("UPDATE debt_accounts SET original_balance = 350000.00 WHERE id = 10")
            )
            conn.execute(
                text(
                    "UPDATE debt_payments SET principal_amount = 550.00, interest_amount = 1200.00, escrow_amount = 400.00 "
                    "WHERE id = 20"
                )
            )

        # CHECK constraints reject negative original_balance and negative P/I/E components
        with pytest.raises(IntegrityError):
            with pre_engine.begin() as conn:
                conn.execute(
                    text("UPDATE debt_accounts SET original_balance = -1.00 WHERE id = 10")
                )
        for col_name in ("principal_amount", "interest_amount", "escrow_amount"):
            with pytest.raises(IntegrityError):
                with pre_engine.begin() as conn:
                    conn.execute(
                        text(f"UPDATE debt_payments SET {col_name} = -0.01 WHERE id = 20")
                    )
    finally:
        pre_engine.dispose()


def test_pre_gre28_sqlite_migration_adds_entry_type_defaulting_to_payment(
    tmp_path: Path,
) -> None:
    """Verify pre-GRE-28 DBs (with GRE-24 P/I/E columns but no entry_type) migrate losslessly."""
    legacy_db = tmp_path / "pre_gre28_finance.db"
    pre_engine = create_db_engine(str(legacy_db))
    try:
        with pre_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username VARCHAR(100) NOT NULL UNIQUE,
                        email VARCHAR(255) NOT NULL UNIQUE,
                        password_hash VARCHAR(255) NOT NULL,
                        created_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        category VARCHAR(32) NOT NULL CHECK (category IN ('credit_card', 'personal_loan', 'auto_loan', 'student_loan', 'line_of_credit', 'mortgage')),
                        account_last4 VARCHAR(4),
                        notes TEXT,
                        balance NUMERIC(12, 2) NOT NULL CHECK (balance >= 0),
                        original_balance NUMERIC(12, 2) CHECK (original_balance IS NULL OR original_balance >= 0),
                        apr NUMERIC(6, 3) NOT NULL CHECK (apr >= 0),
                        min_payment NUMERIC(12, 2) NOT NULL CHECK (min_payment >= 0),
                        due_day INTEGER NOT NULL CHECK (due_day >= 1 AND due_day <= 31),
                        credit_limit NUMERIC(12, 2) CHECK (credit_limit IS NULL OR credit_limit >= 0),
                        is_active BOOLEAN NOT NULL,
                        updated_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_payments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        debt_account_id INTEGER NOT NULL REFERENCES debt_accounts(id) ON DELETE CASCADE,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        amount NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
                        principal_amount NUMERIC(12, 2) CHECK (principal_amount IS NULL OR principal_amount >= 0),
                        interest_amount NUMERIC(12, 2) CHECK (interest_amount IS NULL OR interest_amount >= 0),
                        escrow_amount NUMERIC(12, 2) CHECK (escrow_amount IS NULL OR escrow_amount >= 0),
                        payment_date DATE NOT NULL,
                        note TEXT,
                        created_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    "INSERT INTO users (id, username, email, password_hash, created_at) "
                    "VALUES (1, 'pre28', 'pre28@example.com', 'hash', '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_accounts (id, user_id, name, category, balance, apr, min_payment, due_day, credit_limit, is_active, updated_at) "
                    "VALUES (10, 1, 'Sapphire Card', 'credit_card', 2500.00, 21.990, 75.00, 15, 10000.00, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_payments (id, debt_account_id, user_id, amount, principal_amount, interest_amount, escrow_amount, payment_date, note, created_at) "
                    "VALUES (20, 10, 1, 200.00, 160.00, 40.00, 0.00, '2026-02-01', 'Pre-GRE-28 payment', '2026-02-01 12:00:00')"
                )
            )

        # Idempotent migration runs cleanly twice
        init_db(pre_engine)
        init_db(pre_engine)

        inspector = inspect(pre_engine)
        payment_cols = {col["name"] for col in inspector.get_columns("debt_payments")}
        assert "entry_type" in payment_cols

        with pre_engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT entry_type, amount, principal_amount, interest_amount, note "
                    "FROM debt_payments WHERE id = 20"
                )
            ).one()
            assert row[0] == "payment"
            assert Decimal(str(row[1])) == Decimal("200.00")
            assert Decimal(str(row[2])) == Decimal("160.00")
            assert Decimal(str(row[3])) == Decimal("40.00")
            assert row[4] == "Pre-GRE-28 payment"

            # New entry types now work on the migrated table
            conn.execute(
                text(
                    "INSERT INTO debt_payments (debt_account_id, user_id, entry_type, amount, payment_date, note, created_at) "
                    "VALUES (10, 1, 'interest_charge', 45.81, '2026-03-01', 'Statement interest', '2026-03-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_payments (debt_account_id, user_id, entry_type, amount, payment_date, note, created_at) "
                    "VALUES (10, 1, 'adjustment', -12.50, '2026-03-02', 'Statement credit', '2026-03-02 00:00:00')"
                )
            )

        # Invalid entry_type rejected by migrated CHECK constraint
        with pytest.raises(IntegrityError):
            with pre_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO debt_payments (debt_account_id, user_id, entry_type, amount, payment_date, created_at) "
                        "VALUES (10, 1, 'bogus', 10.00, '2026-03-03', '2026-03-03 00:00:00')"
                    )
                )
    finally:
        pre_engine.dispose()


def test_openapi_file_matches_live_schema(client: TestClient) -> None:
    live_response = client.get("/openapi.json")
    assert live_response.status_code == 200
    live_schema = live_response.json()

    openapi_file = Path(__file__).resolve().parent.parent / "openapi.json"
    assert openapi_file.exists(), "backend/openapi.json must be exported and committed"
    committed_schema = json.loads(openapi_file.read_text(encoding="utf-8"))

    assert live_schema == committed_schema

    component_schemas = live_schema["components"]["schemas"]
    required_contract_schemas = {
        "HealthResponse",
        "AuthConfigResponse",
        "UserRegisterRequest",
        "UserLoginRequest",
        "UserResponse",
        "PasswordChangeRequest",
        "UserDataExport",
        "DebtAccountCreate",
        "DebtAccountUpdate",
        "DebtAccountResponse",
        "DebtPaymentCreate",
        "DebtPaymentResponse",
        "AssetAccountCreate",
        "AssetAccountUpdate",
        "AssetAccountResponse",
        "BankAccountTransactionCreate",
        "BankAccountTransactionResponse",
        "BankAccountTransactionListResponse",
        "BankAccountTransactionCreateResponse",
        "ScheduledCashflowCreate",
        "ScheduledCashflowUpdate",
        "ScheduledCashflowResponse",
        "CashflowLedgerCreate",
        "CashflowLedgerUpdate",
        "CashflowLedgerResponse",
        "CashflowLedgerReverseRequest",
        "CashflowLedgerReverseResponse",
        "PayoffSimulationRequest",
        "PayoffSimulationResponse",
        "PayoffComparisonResponse",
        "PayoffOrderStep",
        "GoalDateSolution",
        "PayoffPlanUpsertRequest",
        "PayoffPlanResponse",
        "PayoffPlanComparisonResponse",
        "CashflowForecastResponse",
        "DashboardSummaryResponse",
        "EmailNotificationLogResponse",
        "EmailNotificationSettingsSummary",
        "EmailNotificationSettingsResponse",
        "EmailNotificationSettingsUpdate",
        "EmailNotificationTestRequest",
        "EmailNotificationTestResponse",
        "UpcomingAlertItem",
        "LowBalanceAlertItem",
        "MissedAlertItem",
        "EmailNotificationRunRequest",
        "EmailNotificationRunResponse",
        "BackupPayload",
        "BackupRestoreCounts",
        "BackupRestoreRequest",
        "BackupRestoreResponse",
    }
    assert required_contract_schemas.issubset(set(component_schemas.keys()))
