from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import lock_for_update, should_serialize_sqlite_writes
from app.models import AssetAccount, CashflowLedger, DebtAccount, DebtPayment, User
from app.services.debt_service import apply_debt_payment, delete_debt_payment, update_debt_payment


def _seed_user_and_debt(db: Session, balance: str = "100.00") -> tuple[User, DebtAccount]:
    user = User(
        username="clamp_tester",
        email="clamp@example.com",
        password_hash="hashed-not-used",
    )
    db.add(user)
    db.flush()
    debt = DebtAccount(
        user_id=user.id,
        name="Test Card",
        category="credit_card",
        balance=Decimal(balance),
        apr=Decimal("18.990"),
        min_payment=Decimal("25.00"),
        due_day=15,
    )
    db.add(debt)
    db.commit()
    return user, debt


def test_overpayment_clamping_delete_restores_exact_balance(db_session: Session) -> None:
    user, debt = _seed_user_and_debt(db_session, "100.00")

    payment = apply_debt_payment(
        db_session,
        debt,
        user_id=user.id,
        amount=Decimal("150.00"),
        payment_date=date(2026, 12, 1),
    )
    db_session.commit()

    assert debt.balance == Decimal("0.00")
    assert payment.applied_balance_delta == Decimal("-100.00")

    delete_debt_payment(db_session, debt, payment)
    db_session.commit()

    assert debt.balance == Decimal("100.00")


def test_overpayment_clamping_update_down_and_delete(db_session: Session) -> None:
    user, debt = _seed_user_and_debt(db_session, "100.00")

    payment = apply_debt_payment(
        db_session,
        debt,
        user_id=user.id,
        amount=Decimal("150.00"),
        payment_date=date(2026, 12, 1),
    )
    db_session.commit()

    update_debt_payment(db_session, debt, payment, new_amount=Decimal("60.00"))
    db_session.commit()

    assert debt.balance == Decimal("40.00")
    assert payment.applied_balance_delta == Decimal("-60.00")

    delete_debt_payment(db_session, debt, payment)
    db_session.commit()
    assert debt.balance == Decimal("100.00")


def test_overpayment_clamping_update_up_stays_exact(db_session: Session) -> None:
    user, debt = _seed_user_and_debt(db_session, "100.00")

    payment = apply_debt_payment(
        db_session,
        debt,
        user_id=user.id,
        amount=Decimal("150.00"),
        payment_date=date(2026, 12, 1),
    )
    db_session.commit()

    update_debt_payment(db_session, debt, payment, new_amount=Decimal("200.00"))
    db_session.commit()

    assert debt.balance == Decimal("0.00")
    assert payment.applied_balance_delta == Decimal("-100.00")

    delete_debt_payment(db_session, debt, payment)
    db_session.commit()
    assert debt.balance == Decimal("100.00")


def test_negative_adjustment_clamping_restores_exact_balance(db_session: Session) -> None:
    user, debt = _seed_user_and_debt(db_session, "75.00")

    adj = apply_debt_payment(
        db_session,
        debt,
        user_id=user.id,
        entry_type="adjustment",
        amount=Decimal("-120.00"),
        payment_date=date(2026, 12, 1),
    )
    db_session.commit()

    assert debt.balance == Decimal("0.00")
    assert adj.applied_balance_delta == Decimal("-75.00")

    delete_debt_payment(db_session, debt, adj)
    db_session.commit()
    assert debt.balance == Decimal("75.00")


def test_reversed_entry_id_unique_constraint(db_session: Session) -> None:
    user, _ = _seed_user_and_debt(db_session, "50.00")
    asset = AssetAccount(
        user_id=user.id,
        name="Checking",
        account_type="checking",
        balance=Decimal("500.00"),
    )
    db_session.add(asset)
    db_session.flush()

    original = CashflowLedger(
        user_id=user.id,
        asset_account_id=asset.id,
        title="Original debit",
        flow_type="debit",
        amount=Decimal("25.00"),
        posted_date=date(2026, 12, 1),
        is_reversed=True,
    )
    db_session.add(original)
    db_session.flush()

    rev1 = CashflowLedger(
        user_id=user.id,
        asset_account_id=asset.id,
        title="Reversal 1",
        flow_type="deposit",
        amount=Decimal("25.00"),
        posted_date=date(2026, 12, 2),
        reversed_entry_id=original.id,
    )
    db_session.add(rev1)
    db_session.commit()

    rev2 = CashflowLedger(
        user_id=user.id,
        asset_account_id=asset.id,
        title="Reversal 2",
        flow_type="deposit",
        amount=Decimal("25.00"),
        posted_date=date(2026, 12, 2),
        reversed_entry_id=original.id,
    )
    db_session.add(rev2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_sqlite_write_serialization_enabled_and_lock_for_update(test_db_engine: Engine, db_session: Session) -> None:
    assert should_serialize_sqlite_writes(test_db_engine) is True

    stmt = select(DebtAccount)
    sqlite_stmt = lock_for_update(stmt, db_session)
    assert sqlite_stmt._for_update_arg is None

    fake_pg_db = MagicMock()
    fake_pg_db.get_bind.return_value.dialect.name = "postgresql"
    pg_stmt = lock_for_update(stmt, fake_pg_db)
    assert pg_stmt._for_update_arg is not None
