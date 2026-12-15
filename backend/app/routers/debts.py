from collections.abc import Sequence
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import AssetAccount, DebtAccount, DebtPayment, ScheduledCashflow, User, utcnow
from app.schemas.common import CashflowType, DebtCategory, DebtEntryType, MessageResponse
from app.schemas.debt import (
    DebtAccountCreate,
    DebtAccountResponse,
    DebtAccountUpdate,
    DebtPaymentCreate,
    DebtPaymentResponse,
    DebtPaymentUpdate,
)
from app.services.debt_service import (
    apply_debt_payment,
    delete_debt_payment,
    get_last_transaction_dates_by_debt,
    to_money,
    update_debt_payment,
)
from app.services.ledger_service import (
    create_ledger_entry_for_manual_debt_payment,
    rollback_and_delete_linked_ledger_entries_for_payment,
    sync_linked_ledger_entries_on_payment_update,
)

router = APIRouter(tags=["debts"])

_NON_NULLABLE_DEBT_FIELDS = {
    "name",
    "category",
    "balance",
    "apr",
    "min_payment",
    "due_day",
    "is_active",
}


def _get_owned_debt_or_404(db: Session, debt_id: int, user_id: int) -> DebtAccount:
    debt = db.scalar(
        select(DebtAccount).where(
            DebtAccount.id == debt_id,
            DebtAccount.user_id == user_id,
        )
    )
    if debt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Debt account not found",
        )
    return debt


def _get_owned_asset_or_404(db: Session, asset_id: int, user_id: int) -> AssetAccount:
    asset = db.scalar(
        select(AssetAccount).where(
            AssetAccount.id == asset_id,
            AssetAccount.user_id == user_id,
        )
    )
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source bank account not found",
        )
    return asset


def _get_owned_payment_or_404(db: Session, payment_id: int, user_id: int) -> DebtPayment:
    payment = db.scalar(
        select(DebtPayment).where(
            DebtPayment.id == payment_id,
            DebtPayment.user_id == user_id,
        )
    )
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Debt payment not found",
        )
    return payment


def _get_debt_ids_with_active_scheduled_payments(
    db: Session,
    user_id: int,
    debt_ids: Sequence[int],
) -> set[int]:
    """Return the subset of `debt_ids` that have at least one active scheduled payment."""
    if not debt_ids:
        return set()
    rows = db.scalars(
        select(ScheduledCashflow.linked_debt_id)
        .where(
            ScheduledCashflow.user_id == user_id,
            ScheduledCashflow.is_active.is_(True),
            ScheduledCashflow.linked_debt_id.in_(debt_ids),
            ScheduledCashflow.flow_type.in_(
                (CashflowType.debit.value, CashflowType.transfer.value)
            ),
        )
        .distinct()
    )
    return {debt_id for debt_id in rows if debt_id is not None}


def _debt_to_response(
    debt: DebtAccount,
    *,
    has_scheduled_payment: bool = False,
    last_transaction_date: date | None = None,
) -> DebtAccountResponse:
    return DebtAccountResponse.model_validate(debt).model_copy(
        update={
            "has_scheduled_payment": has_scheduled_payment,
            "last_transaction_date": last_transaction_date,
        }
    )


# ---------------------------------------------------------------------------
# Debt Account CRUD
# ---------------------------------------------------------------------------


@router.get("/api/debts", response_model=list[DebtAccountResponse])
def list_debts(
    include_inactive: bool = Query(default=True),
    is_active: bool | None = Query(default=None),
    category: DebtCategory | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DebtAccountResponse]:
    """List all debt accounts owned by the authenticated user."""
    stmt = select(DebtAccount).where(DebtAccount.user_id == current_user.id)
    if is_active is not None:
        stmt = stmt.where(DebtAccount.is_active == is_active)
    elif not include_inactive:
        stmt = stmt.where(DebtAccount.is_active.is_(True))
    if category is not None:
        stmt = stmt.where(DebtAccount.category == category.value)
    stmt = stmt.order_by(DebtAccount.id.asc())

    debts = list(db.scalars(stmt))
    debt_ids = [d.id for d in debts]
    scheduled_debt_ids = _get_debt_ids_with_active_scheduled_payments(
        db, current_user.id, debt_ids
    )
    last_transaction_dates = get_last_transaction_dates_by_debt(
        db, current_user.id, debt_ids
    )
    return [
        _debt_to_response(
            d,
            has_scheduled_payment=d.id in scheduled_debt_ids,
            last_transaction_date=last_transaction_dates.get(d.id),
        )
        for d in debts
    ]


@router.post(
    "/api/debts",
    response_model=DebtAccountResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_debt(
    payload: DebtAccountCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DebtAccountResponse:
    """Create a new manual-entry debt account."""
    debt = DebtAccount(
        user_id=current_user.id,
        name=payload.name,
        category=payload.category.value,
        account_last4=payload.account_last4,
        notes=payload.notes,
        balance=payload.balance,
        original_balance=payload.original_balance,
        apr=payload.apr,
        min_payment=payload.min_payment,
        due_day=payload.due_day,
        credit_limit=payload.credit_limit,
        is_active=payload.is_active,
        updated_at=utcnow(),
    )
    db.add(debt)
    db.commit()
    db.refresh(debt)
    return _debt_to_response(debt, has_scheduled_payment=False, last_transaction_date=None)


@router.get("/api/debts/{debt_id}", response_model=DebtAccountResponse)
def get_debt(
    debt_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DebtAccountResponse:
    """Fetch a single debt account owned by the authenticated user."""
    debt = _get_owned_debt_or_404(db, debt_id, current_user.id)
    scheduled_debt_ids = _get_debt_ids_with_active_scheduled_payments(
        db, current_user.id, [debt.id]
    )
    last_transaction_dates = get_last_transaction_dates_by_debt(
        db, current_user.id, [debt.id]
    )
    return _debt_to_response(
        debt,
        has_scheduled_payment=debt.id in scheduled_debt_ids,
        last_transaction_date=last_transaction_dates.get(debt.id),
    )


@router.patch("/api/debts/{debt_id}", response_model=DebtAccountResponse)
@router.put("/api/debts/{debt_id}", response_model=DebtAccountResponse)
def update_debt(
    debt_id: int,
    payload: DebtAccountUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DebtAccountResponse:
    """Update a debt account owned by the authenticated user."""
    debt = _get_owned_debt_or_404(db, debt_id, current_user.id)
    updates = payload.model_dump(exclude_unset=True)

    for field in _NON_NULLABLE_DEBT_FIELDS:
        if field in updates and updates[field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Field '{field}' cannot be null",
            )

    for field, value in updates.items():
        if field == "category" and isinstance(value, DebtCategory):
            setattr(debt, field, value.value)
        else:
            setattr(debt, field, value)

    debt.updated_at = utcnow()
    db.add(debt)
    db.commit()
    db.refresh(debt)
    scheduled_debt_ids = _get_debt_ids_with_active_scheduled_payments(
        db, current_user.id, [debt.id]
    )
    last_transaction_dates = get_last_transaction_dates_by_debt(
        db, current_user.id, [debt.id]
    )
    return _debt_to_response(
        debt,
        has_scheduled_payment=debt.id in scheduled_debt_ids,
        last_transaction_date=last_transaction_dates.get(debt.id),
    )


@router.delete("/api/debts/{debt_id}", response_model=MessageResponse)
def delete_debt(
    debt_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Delete a debt account and cascade-delete its payment history."""
    debt = _get_owned_debt_or_404(db, debt_id, current_user.id)
    db.delete(debt)
    db.commit()
    return MessageResponse(detail="Debt account deleted")


# ---------------------------------------------------------------------------
# Atomic Debt Payments CRUD
# ---------------------------------------------------------------------------


@router.get("/api/debts/{debt_id}/payments", response_model=list[DebtPaymentResponse])
def list_debt_payments(
    debt_id: int,
    entry_type: DebtEntryType | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DebtPaymentResponse]:
    """List payments and balance entries logged against a specific debt account."""
    _get_owned_debt_or_404(db, debt_id, current_user.id)
    stmt = select(DebtPayment).where(
        DebtPayment.debt_account_id == debt_id,
        DebtPayment.user_id == current_user.id,
    )
    if entry_type is not None:
        stmt = stmt.where(DebtPayment.entry_type == entry_type.value)
    payments = list(
        db.scalars(stmt.order_by(DebtPayment.payment_date.desc(), DebtPayment.id.desc()))
    )
    return [DebtPaymentResponse.model_validate(p) for p in payments]


@router.post(
    "/api/debts/{debt_id}/payments",
    response_model=DebtPaymentResponse,
    status_code=status.HTTP_201_CREATED,
)
def log_debt_payment(
    debt_id: int,
    payload: DebtPaymentCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DebtPaymentResponse:
    """Atomically apply a payment, interest charge, fee, or adjustment to a debt account."""
    debt = _get_owned_debt_or_404(db, debt_id, current_user.id)
    source_asset = (
        _get_owned_asset_or_404(db, payload.source_asset_id, current_user.id)
        if payload.source_asset_id is not None
        else None
    )
    try:
        payment = apply_debt_payment(
            db,
            debt,
            user_id=current_user.id,
            entry_type=payload.entry_type,
            amount=payload.amount,
            payment_date=payload.payment_date,
            note=payload.note,
            principal_amount=payload.principal_amount,
            interest_amount=payload.interest_amount,
            escrow_amount=payload.escrow_amount,
            source_asset_id=source_asset.id if source_asset is not None else None,
        )
        if source_asset is not None:
            db.flush()
            create_ledger_entry_for_manual_debt_payment(
                db,
                user_id=current_user.id,
                debt=debt,
                payment=payment,
                source_asset=source_asset,
            )
        db.commit()
        db.refresh(payment)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except Exception:
        db.rollback()
        raise
    return DebtPaymentResponse.model_validate(payment)


@router.get("/api/payments", response_model=list[DebtPaymentResponse])
def list_all_payments(
    debt_account_id: int | None = Query(default=None),
    entry_type: DebtEntryType | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DebtPaymentResponse]:
    """List all debt payments and balance entries owned by the authenticated user."""
    stmt = select(DebtPayment).where(DebtPayment.user_id == current_user.id)
    if debt_account_id is not None:
        stmt = stmt.where(DebtPayment.debt_account_id == debt_account_id)
    if entry_type is not None:
        stmt = stmt.where(DebtPayment.entry_type == entry_type.value)
    stmt = stmt.order_by(DebtPayment.payment_date.desc(), DebtPayment.id.desc())
    payments = list(db.scalars(stmt))
    return [DebtPaymentResponse.model_validate(p) for p in payments]


@router.get("/api/payments/{payment_id}", response_model=DebtPaymentResponse)
def get_payment(
    payment_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DebtPaymentResponse:
    """Fetch a single debt payment owned by the authenticated user."""
    payment = _get_owned_payment_or_404(db, payment_id, current_user.id)
    return DebtPaymentResponse.model_validate(payment)


@router.patch("/api/payments/{payment_id}", response_model=DebtPaymentResponse)
@router.put("/api/payments/{payment_id}", response_model=DebtPaymentResponse)
def edit_payment(
    payment_id: int,
    payload: DebtPaymentUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DebtPaymentResponse:
    """Atomically update a debt payment and recalculate the parent debt account balance."""
    payment = _get_owned_payment_or_404(db, payment_id, current_user.id)
    debt = _get_owned_debt_or_404(db, payment.debt_account_id, current_user.id)
    updates = payload.model_dump(exclude_unset=True)

    for non_null_field in ("amount", "payment_date", "entry_type"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Field '{non_null_field}' cannot be null",
            )

    old_amount = to_money(payment.amount)
    try:
        update_debt_payment(
            db,
            debt,
            payment,
            new_entry_type=updates.get("entry_type"),
            new_amount=updates.get("amount"),
            update_principal="principal_amount" in updates,
            new_principal_amount=updates.get("principal_amount"),
            update_interest="interest_amount" in updates,
            new_interest_amount=updates.get("interest_amount"),
            update_escrow="escrow_amount" in updates,
            new_escrow_amount=updates.get("escrow_amount"),
            new_payment_date=updates.get("payment_date"),
            update_note="note" in updates,
            new_note=updates.get("note"),
        )
        sync_linked_ledger_entries_on_payment_update(
            db,
            user_id=current_user.id,
            debt=debt,
            payment=payment,
            old_amount=old_amount,
            note_updated="note" in updates,
        )
        db.commit()
        db.refresh(payment)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except Exception:
        db.rollback()
        raise
    return DebtPaymentResponse.model_validate(payment)


@router.delete("/api/payments/{payment_id}", response_model=MessageResponse)
def remove_payment(
    payment_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Atomically delete a debt payment and restore its amount to the parent debt and any linked bank account."""
    payment = _get_owned_payment_or_404(db, payment_id, current_user.id)
    debt = _get_owned_debt_or_404(db, payment.debt_account_id, current_user.id)
    try:
        rollback_and_delete_linked_ledger_entries_for_payment(
            db,
            user_id=current_user.id,
            payment_id=payment.id,
        )
        delete_debt_payment(db, debt, payment)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return MessageResponse(detail="Debt payment deleted")
