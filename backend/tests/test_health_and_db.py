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
from app.database import init_db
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
        "balance",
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
        "amount",
        "payment_date",
        "note",
        "created_at",
    },
    "asset_accounts": {
        "id",
        "user_id",
        "name",
        "account_type",
        "subtype",
        "balance",
        "updated_at",
    },
    "scheduled_cashflows": {
        "id",
        "user_id",
        "asset_account_id",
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
        "scheduled_id",
        "title",
        "flow_type",
        "amount",
        "posted_date",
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
            category="mortgage",
            balance=Decimal("1000.00"),
            apr=Decimal("5.500"),
            min_payment=Decimal("50.00"),
            due_day=15,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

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
            flow_type="transfer",
            amount=Decimal("50.00"),
            posted_date=date(2026, 11, 15),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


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
        "ScheduledCashflowCreate",
        "ScheduledCashflowUpdate",
        "ScheduledCashflowResponse",
        "CashflowLedgerCreate",
        "CashflowLedgerResponse",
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
    }
    assert required_contract_schemas.issubset(set(component_schemas.keys()))
