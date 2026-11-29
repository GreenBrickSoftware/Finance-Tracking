from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    ScheduledCashflow,
    User,
    utcnow,
)
from app.schemas.cashflow import (
    AssetAccountResponse,
    CashflowExecuteRequest,
    CashflowExecuteResponse,
    CashflowLedgerCreate,
    CashflowLedgerResponse,
    ScheduledCashflowCreate,
    ScheduledCashflowResponse,
    ScheduledCashflowUpdate,
    validate_cashflow_targets,
)
from app.schemas.common import CashflowFrequency, CashflowType, MessageResponse, quantize_money
from app.schemas.debt import DebtAccountResponse, DebtPaymentResponse
from app.services.debt_service import apply_debt_payment, to_money
from app.services.forecast_engine import advance_scheduled_cashflow_in_place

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
            detail="Asset account not found",
        )
    return asset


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
            detail="Linked debt account not found",
        )
    return debt


def _get_owned_cashflow_or_404(db: Session, cashflow_id: int, user_id: int) -> ScheduledCashflow:
    cashflow = db.scalar(
        select(ScheduledCashflow).where(
            ScheduledCashflow.id == cashflow_id,
            ScheduledCashflow.user_id == user_id,
        )
    )
    if cashflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled cashflow not found",
        )
    return cashflow


# ---------------------------------------------------------------------------
# Cashflow Ledger (declared before /{cashflow_id} to avoid path shadowing)
# ---------------------------------------------------------------------------


@router.get("/ledger", response_model=list[CashflowLedgerResponse])
def list_cashflow_ledger(
    asset_account_id: int | None = Query(default=None),
    flow_type: CashflowType | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CashflowLedgerResponse]:
    """List posted cashflow ledger entries owned by the authenticated user."""
    stmt = select(CashflowLedger).where(CashflowLedger.user_id == current_user.id)
    if asset_account_id is not None:
        stmt = stmt.where(
            or_(
                CashflowLedger.asset_account_id == asset_account_id,
                CashflowLedger.to_asset_account_id == asset_account_id,
            )
        )
    if flow_type is not None:
        stmt = stmt.where(CashflowLedger.flow_type == flow_type.value)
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
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CashflowLedgerResponse:
    """Manually post a ledger entry (deposit, debit, or transfer) and atomically update balances."""
    asset = _get_owned_asset_or_404(db, payload.asset_account_id, current_user.id)
    dest_asset = (
        _get_owned_asset_or_404(db, payload.to_asset_account_id, current_user.id)
        if payload.to_asset_account_id is not None
        else None
    )
    linked_debt = (
        _get_owned_debt_or_404(db, payload.linked_debt_id, current_user.id)
        if payload.linked_debt_id is not None
        else None
    )
    if payload.scheduled_id is not None:
        _get_owned_cashflow_or_404(db, payload.scheduled_id, current_user.id)

    amt = to_money(payload.amount)
    current_bal = to_money(asset.balance)
    if payload.flow_type == CashflowType.deposit:
        asset.balance = quantize_money(current_bal + amt)
    else:
        asset.balance = quantize_money(current_bal - amt)
    asset.updated_at = utcnow()

    entry = CashflowLedger(
        user_id=current_user.id,
        asset_account_id=asset.id,
        to_asset_account_id=dest_asset.id if dest_asset is not None else None,
        linked_debt_id=linked_debt.id if linked_debt is not None else None,
        scheduled_id=payload.scheduled_id,
        title=payload.title,
        flow_type=payload.flow_type.value,
        amount=amt,
        posted_date=payload.posted_date,
    )
    try:
        db.add(asset)
        if dest_asset is not None and payload.flow_type == CashflowType.transfer:
            dest_bal = to_money(dest_asset.balance)
            dest_asset.balance = quantize_money(dest_bal + amt)
            dest_asset.updated_at = utcnow()
            db.add(dest_asset)
        if linked_debt is not None and payload.flow_type in (
            CashflowType.debit,
            CashflowType.transfer,
        ):
            apply_debt_payment(
                db,
                linked_debt,
                user_id=current_user.id,
                amount=amt,
                payment_date=payload.posted_date,
                note=f"Posted from ledger: {payload.title}",
            )
        db.add(entry)
        db.commit()
        db.refresh(entry)
    except Exception:
        db.rollback()
        raise
    return CashflowLedgerResponse.model_validate(entry)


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
    stmt = select(ScheduledCashflow).where(ScheduledCashflow.user_id == current_user.id)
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
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScheduledCashflowResponse:
    """Create a manual scheduled deposit, debit, or transfer cashflow."""
    _get_owned_asset_or_404(db, payload.asset_account_id, current_user.id)
    if payload.to_asset_account_id is not None:
        _get_owned_asset_or_404(db, payload.to_asset_account_id, current_user.id)
    if payload.linked_debt_id is not None:
        _get_owned_debt_or_404(db, payload.linked_debt_id, current_user.id)

    cashflow = ScheduledCashflow(
        user_id=current_user.id,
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
    cashflow = _get_owned_cashflow_or_404(db, cashflow_id, current_user.id)
    return ScheduledCashflowResponse.model_validate(cashflow)


@router.patch("/{cashflow_id}", response_model=ScheduledCashflowResponse)
@router.put("/{cashflow_id}", response_model=ScheduledCashflowResponse)
def update_scheduled_cashflow(
    cashflow_id: int,
    payload: ScheduledCashflowUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScheduledCashflowResponse:
    """Update a scheduled cashflow owned by the authenticated user."""
    cashflow = _get_owned_cashflow_or_404(db, cashflow_id, current_user.id)
    updates = payload.model_dump(exclude_unset=True)

    for field in _NON_NULLABLE_CASHFLOW_FIELDS:
        if field in updates and updates[field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Field '{field}' cannot be null",
            )

    if "asset_account_id" in updates:
        _get_owned_asset_or_404(db, updates["asset_account_id"], current_user.id)
    if "to_asset_account_id" in updates and updates["to_asset_account_id"] is not None:
        _get_owned_asset_or_404(db, updates["to_asset_account_id"], current_user.id)
    if "linked_debt_id" in updates and updates["linked_debt_id"] is not None:
        _get_owned_debt_or_404(db, updates["linked_debt_id"], current_user.id)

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
    db.commit()
    db.refresh(cashflow)
    return ScheduledCashflowResponse.model_validate(cashflow)


@router.delete("/{cashflow_id}", response_model=MessageResponse)
def delete_scheduled_cashflow(
    cashflow_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Delete a scheduled cashflow (historical ledger entries remain with scheduled_id=NULL)."""
    cashflow = _get_owned_cashflow_or_404(db, cashflow_id, current_user.id)
    db.delete(cashflow)
    db.commit()
    return MessageResponse(detail="Scheduled cashflow deleted")


# ---------------------------------------------------------------------------
# Post / Execute Now
# ---------------------------------------------------------------------------


@router.post("/{cashflow_id}/execute", response_model=CashflowExecuteResponse)
def execute_scheduled_cashflow(
    cashflow_id: int,
    payload: CashflowExecuteRequest | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CashflowExecuteResponse:
    """Atomically post a scheduled cashflow to the ledger, update balances, and advance next_date."""
    cashflow = _get_owned_cashflow_or_404(db, cashflow_id, current_user.id)
    if not cashflow.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot execute an inactive scheduled cashflow",
        )

    asset = _get_owned_asset_or_404(db, cashflow.asset_account_id, current_user.id)
    dest_asset: AssetAccount | None = None
    linked_debt: DebtAccount | None = None

    if cashflow.flow_type == CashflowType.transfer.value:
        if cashflow.to_asset_account_id is None and cashflow.linked_debt_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot execute transfer without a valid destination account or linked debt",
            )
        if cashflow.to_asset_account_id is not None:
            if cashflow.to_asset_account_id == cashflow.asset_account_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Transfer destination account must differ from source account",
                )
            dest_asset = _get_owned_asset_or_404(
                db, cashflow.to_asset_account_id, current_user.id
            )
        if cashflow.linked_debt_id is not None:
            linked_debt = _get_owned_debt_or_404(db, cashflow.linked_debt_id, current_user.id)
    elif (
        cashflow.linked_debt_id is not None
        and cashflow.flow_type == CashflowType.debit.value
    ):
        linked_debt = db.scalar(
            select(DebtAccount).where(
                DebtAccount.id == cashflow.linked_debt_id,
                DebtAccount.user_id == current_user.id,
            )
        )

    posted_date = payload.posted_date if payload and payload.posted_date else date.today()
    effective_amount = (
        to_money(payload.amount)
        if payload and payload.amount is not None
        else to_money(cashflow.amount)
    )

    try:
        current_balance = to_money(asset.balance)
        if cashflow.flow_type == CashflowType.deposit.value:
            asset.balance = quantize_money(current_balance + effective_amount)
        else:
            asset.balance = quantize_money(current_balance - effective_amount)
        asset.updated_at = utcnow()
        db.add(asset)

        if dest_asset is not None:
            dest_balance = to_money(dest_asset.balance)
            dest_asset.balance = quantize_money(dest_balance + effective_amount)
            dest_asset.updated_at = utcnow()
            db.add(dest_asset)

        ledger_entry = CashflowLedger(
            user_id=current_user.id,
            asset_account_id=asset.id,
            to_asset_account_id=dest_asset.id if dest_asset is not None else None,
            linked_debt_id=linked_debt.id if linked_debt is not None else None,
            scheduled_id=cashflow.id,
            title=cashflow.title,
            flow_type=cashflow.flow_type,
            amount=effective_amount,
            posted_date=posted_date,
        )
        db.add(ledger_entry)

        debt_payment = None
        if linked_debt is not None and cashflow.flow_type in (
            CashflowType.debit.value,
            CashflowType.transfer.value,
        ):
            note_prefix = (
                f"Transfer from {asset.name}"
                if cashflow.flow_type == CashflowType.transfer.value
                else "Posted from scheduled cashflow"
            )
            debt_payment = apply_debt_payment(
                db,
                linked_debt,
                user_id=current_user.id,
                amount=effective_amount,
                payment_date=posted_date,
                note=f"{note_prefix}: {cashflow.title}",
            )

        advance_scheduled_cashflow_in_place(cashflow)
        db.add(cashflow)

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

    return CashflowExecuteResponse(
        ledger_entry=CashflowLedgerResponse.model_validate(ledger_entry),
        scheduled_cashflow=ScheduledCashflowResponse.model_validate(cashflow),
        asset_account=AssetAccountResponse.model_validate(asset),
        destination_asset_account=(
            AssetAccountResponse.model_validate(dest_asset) if dest_asset else None
        ),
        debt_payment=DebtPaymentResponse.model_validate(debt_payment) if debt_payment else None,
        debt_account=DebtAccountResponse.model_validate(linked_debt) if linked_debt else None,
    )
