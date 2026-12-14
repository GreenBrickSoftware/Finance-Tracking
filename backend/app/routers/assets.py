from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import AssetAccount, CashflowLedger, User, utcnow
from app.schemas.cashflow import (
    AssetAccountCreate,
    AssetAccountResponse,
    AssetAccountUpdate,
    AssetBalanceUpdate,
    BankAccountTransactionCreate,
    BankAccountTransactionCreateResponse,
    BankAccountTransactionResponse,
    validate_asset_subtype,
)
from app.schemas.common import (
    AssetAccountType,
    AssetSubtype,
    BankTransactionType,
    CashflowType,
    MessageResponse,
)
from app.services.debt_service import to_money
from app.services.ledger_service import (
    apply_ledger_effect,
    ledger_entry_to_bank_transaction,
)

router = APIRouter(prefix="/api/assets", tags=["assets"])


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


@router.get("", response_model=list[AssetAccountResponse])
def list_assets(
    account_type: AssetAccountType | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AssetAccountResponse]:
    """List all asset accounts owned by the authenticated user."""
    stmt = select(AssetAccount).where(AssetAccount.user_id == current_user.id)
    if account_type is not None:
        stmt = stmt.where(AssetAccount.account_type == account_type.value)
    stmt = stmt.order_by(AssetAccount.id.asc())

    assets = list(db.scalars(stmt))
    return [AssetAccountResponse.model_validate(a) for a in assets]


@router.post(
    "",
    response_model=AssetAccountResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_asset(
    payload: AssetAccountCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AssetAccountResponse:
    """Create a manual-entry checking, savings, investment, or property account."""
    asset = AssetAccount(
        user_id=current_user.id,
        name=payload.name,
        account_type=payload.account_type.value,
        subtype=payload.subtype.value if payload.subtype is not None else None,
        account_last4=payload.account_last4,
        notes=payload.notes,
        balance=payload.balance,
        updated_at=utcnow(),
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return AssetAccountResponse.model_validate(asset)


@router.get("/{asset_id}", response_model=AssetAccountResponse)
def get_asset(
    asset_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AssetAccountResponse:
    """Fetch a single asset account owned by the authenticated user."""
    asset = _get_owned_asset_or_404(db, asset_id, current_user.id)
    return AssetAccountResponse.model_validate(asset)


@router.patch("/{asset_id}", response_model=AssetAccountResponse)
@router.put("/{asset_id}", response_model=AssetAccountResponse)
def update_asset(
    asset_id: int,
    payload: AssetAccountUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AssetAccountResponse:
    """Update an asset account owned by the authenticated user."""
    asset = _get_owned_asset_or_404(db, asset_id, current_user.id)
    updates = payload.model_dump(exclude_unset=True)

    for non_null_field in ("name", "account_type", "balance"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Field '{non_null_field}' cannot be null",
            )

    new_type = updates.get("account_type", asset.account_type)
    new_type_str = new_type.value if isinstance(new_type, AssetAccountType) else str(new_type)

    if "subtype" in updates:
        raw_subtype = updates["subtype"]
        new_subtype_str = (
            raw_subtype.value if isinstance(raw_subtype, AssetSubtype) else raw_subtype
        )
        try:
            validate_asset_subtype(new_type_str, new_subtype_str)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        asset.subtype = new_subtype_str
    elif asset.subtype is not None:
        # Auto-clear incompatible subtype when changing account_type.
        try:
            validate_asset_subtype(new_type_str, asset.subtype)
        except ValueError:
            asset.subtype = None

    if "name" in updates:
        asset.name = updates["name"]
    if "account_type" in updates:
        asset.account_type = new_type_str
    if "account_last4" in updates:
        asset.account_last4 = updates["account_last4"]
    if "notes" in updates:
        asset.notes = updates["notes"]
    if "balance" in updates:
        asset.balance = updates["balance"]

    asset.updated_at = utcnow()
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return AssetAccountResponse.model_validate(asset)


@router.patch("/{asset_id}/balance", response_model=AssetAccountResponse)
def update_asset_balance(
    asset_id: int,
    payload: AssetBalanceUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AssetAccountResponse:
    """Inline manual balance update for an asset account."""
    asset = _get_owned_asset_or_404(db, asset_id, current_user.id)
    asset.balance = payload.balance
    asset.updated_at = utcnow()
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return AssetAccountResponse.model_validate(asset)


@router.delete("/{asset_id}", response_model=MessageResponse)
def delete_asset(
    asset_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Delete an asset account and cascade-delete its scheduled cashflows and ledger entries."""
    asset = _get_owned_asset_or_404(db, asset_id, current_user.id)
    db.delete(asset)
    db.commit()
    return MessageResponse(detail="Asset account deleted")


@router.get("/{asset_id}/transactions", response_model=list[BankAccountTransactionResponse])
def list_asset_transactions(
    asset_id: int,
    transaction_type: BankTransactionType | None = Query(default=None),
    is_recurring: bool | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[BankAccountTransactionResponse]:
    """List transaction history for a specific bank/asset account in reverse-chronological order."""
    _get_owned_asset_or_404(db, asset_id, current_user.id)

    stmt = select(CashflowLedger).where(
        CashflowLedger.user_id == current_user.id,
        or_(
            CashflowLedger.asset_account_id == asset_id,
            CashflowLedger.to_asset_account_id == asset_id,
        ),
    )

    if is_recurring is not None:
        stmt = stmt.where(CashflowLedger.is_recurring == is_recurring)

    if transaction_type == BankTransactionType.credit:
        stmt = stmt.where(
            or_(
                and_(
                    CashflowLedger.asset_account_id == asset_id,
                    CashflowLedger.flow_type == CashflowType.deposit.value,
                ),
                and_(
                    CashflowLedger.to_asset_account_id == asset_id,
                    CashflowLedger.flow_type == CashflowType.transfer.value,
                ),
            )
        )
    elif transaction_type == BankTransactionType.debit:
        stmt = stmt.where(
            and_(
                CashflowLedger.asset_account_id == asset_id,
                CashflowLedger.flow_type.in_(
                    (CashflowType.debit.value, CashflowType.transfer.value)
                ),
            )
        )

    stmt = stmt.order_by(CashflowLedger.posted_date.desc(), CashflowLedger.id.desc())
    stmt = stmt.offset(offset).limit(limit)

    entries = list(db.scalars(stmt))
    return [ledger_entry_to_bank_transaction(entry, asset_id) for entry in entries]


@router.post(
    "/{asset_id}/transactions",
    response_model=BankAccountTransactionCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_asset_transaction(
    asset_id: int,
    payload: BankAccountTransactionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BankAccountTransactionCreateResponse:
    """Record a non-recurring debit or credit on a bank/asset account and atomically update its balance."""
    asset = _get_owned_asset_or_404(db, asset_id, current_user.id)

    flow_type = (
        CashflowType.deposit.value
        if payload.transaction_type == BankTransactionType.credit
        else CashflowType.debit.value
    )
    amt = to_money(payload.amount)

    try:
        apply_ledger_effect(
            db,
            user_id=current_user.id,
            flow_type=flow_type,
            amount=amt,
            posted_date=payload.posted_date,
            title=payload.description,
            source_asset=asset,
        )
        entry = CashflowLedger(
            user_id=current_user.id,
            asset_account_id=asset.id,
            to_asset_account_id=None,
            linked_debt_id=None,
            linked_payment_id=None,
            scheduled_id=None,
            title=payload.description,
            flow_type=flow_type,
            amount=amt,
            posted_date=payload.posted_date,
            is_recurring=False,
            is_reversed=False,
            reversed_entry_id=None,
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)
        db.refresh(asset)
    except Exception:
        db.rollback()
        raise

    return BankAccountTransactionCreateResponse(
        transaction=ledger_entry_to_bank_transaction(entry, asset.id),
        asset_account=AssetAccountResponse.model_validate(asset),
    )
