from datetime import date
from decimal import Decimal
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_workspace_owner_id, require_writer
from app.database import get_db, lock_for_update
from app.models import AssetAccount, CashflowLedger, User, utcnow
from app.schemas.cashflow import (
    AssetAccountCreate,
    AssetAccountResponse,
    AssetAccountUpdate,
    AssetBalanceUpdate,
    BankAccountTransactionCreate,
    BankAccountTransactionCreateResponse,
    BankAccountTransactionListResponse,
    BankAccountTransactionResponse,
    BankTransactionImportRequest,
    BankTransactionImportResponse,
    validate_asset_subtype,
)
from app.schemas.common import (
    AssetAccountType,
    AssetSubtype,
    BankTransactionType,
    CashflowType,
    MessageResponse,
    quantize_money,
)
from app.services.audit_service import record_audit
from app.services.debt_service import to_money
from app.services.ledger_service import (
    apply_ledger_effect,
    compute_account_balance_history,
    compute_account_running_balances,
    derive_account_transaction_direction,
    ledger_entry_to_bank_transaction,
    load_account_ledger_entries_desc,
)

router = APIRouter(prefix="/api/assets", tags=["assets"])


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


@router.get("", response_model=list[AssetAccountResponse])
def list_assets(
    account_type: AssetAccountType | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AssetAccountResponse]:
    """List all asset accounts owned by the authenticated user."""
    stmt = select(AssetAccount).where(AssetAccount.user_id == get_workspace_owner_id(current_user))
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
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> AssetAccountResponse:
    """Create a manual-entry checking, savings, investment, annuity, or property account."""
    asset = AssetAccount(
        user_id=get_workspace_owner_id(current_user),
        name=payload.name,
        account_type=payload.account_type.value,
        subtype=payload.subtype.value if payload.subtype is not None else None,
        account_last4=payload.account_last4,
        notes=payload.notes,
        balance=payload.balance,
        updated_at=utcnow(),
    )
    db.add(asset)
    db.flush()
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="asset.created",
        entity_type="asset",
        entity_id=asset.id,
        summary=f"Created {asset.account_type} asset '{asset.name}' (${asset.balance:.2f})",
    )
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
    asset = _get_owned_asset_or_404(db, asset_id, get_workspace_owner_id(current_user))
    return AssetAccountResponse.model_validate(asset)


@router.patch("/{asset_id}", response_model=AssetAccountResponse)
@router.put("/{asset_id}", response_model=AssetAccountResponse)
def update_asset(
    asset_id: int,
    payload: AssetAccountUpdate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> AssetAccountResponse:
    """Update an asset account owned by the authenticated user."""
    asset = _get_owned_asset_or_404(db, asset_id, get_workspace_owner_id(current_user))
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
    changed_fields = ", ".join(sorted(updates.keys())) if updates else "no fields"
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="asset.updated",
        entity_type="asset",
        entity_id=asset.id,
        summary=f"Updated asset '{asset.name}' ({changed_fields})",
    )
    db.commit()
    db.refresh(asset)
    return AssetAccountResponse.model_validate(asset)


@router.patch("/{asset_id}/balance", response_model=AssetAccountResponse)
def update_asset_balance(
    asset_id: int,
    payload: AssetBalanceUpdate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> AssetAccountResponse:
    """Inline manual balance update for an asset account."""
    asset = _get_owned_asset_or_404(db, asset_id, get_workspace_owner_id(current_user))
    asset.balance = payload.balance
    asset.updated_at = utcnow()
    db.add(asset)
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="asset.updated",
        entity_type="asset",
        entity_id=asset.id,
        summary=f"Updated balance for '{asset.name}' to ${asset.balance:.2f}",
    )
    db.commit()
    db.refresh(asset)
    return AssetAccountResponse.model_validate(asset)


@router.delete("/{asset_id}", response_model=MessageResponse)
def delete_asset(
    asset_id: int,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Delete an asset account and cascade-delete its scheduled cashflows and ledger entries."""
    owner_id = get_workspace_owner_id(current_user)
    owner = db.scalar(lock_for_update(select(User).where(User.id == owner_id), db))
    asset = _get_owned_asset_or_404(db, asset_id, owner_id)
    deleted_id = asset.id
    deleted_name = asset.name
    db.delete(asset)

    if owner is not None and owner.default_forecast_asset_ids_json is not None:
        try:
            parsed = json.loads(owner.default_forecast_asset_ids_json)
        except (TypeError, ValueError):
            parsed = None

        if isinstance(parsed, list):
            remaining: list[int] = []
            seen: set[int] = set()
            for item in parsed:
                if (
                    isinstance(item, int)
                    and not isinstance(item, bool)
                    and item > 0
                    and item != deleted_id
                    and item not in seen
                ):
                    seen.add(item)
                    remaining.append(item)
            owner.default_forecast_asset_ids_json = (
                json.dumps(remaining) if remaining else None
            )
        else:
            owner.default_forecast_asset_ids_json = None
        db.add(owner)

    record_audit(
        db,
        workspace_owner_id=owner_id,
        actor_user=current_user,
        action="asset.deleted",
        entity_type="asset",
        entity_id=deleted_id,
        summary=f"Deleted asset '{deleted_name}'",
    )
    db.commit()
    return MessageResponse(detail="Asset account deleted")


@router.get("/{asset_id}/transactions", response_model=BankAccountTransactionListResponse)
def list_asset_transactions(
    asset_id: int,
    transaction_type: BankTransactionType | None = Query(default=None),
    is_recurring: bool | None = Query(default=None),
    sort: Literal["newest", "oldest"] = Query(default="newest"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BankAccountTransactionListResponse:
    """List transaction history for a specific bank/asset account with running and starting balances."""
    asset = _get_owned_asset_or_404(db, asset_id, get_workspace_owner_id(current_user))

    all_entries = load_account_ledger_entries_desc(db, get_workspace_owner_id(current_user), asset_id)
    running_by_id, starting_balance = compute_account_balance_history(
        all_entries, asset_id, asset.balance
    )

    filtered: list[CashflowLedger] = []
    for entry in all_entries:
        if is_recurring is not None and bool(entry.is_recurring) != is_recurring:
            continue
        if transaction_type is not None:
            tx_type, _ = derive_account_transaction_direction(entry, asset_id)
            if tx_type != transaction_type:
                continue
        filtered.append(entry)

    if sort == "oldest":
        filtered.reverse()

    page = filtered[offset : offset + limit]
    return BankAccountTransactionListResponse(
        asset_account_id=asset.id,
        current_balance=to_money(asset.balance),
        starting_balance=starting_balance,
        total_count=len(filtered),
        transactions=[
            ledger_entry_to_bank_transaction(
                entry,
                asset_id,
                running_balance=running_by_id[entry.id],
            )
            for entry in page
        ],
    )


@router.post(
    "/{asset_id}/transactions",
    response_model=BankAccountTransactionCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_asset_transaction(
    asset_id: int,
    payload: BankAccountTransactionCreate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> BankAccountTransactionCreateResponse:
    """Record a non-recurring debit or credit on a bank/asset account and atomically update its balance."""
    asset = _get_owned_asset_or_404(db, asset_id, get_workspace_owner_id(current_user))

    flow_type = (
        CashflowType.deposit.value
        if payload.transaction_type == BankTransactionType.credit
        else CashflowType.debit.value
    )
    amt = to_money(payload.amount)

    try:
        apply_ledger_effect(
            db,
            user_id=get_workspace_owner_id(current_user),
            flow_type=flow_type,
            amount=amt,
            posted_date=payload.posted_date,
            title=payload.description,
            source_asset=asset,
        )
        entry = CashflowLedger(
            user_id=get_workspace_owner_id(current_user),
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
        db.flush()
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="transaction.created",
            entity_type="ledger",
            entity_id=entry.id,
            summary=f"Recorded {payload.transaction_type.value} of ${amt:.2f} on '{asset.name}': {payload.description}",
        )
        db.commit()
        db.refresh(entry)
        db.refresh(asset)
    except Exception:
        db.rollback()
        raise

    all_entries = load_account_ledger_entries_desc(db, get_workspace_owner_id(current_user), asset.id)
    running_by_id = compute_account_running_balances(all_entries, asset.id, asset.balance)

    return BankAccountTransactionCreateResponse(
        transaction=ledger_entry_to_bank_transaction(
            entry,
            asset.id,
            running_balance=running_by_id[entry.id],
        ),
        asset_account=AssetAccountResponse.model_validate(asset),
    )


@router.post(
    "/{asset_id}/transactions/import",
    response_model=BankTransactionImportResponse,
)
def import_asset_transactions(
    asset_id: int,
    payload: BankTransactionImportRequest,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> BankTransactionImportResponse:
    """Batch-import manual/CSV bank register transactions into an asset account."""
    workspace_owner_id = get_workspace_owner_id(current_user)
    asset = _get_owned_asset_or_404(db, asset_id, workspace_owner_id)

    seen_keys: set[tuple[date, Decimal, str, str]] = set()
    if any(item.skip_if_duplicate for item in payload.transactions):
        import_dates = {item.posted_date for item in payload.transactions}
        existing_rows = db.execute(
            select(
                CashflowLedger.posted_date,
                CashflowLedger.amount,
                CashflowLedger.flow_type,
                CashflowLedger.title,
            ).where(
                CashflowLedger.user_id == workspace_owner_id,
                CashflowLedger.asset_account_id == asset.id,
                CashflowLedger.is_reversed.is_(False),
                CashflowLedger.posted_date.in_(import_dates),
                CashflowLedger.flow_type.in_(
                    (CashflowType.deposit.value, CashflowType.debit.value)
                ),
            )
        ).all()
        seen_keys = {
            (
                row.posted_date,
                to_money(row.amount),
                row.flow_type,
                row.title.strip().lower(),
            )
            for row in existing_rows
        }

    imported_count = 0
    skipped_duplicate_count = 0
    raw_net_delta = Decimal("0.00")

    try:
        for item in payload.transactions:
            flow_type = (
                CashflowType.deposit.value
                if item.transaction_type == BankTransactionType.credit
                else CashflowType.debit.value
            )
            amt = to_money(item.amount)
            dedup_key = (item.posted_date, amt, flow_type, item.title.lower())

            if item.skip_if_duplicate and dedup_key in seen_keys:
                skipped_duplicate_count += 1
                continue

            seen_keys.add(dedup_key)
            entry = CashflowLedger(
                user_id=workspace_owner_id,
                asset_account_id=asset.id,
                to_asset_account_id=None,
                linked_debt_id=None,
                linked_payment_id=None,
                scheduled_id=None,
                title=item.title,
                flow_type=flow_type,
                amount=amt,
                posted_date=item.posted_date,
                is_recurring=False,
                is_reversed=False,
                reversed_entry_id=None,
            )
            db.add(entry)
            imported_count += 1
            if flow_type == CashflowType.deposit.value:
                raw_net_delta += amt
            else:
                raw_net_delta -= amt

        net_balance_change = (
            quantize_money(raw_net_delta)
            if payload.apply_to_balance
            else Decimal("0.00")
        )

        if payload.apply_to_balance and imported_count > 0:
            asset.balance = quantize_money(to_money(asset.balance) + net_balance_change)
            asset.updated_at = utcnow()
            db.add(asset)

        record_audit(
            db,
            workspace_owner_id=workspace_owner_id,
            actor_user=current_user,
            action="transaction.created",
            entity_type="asset",
            entity_id=asset.id,
            summary=(
                f"Imported {imported_count} register transaction(s) into '{asset.name}' "
                f"({skipped_duplicate_count} duplicates skipped)"
            ),
        )
        db.commit()
        db.refresh(asset)
    except Exception:
        db.rollback()
        raise

    return BankTransactionImportResponse(
        imported_count=imported_count,
        skipped_duplicate_count=skipped_duplicate_count,
        net_balance_change=net_balance_change,
        account=AssetAccountResponse.model_validate(asset),
    )
