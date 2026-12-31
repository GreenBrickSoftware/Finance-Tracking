from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_workspace_owner_id, require_writer
from app.database import get_db, lock_for_update
from app.models import (
    AssetAccount,
    DebtAccount,
    DebtPayment,
    ScheduledCashflow,
    ScheduledDebtCharge,
    User,
    utcnow,
)
from app.schemas.common import (
    CashflowFrequency,
    CashflowType,
    DebtCategory,
    DebtEntryType,
    MessageResponse,
)
from app.schemas.debt import (
    DebtAccountCreate,
    DebtAccountResponse,
    DebtAccountUpdate,
    DebtPaymentCreate,
    DebtPaymentResponse,
    DebtPaymentUpdate,
    DebtReconcileRequest,
    DebtReconcileResponse,
    ScheduledDebtChargeCreate,
    ScheduledDebtChargeResponse,
    ScheduledDebtChargeUpdate,
)
from app.services.audit_service import record_audit
from app.services.debt_service import (
    ZERO,
    apply_debt_payment,
    delete_debt_payment,
    get_last_transaction_dates_by_debt,
    reconcile_debt_account,
    summarize_scheduled_charges_by_debt,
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

_NON_NULLABLE_CHARGE_FIELDS = {
    "title",
    "estimated_amount",
    "frequency",
    "next_date",
    "is_active",
}


def _get_owned_debt_or_404(db: Session, debt_id: int, user_id: int) -> DebtAccount:
    debt = db.scalar(
        lock_for_update(
            select(DebtAccount).where(
                DebtAccount.id == debt_id,
                DebtAccount.user_id == user_id,
            ),
            db,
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
        lock_for_update(
            select(AssetAccount).where(
                AssetAccount.id == asset_id,
                AssetAccount.user_id == user_id,
            ),
            db,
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
        lock_for_update(
            select(DebtPayment).where(
                DebtPayment.id == payment_id,
                DebtPayment.user_id == user_id,
            ),
            db,
        )
    )
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Debt payment not found",
        )
    return payment


def _get_owned_scheduled_charge_or_404(
    db: Session,
    charge_id: int,
    user_id: int,
) -> ScheduledDebtCharge:
    charge = db.scalar(
        lock_for_update(
            select(ScheduledDebtCharge).where(
                ScheduledDebtCharge.id == charge_id,
                ScheduledDebtCharge.user_id == user_id,
            ),
            db,
        )
    )
    if charge is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled debt charge not found",
        )
    return charge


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
    has_scheduled_charge: bool = False,
    estimated_monthly_charge: Decimal = ZERO,
    last_transaction_date: date | None = None,
) -> DebtAccountResponse:
    return DebtAccountResponse.model_validate(debt).model_copy(
        update={
            "has_scheduled_payment": has_scheduled_payment,
            "has_scheduled_charge": has_scheduled_charge,
            "estimated_monthly_charge": to_money(estimated_monthly_charge),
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
    stmt = select(DebtAccount).where(DebtAccount.user_id == get_workspace_owner_id(current_user))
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
        db, get_workspace_owner_id(current_user), debt_ids
    )
    charge_debt_ids, monthly_charges_by_debt = summarize_scheduled_charges_by_debt(
        db, get_workspace_owner_id(current_user), debt_ids
    )
    last_transaction_dates = get_last_transaction_dates_by_debt(
        db, get_workspace_owner_id(current_user), debt_ids
    )
    return [
        _debt_to_response(
            d,
            has_scheduled_payment=d.id in scheduled_debt_ids,
            has_scheduled_charge=d.id in charge_debt_ids,
            estimated_monthly_charge=monthly_charges_by_debt.get(d.id, ZERO),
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
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> DebtAccountResponse:
    """Create a new manual-entry debt account."""
    debt = DebtAccount(
        user_id=get_workspace_owner_id(current_user),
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
    db.flush()
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="debt.created",
        entity_type="debt",
        entity_id=debt.id,
        summary=f"Created debt '{debt.name}' (${debt.balance:.2f})",
    )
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
    debt = _get_owned_debt_or_404(db, debt_id, get_workspace_owner_id(current_user))
    scheduled_debt_ids = _get_debt_ids_with_active_scheduled_payments(
        db, get_workspace_owner_id(current_user), [debt.id]
    )
    charge_debt_ids, monthly_charges_by_debt = summarize_scheduled_charges_by_debt(
        db, get_workspace_owner_id(current_user), [debt.id]
    )
    last_transaction_dates = get_last_transaction_dates_by_debt(
        db, get_workspace_owner_id(current_user), [debt.id]
    )
    return _debt_to_response(
        debt,
        has_scheduled_payment=debt.id in scheduled_debt_ids,
        has_scheduled_charge=debt.id in charge_debt_ids,
        estimated_monthly_charge=monthly_charges_by_debt.get(debt.id, ZERO),
        last_transaction_date=last_transaction_dates.get(debt.id),
    )


@router.patch("/api/debts/{debt_id}", response_model=DebtAccountResponse)
@router.put("/api/debts/{debt_id}", response_model=DebtAccountResponse)
def update_debt(
    debt_id: int,
    payload: DebtAccountUpdate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> DebtAccountResponse:
    """Update a debt account owned by the authenticated user."""
    debt = _get_owned_debt_or_404(db, debt_id, get_workspace_owner_id(current_user))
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
    changed_fields = ", ".join(sorted(updates.keys())) if updates else "no fields"
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="debt.updated",
        entity_type="debt",
        entity_id=debt.id,
        summary=f"Updated debt '{debt.name}' ({changed_fields})",
    )
    db.commit()
    db.refresh(debt)
    scheduled_debt_ids = _get_debt_ids_with_active_scheduled_payments(
        db, get_workspace_owner_id(current_user), [debt.id]
    )
    charge_debt_ids, monthly_charges_by_debt = summarize_scheduled_charges_by_debt(
        db, get_workspace_owner_id(current_user), [debt.id]
    )
    last_transaction_dates = get_last_transaction_dates_by_debt(
        db, get_workspace_owner_id(current_user), [debt.id]
    )
    return _debt_to_response(
        debt,
        has_scheduled_payment=debt.id in scheduled_debt_ids,
        has_scheduled_charge=debt.id in charge_debt_ids,
        estimated_monthly_charge=monthly_charges_by_debt.get(debt.id, ZERO),
        last_transaction_date=last_transaction_dates.get(debt.id),
    )


@router.delete("/api/debts/{debt_id}", response_model=MessageResponse)
def delete_debt(
    debt_id: int,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Delete a debt account and cascade-delete its payment history."""
    debt = _get_owned_debt_or_404(db, debt_id, get_workspace_owner_id(current_user))
    deleted_id = debt.id
    deleted_name = debt.name
    db.delete(debt)
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="debt.deleted",
        entity_type="debt",
        entity_id=deleted_id,
        summary=f"Deleted debt '{deleted_name}'",
    )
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
    _get_owned_debt_or_404(db, debt_id, get_workspace_owner_id(current_user))
    stmt = select(DebtPayment).where(
        DebtPayment.debt_account_id == debt_id,
        DebtPayment.user_id == get_workspace_owner_id(current_user),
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
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> DebtPaymentResponse:
    """Atomically apply a payment, interest charge, fee, or adjustment to a debt account."""
    debt = _get_owned_debt_or_404(db, debt_id, get_workspace_owner_id(current_user))
    source_asset = (
        _get_owned_asset_or_404(db, payload.source_asset_id, get_workspace_owner_id(current_user))
        if payload.source_asset_id is not None
        else None
    )
    try:
        payment = apply_debt_payment(
            db,
            debt,
            user_id=get_workspace_owner_id(current_user),
            entry_type=payload.entry_type,
            amount=payload.amount,
            payment_date=payload.payment_date,
            note=payload.note,
            principal_amount=payload.principal_amount,
            interest_amount=payload.interest_amount,
            escrow_amount=payload.escrow_amount,
            source_asset_id=source_asset.id if source_asset is not None else None,
        )
        db.flush()
        if source_asset is not None:
            create_ledger_entry_for_manual_debt_payment(
                db,
                user_id=get_workspace_owner_id(current_user),
                debt=debt,
                payment=payment,
                source_asset=source_asset,
            )
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="payment.created",
            entity_type="payment",
            entity_id=payment.id,
            summary=f"Logged {payment.entry_type} of ${payment.amount:.2f} on '{debt.name}'",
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
    stmt = select(DebtPayment).where(DebtPayment.user_id == get_workspace_owner_id(current_user))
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
    payment = _get_owned_payment_or_404(db, payment_id, get_workspace_owner_id(current_user))
    return DebtPaymentResponse.model_validate(payment)


@router.patch("/api/payments/{payment_id}", response_model=DebtPaymentResponse)
@router.put("/api/payments/{payment_id}", response_model=DebtPaymentResponse)
def edit_payment(
    payment_id: int,
    payload: DebtPaymentUpdate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> DebtPaymentResponse:
    """Atomically update a debt payment and recalculate the parent debt account balance."""
    payment = _get_owned_payment_or_404(db, payment_id, get_workspace_owner_id(current_user))
    debt = _get_owned_debt_or_404(db, payment.debt_account_id, get_workspace_owner_id(current_user))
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
            user_id=get_workspace_owner_id(current_user),
            debt=debt,
            payment=payment,
            old_amount=old_amount,
            note_updated="note" in updates,
        )
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="payment.updated",
            entity_type="payment",
            entity_id=payment.id,
            summary=f"Updated {payment.entry_type} on '{debt.name}' (${payment.amount:.2f})",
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
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Atomically delete a debt payment and restore its amount to the parent debt and any linked bank account."""
    payment = _get_owned_payment_or_404(db, payment_id, get_workspace_owner_id(current_user))
    debt = _get_owned_debt_or_404(db, payment.debt_account_id, get_workspace_owner_id(current_user))
    try:
        deleted_payment_id = payment.id
        deleted_entry_type = payment.entry_type
        deleted_amount = payment.amount
        debt_name = debt.name
        rollback_and_delete_linked_ledger_entries_for_payment(
            db,
            user_id=get_workspace_owner_id(current_user),
            payment_id=payment.id,
        )
        delete_debt_payment(db, debt, payment)
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="payment.deleted",
            entity_type="payment",
            entity_id=deleted_payment_id,
            summary=f"Deleted {deleted_entry_type} of ${deleted_amount:.2f} on '{debt_name}'",
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return MessageResponse(detail="Debt payment deleted")


# ---------------------------------------------------------------------------
# Scheduled Estimated Debt Charges CRUD
# ---------------------------------------------------------------------------


@router.get("/api/debt-charges", response_model=list[ScheduledDebtChargeResponse])
def list_all_scheduled_debt_charges(
    debt_account_id: int | None = Query(default=None),
    include_inactive: bool = Query(default=True),
    is_active: bool | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ScheduledDebtChargeResponse]:
    """List scheduled estimated debt charges owned by the authenticated user."""
    stmt = select(ScheduledDebtCharge).where(ScheduledDebtCharge.user_id == get_workspace_owner_id(current_user))
    if debt_account_id is not None:
        stmt = stmt.where(ScheduledDebtCharge.debt_account_id == debt_account_id)
    if is_active is not None:
        stmt = stmt.where(ScheduledDebtCharge.is_active == is_active)
    elif not include_inactive:
        stmt = stmt.where(ScheduledDebtCharge.is_active.is_(True))
    stmt = stmt.order_by(ScheduledDebtCharge.next_date.asc(), ScheduledDebtCharge.id.asc())
    items = list(db.scalars(stmt))
    return [ScheduledDebtChargeResponse.model_validate(item) for item in items]


@router.get("/api/debts/{debt_id}/charges", response_model=list[ScheduledDebtChargeResponse])
def list_debt_scheduled_charges(
    debt_id: int,
    include_inactive: bool = Query(default=True),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ScheduledDebtChargeResponse]:
    """List scheduled estimated charges for a specific owned debt account."""
    _get_owned_debt_or_404(db, debt_id, get_workspace_owner_id(current_user))
    stmt = select(ScheduledDebtCharge).where(
        ScheduledDebtCharge.user_id == get_workspace_owner_id(current_user),
        ScheduledDebtCharge.debt_account_id == debt_id,
    )
    if not include_inactive:
        stmt = stmt.where(ScheduledDebtCharge.is_active.is_(True))
    stmt = stmt.order_by(ScheduledDebtCharge.next_date.asc(), ScheduledDebtCharge.id.asc())
    items = list(db.scalars(stmt))
    return [ScheduledDebtChargeResponse.model_validate(item) for item in items]


@router.post(
    "/api/debts/{debt_id}/charges",
    response_model=ScheduledDebtChargeResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_scheduled_debt_charge(
    debt_id: int,
    payload: ScheduledDebtChargeCreate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> ScheduledDebtChargeResponse:
    """Create a forecast-only scheduled estimated charge on an owned debt account."""
    debt = _get_owned_debt_or_404(db, debt_id, get_workspace_owner_id(current_user))
    now = utcnow()
    charge = ScheduledDebtCharge(
        user_id=get_workspace_owner_id(current_user),
        debt_account_id=debt.id,
        title=payload.title,
        estimated_amount=payload.estimated_amount,
        frequency=payload.frequency.value,
        next_date=payload.next_date,
        end_date=payload.end_date,
        is_active=payload.is_active,
        note=payload.note,
        last_reconciled_date=None,
        created_at=now,
        updated_at=now,
    )
    db.add(charge)
    db.flush()
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="charge.created",
        entity_type="debt_charge",
        entity_id=charge.id,
        summary=f"Created estimated charge '{charge.title}' (${charge.estimated_amount:.2f}) on '{debt.name}'",
    )
    db.commit()
    db.refresh(charge)
    return ScheduledDebtChargeResponse.model_validate(charge)


@router.patch("/api/debt-charges/{charge_id}", response_model=ScheduledDebtChargeResponse)
@router.put("/api/debt-charges/{charge_id}", response_model=ScheduledDebtChargeResponse)
def update_scheduled_debt_charge(
    charge_id: int,
    payload: ScheduledDebtChargeUpdate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> ScheduledDebtChargeResponse:
    """Update an owned scheduled estimated debt charge."""
    charge = _get_owned_scheduled_charge_or_404(db, charge_id, get_workspace_owner_id(current_user))
    updates = payload.model_dump(exclude_unset=True)

    for field in _NON_NULLABLE_CHARGE_FIELDS:
        if field in updates and updates[field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Field '{field}' cannot be null",
            )

    effective_is_active = updates.get("is_active", charge.is_active)
    effective_next_date = updates.get("next_date", charge.next_date)
    effective_end_date = updates["end_date"] if "end_date" in updates else charge.end_date
    if (
        effective_is_active
        and effective_end_date is not None
        and effective_end_date < effective_next_date
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="end_date cannot be earlier than next_date",
        )

    for field, value in updates.items():
        if field == "frequency" and isinstance(value, CashflowFrequency):
            setattr(charge, field, value.value)
        else:
            setattr(charge, field, value)

    charge.updated_at = utcnow()
    db.add(charge)
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="charge.updated",
        entity_type="debt_charge",
        entity_id=charge.id,
        summary=f"Updated estimated charge '{charge.title}' (${charge.estimated_amount:.2f})",
    )
    db.commit()
    db.refresh(charge)
    return ScheduledDebtChargeResponse.model_validate(charge)


@router.delete("/api/debt-charges/{charge_id}", response_model=MessageResponse)
def delete_scheduled_debt_charge(
    charge_id: int,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Delete an owned scheduled estimated debt charge."""
    charge = _get_owned_scheduled_charge_or_404(db, charge_id, get_workspace_owner_id(current_user))
    deleted_charge_id = charge.id
    deleted_charge_title = charge.title
    db.delete(charge)
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="charge.deleted",
        entity_type="debt_charge",
        entity_id=deleted_charge_id,
        summary=f"Deleted estimated charge '{deleted_charge_title}'",
    )
    db.commit()
    return MessageResponse(detail="Scheduled debt charge deleted")


# ---------------------------------------------------------------------------
# Atomic Statement Reconciliation (New Spend + Interest + Estimate Updates)
# ---------------------------------------------------------------------------


@router.post("/api/debts/{debt_id}/reconcile", response_model=DebtReconcileResponse)
def reconcile_debt(
    debt_id: int,
    payload: DebtReconcileRequest,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> DebtReconcileResponse:
    """Atomically reconcile a debt statement balance with exact new spend, interest, and estimate updates."""
    debt = _get_owned_debt_or_404(db, debt_id, get_workspace_owner_id(current_user))

    referenced_charge_ids = set(payload.reconciled_charge_ids) | {
        upd.charge_id for upd in payload.updated_charge_estimates
    }
    charges_by_id: dict[int, ScheduledDebtCharge] = {}
    if referenced_charge_ids:
        rows = list(
            db.scalars(
                select(ScheduledDebtCharge).where(
                    ScheduledDebtCharge.user_id == get_workspace_owner_id(current_user),
                    ScheduledDebtCharge.debt_account_id == debt.id,
                    ScheduledDebtCharge.id.in_(referenced_charge_ids),
                )
            )
        )
        charges_by_id = {row.id: row for row in rows}
        missing = sorted(referenced_charge_ids - set(charges_by_id.keys()))
        if missing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Scheduled debt charge(s) not found for this debt account: {missing}",
            )

    reconciled_charges = [charges_by_id[cid] for cid in payload.reconciled_charge_ids]
    updated_estimates_map = {
        upd.charge_id: (charges_by_id[upd.charge_id], upd.estimated_amount)
        for upd in payload.updated_charge_estimates
    }

    try:
        entries, touched_charges, prev_bal, new_bal, bal_delta = reconcile_debt_account(
            db,
            debt,
            user_id=get_workspace_owner_id(current_user),
            statement_balance=payload.statement_balance,
            reconcile_date=payload.reconcile_date,
            new_spend_amount=payload.new_spend_amount,
            interest_amount=payload.interest_amount,
            fee_amount=payload.fee_amount,
            adjustment_amount=payload.adjustment_amount,
            payment_amount=payload.payment_amount,
            note=payload.note,
            reconciled_charges=reconciled_charges,
            updated_estimates_by_id=updated_estimates_map,
        )
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="debt.reconciled",
            entity_type="debt",
            entity_id=debt.id,
            summary=f"Reconciled debt '{debt.name}' from ${prev_bal:.2f} to ${new_bal:.2f}",
        )
        db.commit()
        db.refresh(debt)
        for entry in entries:
            db.refresh(entry)
        for charge in touched_charges:
            db.refresh(charge)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except Exception:
        db.rollback()
        raise

    scheduled_debt_ids = _get_debt_ids_with_active_scheduled_payments(
        db, get_workspace_owner_id(current_user), [debt.id]
    )
    charge_debt_ids, monthly_charges_by_debt = summarize_scheduled_charges_by_debt(
        db, get_workspace_owner_id(current_user), [debt.id]
    )
    last_transaction_dates = get_last_transaction_dates_by_debt(
        db, get_workspace_owner_id(current_user), [debt.id]
    )

    return DebtReconcileResponse(
        debt_account=_debt_to_response(
            debt,
            has_scheduled_payment=debt.id in scheduled_debt_ids,
            has_scheduled_charge=debt.id in charge_debt_ids,
            estimated_monthly_charge=monthly_charges_by_debt.get(debt.id, ZERO),
            last_transaction_date=last_transaction_dates.get(debt.id),
        ),
        entries=[DebtPaymentResponse.model_validate(e) for e in entries],
        updated_scheduled_charges=[
            ScheduledDebtChargeResponse.model_validate(c) for c in touched_charges
        ],
        previous_balance=prev_bal,
        new_balance=new_bal,
        balance_delta=bal_delta,
    )
