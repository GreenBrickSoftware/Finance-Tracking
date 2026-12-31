from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_workspace_owner_id, require_writer
from app.database import get_db, lock_for_update
from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    ScheduledCashflow,
    User,
)
from app.schemas.cashflow import (
    AssetAccountResponse,
    CashflowExecuteRequest,
    CashflowExecuteResponse,
    CashflowLedgerCreate,
    CashflowLedgerResponse,
    CashflowLedgerReverseRequest,
    CashflowLedgerReverseResponse,
    CashflowLedgerUpdate,
    ScheduledCashflowCreate,
    ScheduledCashflowResponse,
    ScheduledCashflowUpdate,
    validate_cashflow_targets,
)
from app.schemas.common import CashflowFrequency, CashflowType, MessageResponse
from app.schemas.debt import (
    DebtAccountResponse,
    DebtPaymentResponse,
    normalize_payment_breakdown,
)
from app.services.audit_service import record_audit
from app.services.debt_service import get_last_transaction_dates_by_debt, to_money
from app.services.forecast_engine import advance_scheduled_cashflow_in_place
from app.services.ledger_service import (
    apply_ledger_effect,
    build_compensating_reversal_entry,
    rollback_ledger_effect,
    update_ledger_entry_atomically,
)

router = APIRouter(prefix="/api/cashflows", tags=["cashflows"])

_NON_NULLABLE_CASHFLOW_FIELDS = {
    "asset_account_id",
    "title",
    "flow_type",
    "amount",
    "frequency",
    "next_date",
    "is_active",
}

_NON_NULLABLE_LEDGER_FIELDS = {
    "asset_account_id",
    "title",
    "flow_type",
    "amount",
    "posted_date",
}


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
            detail="Asset account not found",
        )
    return asset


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
            detail="Linked debt account not found",
        )
    return debt


def _get_owned_cashflow_or_404(db: Session, cashflow_id: int, user_id: int) -> ScheduledCashflow:
    cashflow = db.scalar(
        lock_for_update(
            select(ScheduledCashflow).where(
                ScheduledCashflow.id == cashflow_id,
                ScheduledCashflow.user_id == user_id,
            ),
            db,
        )
    )
    if cashflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled cashflow not found",
        )
    return cashflow


def _get_owned_ledger_or_404(db: Session, ledger_id: int, user_id: int) -> CashflowLedger:
    entry = db.scalar(
        lock_for_update(
            select(CashflowLedger).where(
                CashflowLedger.id == ledger_id,
                CashflowLedger.user_id == user_id,
            ),
            db,
        )
    )
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ledger entry not found",
        )
    return entry


# ---------------------------------------------------------------------------
# Cashflow Ledger (declared before /{cashflow_id} to avoid path shadowing)
# ---------------------------------------------------------------------------


@router.get("/ledger", response_model=list[CashflowLedgerResponse])
def list_cashflow_ledger(
    asset_account_id: int | None = Query(default=None),
    flow_type: CashflowType | None = Query(default=None),
    is_recurring: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CashflowLedgerResponse]:
    """List posted cashflow ledger entries owned by the authenticated user."""
    stmt = select(CashflowLedger).where(CashflowLedger.user_id == get_workspace_owner_id(current_user))
    if asset_account_id is not None:
        stmt = stmt.where(
            or_(
                CashflowLedger.asset_account_id == asset_account_id,
                CashflowLedger.to_asset_account_id == asset_account_id,
            )
        )
    if flow_type is not None:
        stmt = stmt.where(CashflowLedger.flow_type == flow_type.value)
    if is_recurring is not None:
        stmt = stmt.where(CashflowLedger.is_recurring == is_recurring)
    stmt = stmt.order_by(CashflowLedger.posted_date.desc(), CashflowLedger.id.desc())
    stmt = stmt.offset(offset).limit(limit)

    entries = list(db.scalars(stmt))
    return [CashflowLedgerResponse.model_validate(entry) for entry in entries]


@router.post(
    "/ledger",
    response_model=CashflowLedgerResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_manual_ledger_entry(
    payload: CashflowLedgerCreate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> CashflowLedgerResponse:
    """Manually post a ledger entry (deposit, debit, or transfer) and atomically update balances."""
    asset = _get_owned_asset_or_404(db, payload.asset_account_id, get_workspace_owner_id(current_user))
    dest_asset = (
        _get_owned_asset_or_404(db, payload.to_asset_account_id, get_workspace_owner_id(current_user))
        if payload.to_asset_account_id is not None
        else None
    )
    linked_debt = (
        _get_owned_debt_or_404(db, payload.linked_debt_id, get_workspace_owner_id(current_user))
        if payload.linked_debt_id is not None
        else None
    )
    scheduled = (
        _get_owned_cashflow_or_404(db, payload.scheduled_id, get_workspace_owner_id(current_user))
        if payload.scheduled_id is not None
        else None
    )
    entry_is_recurring = (
        scheduled is not None and scheduled.frequency != CashflowFrequency.one_time.value
    )

    amt = to_money(payload.amount)
    try:
        debt_payment = apply_ledger_effect(
            db,
            user_id=get_workspace_owner_id(current_user),
            flow_type=payload.flow_type.value,
            amount=amt,
            posted_date=payload.posted_date,
            title=payload.title,
            source_asset=asset,
            dest_asset=dest_asset,
            linked_debt=linked_debt,
            note_prefix="Posted from ledger",
            principal_amount=payload.principal_amount,
            interest_amount=payload.interest_amount,
            escrow_amount=payload.escrow_amount,
        )
        entry = CashflowLedger(
            user_id=get_workspace_owner_id(current_user),
            asset_account_id=asset.id,
            to_asset_account_id=dest_asset.id if dest_asset is not None else None,
            linked_debt_id=linked_debt.id if linked_debt is not None else None,
            linked_payment_id=debt_payment.id if debt_payment is not None else None,
            scheduled_id=payload.scheduled_id,
            title=payload.title,
            flow_type=payload.flow_type.value,
            amount=amt,
            posted_date=payload.posted_date,
            is_recurring=entry_is_recurring,
            is_reversed=False,
            reversed_entry_id=None,
        )
        db.add(entry)
        db.flush()
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="ledger.created",
            entity_type="ledger",
            entity_id=entry.id,
            summary=f"Posted {entry.flow_type} ledger entry '{entry.title}' (${amt:.2f})",
        )
        db.commit()
        db.refresh(entry)
    except Exception:
        db.rollback()
        raise
    return CashflowLedgerResponse.model_validate(entry)


@router.patch("/ledger/{ledger_id}", response_model=CashflowLedgerResponse)
def update_ledger_entry(
    ledger_id: int,
    payload: CashflowLedgerUpdate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> CashflowLedgerResponse:
    """Atomically edit a recorded ledger entry and reconcile affected asset and debt balances."""
    entry = _get_owned_ledger_or_404(db, ledger_id, get_workspace_owner_id(current_user))
    if entry.is_reversed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot edit a ledger entry that has already been reversed",
        )
    if entry.reversed_entry_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot edit a compensating reversal ledger entry",
        )

    updates = payload.model_dump(exclude_unset=True)
    for field in _NON_NULLABLE_LEDGER_FIELDS:
        if field in updates and updates[field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Field '{field}' cannot be null",
            )

    effective_flow_type = updates.get("flow_type", entry.flow_type)
    effective_flow_type_str = (
        effective_flow_type.value
        if isinstance(effective_flow_type, CashflowType)
        else str(effective_flow_type)
    )
    effective_asset_id = updates.get("asset_account_id", entry.asset_account_id)
    effective_title = updates.get("title", entry.title)
    effective_amount = (
        to_money(updates["amount"]) if "amount" in updates else to_money(entry.amount)
    )
    effective_posted_date = updates.get("posted_date", entry.posted_date)

    effective_to_asset_id = entry.to_asset_account_id
    effective_linked_debt_id = entry.linked_debt_id

    if "to_asset_account_id" in updates:
        effective_to_asset_id = updates["to_asset_account_id"]
        if (
            effective_to_asset_id is not None
            and "linked_debt_id" not in updates
            and effective_flow_type_str == CashflowType.transfer.value
        ):
            effective_linked_debt_id = None
    elif effective_flow_type_str != CashflowType.transfer.value:
        effective_to_asset_id = None

    if "linked_debt_id" in updates:
        effective_linked_debt_id = updates["linked_debt_id"]
        if (
            effective_linked_debt_id is not None
            and "to_asset_account_id" not in updates
            and effective_flow_type_str == CashflowType.transfer.value
        ):
            effective_to_asset_id = None

    try:
        validate_cashflow_targets(
            effective_flow_type_str,
            effective_asset_id,
            effective_to_asset_id,
            effective_linked_debt_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    new_source_asset = _get_owned_asset_or_404(db, effective_asset_id, get_workspace_owner_id(current_user))
    new_dest_asset = (
        _get_owned_asset_or_404(db, effective_to_asset_id, get_workspace_owner_id(current_user))
        if effective_to_asset_id is not None
        else None
    )
    new_linked_debt = (
        _get_owned_debt_or_404(db, effective_linked_debt_id, get_workspace_owner_id(current_user))
        if effective_linked_debt_id is not None
        else None
    )

    has_non_null_breakdown = any(
        updates.get(k) is not None
        for k in ("principal_amount", "interest_amount", "escrow_amount")
    )
    if has_non_null_breakdown and (
        new_linked_debt is None
        or effective_flow_type_str == CashflowType.deposit.value
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Payment breakdown (principal, interest, escrow) is only valid for debits or transfers linked to a debt",
        )

    try:
        update_ledger_entry_atomically(
            db,
            entry,
            user_id=get_workspace_owner_id(current_user),
            new_source_asset=new_source_asset,
            new_dest_asset=new_dest_asset,
            new_linked_debt=new_linked_debt,
            new_flow_type=effective_flow_type_str,
            new_title=effective_title,
            new_amount=effective_amount,
            new_posted_date=effective_posted_date,
            update_principal="principal_amount" in updates,
            new_principal_amount=updates.get("principal_amount"),
            update_interest="interest_amount" in updates,
            new_interest_amount=updates.get("interest_amount"),
            update_escrow="escrow_amount" in updates,
            new_escrow_amount=updates.get("escrow_amount"),
        )
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="ledger.updated",
            entity_type="ledger",
            entity_id=entry.id,
            summary=f"Updated ledger entry '{entry.title}' (${entry.amount:.2f})",
        )
        db.commit()
        db.refresh(entry)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except Exception:
        db.rollback()
        raise
    return CashflowLedgerResponse.model_validate(entry)


@router.post("/ledger/{ledger_id}/reverse", response_model=CashflowLedgerReverseResponse)
def reverse_ledger_entry(
    ledger_id: int,
    payload: CashflowLedgerReverseRequest | None = Body(default=None),
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> CashflowLedgerReverseResponse:
    """Atomically reverse a recorded ledger entry, restoring balances and inserting a reversal row."""
    entry = _get_owned_ledger_or_404(db, ledger_id, get_workspace_owner_id(current_user))
    if entry.is_reversed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ledger entry has already been reversed",
        )
    if entry.reversed_entry_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot reverse a compensating reversal ledger entry",
        )

    rev_date = (
        payload.posted_date
        if payload is not None and payload.posted_date is not None
        else date.today()
    )

    try:
        src_asset, dest_asset, affected_debt = rollback_ledger_effect(
            db, entry, get_workspace_owner_id(current_user)
        )
        if src_asset is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Asset account not found",
            )
        entry.is_reversed = True
        db.add(entry)

        reversal_entry = build_compensating_reversal_entry(
            entry,
            user_id=get_workspace_owner_id(current_user),
            posted_date=rev_date,
        )
        db.add(reversal_entry)
        db.flush()
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="ledger.reversed",
            entity_type="ledger",
            entity_id=entry.id,
            summary=f"Reversed ledger entry '{entry.title}' (${entry.amount:.2f})",
        )
        db.commit()

        db.refresh(entry)
        db.refresh(reversal_entry)
        db.refresh(src_asset)
        if dest_asset is not None:
            db.refresh(dest_asset)
        if affected_debt is not None:
            db.refresh(affected_debt)
    except Exception:
        db.rollback()
        raise

    affected_debt_last_tx = (
        get_last_transaction_dates_by_debt(db, get_workspace_owner_id(current_user), [affected_debt.id]).get(
            affected_debt.id
        )
        if affected_debt is not None
        else None
    )

    return CashflowLedgerReverseResponse(
        original_entry=CashflowLedgerResponse.model_validate(entry),
        reversal_entry=CashflowLedgerResponse.model_validate(reversal_entry),
        asset_account=AssetAccountResponse.model_validate(src_asset),
        destination_asset_account=(
            AssetAccountResponse.model_validate(dest_asset) if dest_asset else None
        ),
        debt_account=(
            DebtAccountResponse.model_validate(affected_debt).model_copy(
                update={"last_transaction_date": affected_debt_last_tx}
            )
            if affected_debt
            else None
        ),
    )


@router.delete("/ledger/{ledger_id}", response_model=MessageResponse)
def delete_ledger_entry(
    ledger_id: int,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Atomically roll back a ledger entry's balance/debt effects (unless already reversed) and delete it."""
    entry = _get_owned_ledger_or_404(db, ledger_id, get_workspace_owner_id(current_user))
    try:
        deleted_entry_id = entry.id
        deleted_title = entry.title
        deleted_amount = entry.amount
        if not entry.is_reversed and entry.reversed_entry_id is None:
            rollback_ledger_effect(db, entry, get_workspace_owner_id(current_user))
        db.delete(entry)
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="ledger.deleted",
            entity_type="ledger",
            entity_id=deleted_entry_id,
            summary=f"Deleted ledger entry '{deleted_title}' (${deleted_amount:.2f})",
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return MessageResponse(detail="Ledger entry deleted")


# ---------------------------------------------------------------------------
# Scheduled Cashflows CRUD
# ---------------------------------------------------------------------------


@router.get("", response_model=list[ScheduledCashflowResponse])
def list_scheduled_cashflows(
    include_inactive: bool = Query(default=True),
    is_active: bool | None = Query(default=None),
    asset_account_id: int | None = Query(default=None),
    flow_type: CashflowType | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ScheduledCashflowResponse]:
    """List scheduled cashflows owned by the authenticated user."""
    stmt = select(ScheduledCashflow).where(ScheduledCashflow.user_id == get_workspace_owner_id(current_user))
    if is_active is not None:
        stmt = stmt.where(ScheduledCashflow.is_active == is_active)
    elif not include_inactive:
        stmt = stmt.where(ScheduledCashflow.is_active.is_(True))
    if asset_account_id is not None:
        stmt = stmt.where(
            or_(
                ScheduledCashflow.asset_account_id == asset_account_id,
                ScheduledCashflow.to_asset_account_id == asset_account_id,
            )
        )
    if flow_type is not None:
        stmt = stmt.where(ScheduledCashflow.flow_type == flow_type.value)
    stmt = stmt.order_by(ScheduledCashflow.next_date.asc(), ScheduledCashflow.id.asc())

    items = list(db.scalars(stmt))
    return [ScheduledCashflowResponse.model_validate(item) for item in items]


@router.post(
    "",
    response_model=ScheduledCashflowResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_scheduled_cashflow(
    payload: ScheduledCashflowCreate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> ScheduledCashflowResponse:
    """Create a manual scheduled deposit, debit, or transfer cashflow."""
    _get_owned_asset_or_404(db, payload.asset_account_id, get_workspace_owner_id(current_user))
    if payload.to_asset_account_id is not None:
        _get_owned_asset_or_404(db, payload.to_asset_account_id, get_workspace_owner_id(current_user))
    if payload.linked_debt_id is not None:
        _get_owned_debt_or_404(db, payload.linked_debt_id, get_workspace_owner_id(current_user))

    cashflow = ScheduledCashflow(
        user_id=get_workspace_owner_id(current_user),
        asset_account_id=payload.asset_account_id,
        to_asset_account_id=payload.to_asset_account_id,
        linked_debt_id=payload.linked_debt_id,
        title=payload.title,
        flow_type=payload.flow_type.value,
        amount=payload.amount,
        frequency=payload.frequency.value,
        next_date=payload.next_date,
        end_date=payload.end_date,
        is_active=payload.is_active,
    )
    db.add(cashflow)
    db.flush()
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="cashflow.created",
        entity_type="cashflow",
        entity_id=cashflow.id,
        summary=f"Created scheduled {cashflow.flow_type} '{cashflow.title}' (${cashflow.amount:.2f})",
    )
    db.commit()
    db.refresh(cashflow)
    return ScheduledCashflowResponse.model_validate(cashflow)


@router.get("/{cashflow_id}", response_model=ScheduledCashflowResponse)
def get_scheduled_cashflow(
    cashflow_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScheduledCashflowResponse:
    """Fetch a single scheduled cashflow owned by the authenticated user."""
    cashflow = _get_owned_cashflow_or_404(db, cashflow_id, get_workspace_owner_id(current_user))
    return ScheduledCashflowResponse.model_validate(cashflow)


@router.patch("/{cashflow_id}", response_model=ScheduledCashflowResponse)
@router.put("/{cashflow_id}", response_model=ScheduledCashflowResponse)
def update_scheduled_cashflow(
    cashflow_id: int,
    payload: ScheduledCashflowUpdate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> ScheduledCashflowResponse:
    """Update a scheduled cashflow owned by the authenticated user."""
    cashflow = _get_owned_cashflow_or_404(db, cashflow_id, get_workspace_owner_id(current_user))
    updates = payload.model_dump(exclude_unset=True)

    for field in _NON_NULLABLE_CASHFLOW_FIELDS:
        if field in updates and updates[field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Field '{field}' cannot be null",
            )

    if "asset_account_id" in updates:
        _get_owned_asset_or_404(db, updates["asset_account_id"], get_workspace_owner_id(current_user))
    if "to_asset_account_id" in updates and updates["to_asset_account_id"] is not None:
        _get_owned_asset_or_404(db, updates["to_asset_account_id"], get_workspace_owner_id(current_user))
    if "linked_debt_id" in updates and updates["linked_debt_id"] is not None:
        _get_owned_debt_or_404(db, updates["linked_debt_id"], get_workspace_owner_id(current_user))

    effective_flow_type = updates.get("flow_type", cashflow.flow_type)
    effective_flow_type_str = (
        effective_flow_type.value
        if isinstance(effective_flow_type, CashflowType)
        else str(effective_flow_type)
    )
    effective_asset_id = updates.get("asset_account_id", cashflow.asset_account_id)
    if "to_asset_account_id" in updates:
        effective_to_asset_id = updates["to_asset_account_id"]
    elif effective_flow_type_str != CashflowType.transfer.value:
        effective_to_asset_id = None
        updates["to_asset_account_id"] = None
    else:
        effective_to_asset_id = cashflow.to_asset_account_id

    effective_linked_debt_id = (
        updates["linked_debt_id"] if "linked_debt_id" in updates else cashflow.linked_debt_id
    )

    try:
        validate_cashflow_targets(
            effective_flow_type_str,
            effective_asset_id,
            effective_to_asset_id,
            effective_linked_debt_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    effective_is_active = updates.get("is_active", cashflow.is_active)
    effective_next_date = updates.get("next_date", cashflow.next_date)
    effective_end_date = updates["end_date"] if "end_date" in updates else cashflow.end_date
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
        if field == "flow_type" and isinstance(value, CashflowType):
            setattr(cashflow, field, value.value)
        elif field == "frequency" and isinstance(value, CashflowFrequency):
            setattr(cashflow, field, value.value)
        else:
            setattr(cashflow, field, value)

    db.add(cashflow)
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="cashflow.updated",
        entity_type="cashflow",
        entity_id=cashflow.id,
        summary=f"Updated scheduled cashflow '{cashflow.title}' (${cashflow.amount:.2f})",
    )
    db.commit()
    db.refresh(cashflow)
    return ScheduledCashflowResponse.model_validate(cashflow)


@router.delete("/{cashflow_id}", response_model=MessageResponse)
def delete_scheduled_cashflow(
    cashflow_id: int,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Delete a scheduled cashflow (historical ledger entries remain with scheduled_id=NULL)."""
    cashflow = _get_owned_cashflow_or_404(db, cashflow_id, get_workspace_owner_id(current_user))
    deleted_id = cashflow.id
    deleted_title = cashflow.title
    db.delete(cashflow)
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="cashflow.deleted",
        entity_type="cashflow",
        entity_id=deleted_id,
        summary=f"Deleted scheduled cashflow '{deleted_title}'",
    )
    db.commit()
    return MessageResponse(detail="Scheduled cashflow deleted")


# ---------------------------------------------------------------------------
# Post / Execute Now
# ---------------------------------------------------------------------------


@router.post("/{cashflow_id}/execute", response_model=CashflowExecuteResponse)
def execute_scheduled_cashflow(
    cashflow_id: int,
    payload: CashflowExecuteRequest | None = Body(default=None),
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> CashflowExecuteResponse:
    """Atomically post a scheduled cashflow to the ledger, update balances, and advance next_date."""
    cashflow = _get_owned_cashflow_or_404(db, cashflow_id, get_workspace_owner_id(current_user))
    if not cashflow.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot execute an inactive scheduled cashflow",
        )

    overrides = payload.model_dump(exclude_unset=True) if payload is not None else {}

    posted_date = (
        overrides["posted_date"]
        if overrides.get("posted_date") is not None
        else date.today()
    )
    effective_amount = (
        to_money(overrides["amount"])
        if overrides.get("amount") is not None
        else to_money(cashflow.amount)
    )
    effective_title = (
        overrides["title"]
        if overrides.get("title") is not None
        else cashflow.title
    )
    effective_asset_id = (
        overrides["asset_account_id"]
        if overrides.get("asset_account_id") is not None
        else cashflow.asset_account_id
    )

    effective_to_asset_id = cashflow.to_asset_account_id
    effective_linked_debt_id = cashflow.linked_debt_id

    if "to_asset_account_id" in overrides:
        effective_to_asset_id = overrides["to_asset_account_id"]
        if (
            effective_to_asset_id is not None
            and "linked_debt_id" not in overrides
            and cashflow.flow_type == CashflowType.transfer.value
        ):
            effective_linked_debt_id = None

    if "linked_debt_id" in overrides:
        effective_linked_debt_id = overrides["linked_debt_id"]
        if (
            effective_linked_debt_id is not None
            and "to_asset_account_id" not in overrides
            and cashflow.flow_type == CashflowType.transfer.value
        ):
            effective_to_asset_id = None

    try:
        validate_cashflow_targets(
            cashflow.flow_type,
            effective_asset_id,
            effective_to_asset_id,
            effective_linked_debt_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    asset = _get_owned_asset_or_404(db, effective_asset_id, get_workspace_owner_id(current_user))
    dest_asset: AssetAccount | None = (
        _get_owned_asset_or_404(db, effective_to_asset_id, get_workspace_owner_id(current_user))
        if effective_to_asset_id is not None
        else None
    )
    linked_debt: DebtAccount | None = None
    if effective_linked_debt_id is not None:
        if cashflow.flow_type in (CashflowType.transfer.value, CashflowType.debit.value):
            linked_debt = _get_owned_debt_or_404(db, effective_linked_debt_id, get_workspace_owner_id(current_user))

    raw_principal = overrides.get("principal_amount")
    raw_interest = overrides.get("interest_amount")
    raw_escrow = overrides.get("escrow_amount")
    has_breakdown = (
        raw_principal is not None or raw_interest is not None or raw_escrow is not None
    )
    resolved_principal = None
    resolved_interest = None
    resolved_escrow = None
    if has_breakdown:
        if linked_debt is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Payment breakdown (principal, interest, escrow) is only valid when linked to a debt account",
            )
        try:
            _, resolved_principal, resolved_interest, resolved_escrow = (
                normalize_payment_breakdown(
                    effective_amount,
                    to_money(raw_principal) if raw_principal is not None else None,
                    to_money(raw_interest) if raw_interest is not None else None,
                    to_money(raw_escrow) if raw_escrow is not None else None,
                    require_amount_if_no_breakdown=True,
                )
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

    try:
        debt_payment = apply_ledger_effect(
            db,
            user_id=get_workspace_owner_id(current_user),
            flow_type=cashflow.flow_type,
            amount=effective_amount,
            posted_date=posted_date,
            title=effective_title,
            source_asset=asset,
            dest_asset=dest_asset,
            linked_debt=linked_debt,
            note_prefix="Posted from scheduled cashflow",
            principal_amount=resolved_principal,
            interest_amount=resolved_interest,
            escrow_amount=resolved_escrow,
        )

        ledger_entry = CashflowLedger(
            user_id=get_workspace_owner_id(current_user),
            asset_account_id=asset.id,
            to_asset_account_id=dest_asset.id if dest_asset is not None else None,
            linked_debt_id=linked_debt.id if linked_debt is not None else None,
            linked_payment_id=debt_payment.id if debt_payment is not None else None,
            scheduled_id=cashflow.id,
            title=effective_title,
            flow_type=cashflow.flow_type,
            amount=effective_amount,
            posted_date=posted_date,
            is_recurring=cashflow.frequency != CashflowFrequency.one_time.value,
            is_reversed=False,
            reversed_entry_id=None,
        )
        db.add(ledger_entry)

        advance_scheduled_cashflow_in_place(cashflow)
        db.add(cashflow)
        db.flush()
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="cashflow.executed",
            entity_type="cashflow",
            entity_id=cashflow.id,
            summary=f"Executed scheduled {cashflow.flow_type} '{effective_title}' (${effective_amount:.2f})",
        )

        db.commit()
        db.refresh(ledger_entry)
        db.refresh(cashflow)
        db.refresh(asset)
        if dest_asset is not None:
            db.refresh(dest_asset)
        if debt_payment is not None:
            db.refresh(debt_payment)
        if linked_debt is not None:
            db.refresh(linked_debt)
    except Exception:
        db.rollback()
        raise

    linked_debt_last_tx = (
        get_last_transaction_dates_by_debt(db, get_workspace_owner_id(current_user), [linked_debt.id]).get(
            linked_debt.id
        )
        if linked_debt is not None
        else None
    )

    return CashflowExecuteResponse(
        ledger_entry=CashflowLedgerResponse.model_validate(ledger_entry),
        scheduled_cashflow=ScheduledCashflowResponse.model_validate(cashflow),
        asset_account=AssetAccountResponse.model_validate(asset),
        destination_asset_account=(
            AssetAccountResponse.model_validate(dest_asset) if dest_asset else None
        ),
        debt_payment=DebtPaymentResponse.model_validate(debt_payment) if debt_payment else None,
        debt_account=(
            DebtAccountResponse.model_validate(linked_debt).model_copy(
                update={"last_transaction_date": linked_debt_last_tx}
            )
            if linked_debt
            else None
        ),
    )
