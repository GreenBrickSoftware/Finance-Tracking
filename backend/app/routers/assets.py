from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import AssetAccount, User, utcnow
from app.schemas.cashflow import (
    AssetAccountCreate,
    AssetAccountResponse,
    AssetAccountUpdate,
    AssetBalanceUpdate,
    validate_asset_subtype,
)
from app.schemas.common import AssetAccountType, AssetSubtype, MessageResponse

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
