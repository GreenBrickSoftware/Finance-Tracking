import csv
from datetime import date, datetime, timezone
import io
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import (
    clear_session_cookie,
    create_access_token,
    get_client_ip,
    get_current_user,
    get_workspace_owner_id,
    hash_password,
    password_change_rate_limiter,
    require_owner,
    set_session_cookie,
    verify_password,
)
from app.config import Settings, get_settings
from app.database import get_db
from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    DebtPayment,
    EmailNotificationSettings,
    PayoffPlan,
    ScheduledCashflow,
    ScheduledDebtCharge,
    User,
)
from app.services.audit_service import record_audit
from app.services.backup_service import restore_user_backup
from app.services.notification_service import settings_model_to_summary
from app.services.payoff_engine import plan_model_to_response
from app.schemas import (
    BACKUP_SCHEMA_VERSION,
    AssetAccountResponse,
    BackupRestoreRequest,
    BackupRestoreResponse,
    CashflowLedgerResponse,
    DebtAccountResponse,
    DebtPaymentResponse,
    MessageResponse,
    PasswordChangeRequest,
    ScheduledCashflowResponse,
    ScheduledDebtChargeResponse,
    UserDataExport,
    UserResponse,
)

router = APIRouter(prefix="/api/users", tags=["users"])

EXPORT_CSV_COLUMNS = [
    "record_type",
    "id",
    "name_or_title",
    "category_or_type",
    "subtype",
    "account_last4",
    "amount_or_balance",
    "original_balance",
    "principal_amount",
    "interest_amount",
    "escrow_amount",
    "apr",
    "min_payment",
    "due_day",
    "credit_limit",
    "frequency",
    "date",
    "end_date",
    "asset_account_id",
    "to_asset_account_id",
    "debt_account_id",
    "scheduled_id",
    "is_active",
    "note",
    "timestamp",
]


@router.put("/password", response_model=MessageResponse)
def update_password(
    payload: PasswordChangeRequest,
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Update the authenticated user's password after verifying the current password."""
    pw_keys = (
        f"ip:{get_client_ip(request, settings)}",
        f"user:{current_user.id}",
    )
    password_change_rate_limiter.check(
        pw_keys,
        max_attempts=settings.PASSWORD_CHANGE_RATE_LIMIT_ATTEMPTS,
        window_seconds=settings.PASSWORD_CHANGE_RATE_LIMIT_WINDOW_SECONDS,
        detail="Too many failed password change attempts. Please try again later.",
    )

    if not verify_password(payload.current_password, current_user.password_hash):
        password_change_rate_limiter.record(
            pw_keys,
            window_seconds=settings.PASSWORD_CHANGE_RATE_LIMIT_WINDOW_SECONDS,
            max_keys=settings.LOGIN_RATE_LIMIT_MAX_KEYS,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )

    password_change_rate_limiter.clear(pw_keys)
    current_user.password_hash = hash_password(payload.new_password)
    current_user.token_version = int(current_user.token_version or 1) + 1
    db.add(current_user)
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="auth.password_changed",
        entity_type="user",
        entity_id=current_user.id,
        summary=f"Changed password for '{current_user.username}'",
    )
    db.commit()

    # Re-issue a fresh session cookie bound to the rotated token_version.
    token = create_access_token(
        current_user.id, settings, token_version=current_user.token_version
    )
    set_session_cookie(response, request, token, settings)
    return MessageResponse(detail="Password updated")


@router.get(
    "/export",
    responses={
        200: {
            "description": "Exported user financial data as JSON or CSV",
            "content": {
                "application/json": {},
                "text/csv": {},
            },
        }
    },
)
def export_user_data(
    format: Literal["json", "csv"] = Query(default="json"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Export all financial records owned by the authenticated user's workspace."""
    uid = get_workspace_owner_id(current_user)
    is_owner = current_user.role == "owner"

    debt_accounts = list(
        db.scalars(
            select(DebtAccount).where(DebtAccount.user_id == uid).order_by(DebtAccount.id)
        )
    )
    debt_payments = list(
        db.scalars(
            select(DebtPayment).where(DebtPayment.user_id == uid).order_by(DebtPayment.id)
        )
    )
    scheduled_debt_charges = list(
        db.scalars(
            select(ScheduledDebtCharge)
            .where(ScheduledDebtCharge.user_id == uid)
            .order_by(ScheduledDebtCharge.id)
        )
    )
    asset_accounts = list(
        db.scalars(
            select(AssetAccount).where(AssetAccount.user_id == uid).order_by(AssetAccount.id)
        )
    )
    scheduled_cashflows = list(
        db.scalars(
            select(ScheduledCashflow)
            .where(ScheduledCashflow.user_id == uid)
            .order_by(ScheduledCashflow.id)
        )
    )
    cashflow_ledger = list(
        db.scalars(
            select(CashflowLedger)
            .where(CashflowLedger.user_id == uid)
            .order_by(CashflowLedger.id)
        )
    )
    payoff_plans = list(
        db.scalars(
            select(PayoffPlan).where(PayoffPlan.user_id == uid).order_by(PayoffPlan.id)
        )
    )
    notification_settings = (
        db.scalar(
            select(EmailNotificationSettings).where(EmailNotificationSettings.user_id == uid)
        )
        if is_owner
        else None
    )

    record_audit(
        db,
        workspace_owner_id=uid,
        actor_user=current_user,
        action="backup.exported",
        entity_type="backup",
        summary=f"Exported workspace data ({format.upper()})",
    )
    db.commit()

    if format == "json":
        last_tx_by_debt: dict[int, date] = {}
        for p in debt_payments:
            prev_date = last_tx_by_debt.get(p.debt_account_id)
            if prev_date is None or p.payment_date > prev_date:
                last_tx_by_debt[p.debt_account_id] = p.payment_date

        export_payload = UserDataExport(
            schema_version=BACKUP_SCHEMA_VERSION,
            exported_at=datetime.now(timezone.utc),
            user=UserResponse.model_validate(current_user),
            debt_accounts=[
                DebtAccountResponse.model_validate(d).model_copy(
                    update={"last_transaction_date": last_tx_by_debt.get(d.id)}
                )
                for d in debt_accounts
            ],
            debt_payments=[DebtPaymentResponse.model_validate(p) for p in debt_payments],
            scheduled_debt_charges=[
                ScheduledDebtChargeResponse.model_validate(c) for c in scheduled_debt_charges
            ],
            asset_accounts=[AssetAccountResponse.model_validate(a) for a in asset_accounts],
            scheduled_cashflows=[
                ScheduledCashflowResponse.model_validate(s) for s in scheduled_cashflows
            ],
            cashflow_ledger=[
                CashflowLedgerResponse.model_validate(entry) for entry in cashflow_ledger
            ],
            payoff_plans=[plan_model_to_response(p) for p in payoff_plans],
            email_notification_settings=(
                settings_model_to_summary(current_user, notification_settings)
                if notification_settings is not None
                else None
            ),
        )
        return Response(
            content=export_payload.model_dump_json(indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="finance-export.json"'},
        )

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=EXPORT_CSV_COLUMNS)
    writer.writeheader()

    for debt in debt_accounts:
        writer.writerow(
            {
                "record_type": "debt_account",
                "id": debt.id,
                "name_or_title": debt.name,
                "category_or_type": debt.category,
                "subtype": "",
                "account_last4": debt.account_last4 or "",
                "amount_or_balance": f"{debt.balance:.2f}",
                "original_balance": (
                    f"{debt.original_balance:.2f}" if debt.original_balance is not None else ""
                ),
                "principal_amount": "",
                "interest_amount": "",
                "escrow_amount": "",
                "apr": f"{debt.apr:.3f}",
                "min_payment": f"{debt.min_payment:.2f}",
                "due_day": debt.due_day,
                "credit_limit": f"{debt.credit_limit:.2f}" if debt.credit_limit is not None else "",
                "frequency": "",
                "date": "",
                "end_date": "",
                "asset_account_id": "",
                "to_asset_account_id": "",
                "debt_account_id": debt.id,
                "scheduled_id": "",
                "is_active": str(debt.is_active).lower(),
                "note": debt.notes or "",
                "timestamp": debt.updated_at.isoformat(),
            }
        )

    for payment in debt_payments:
        writer.writerow(
            {
                "record_type": "debt_payment",
                "id": payment.id,
                "name_or_title": "",
                "category_or_type": payment.entry_type,
                "subtype": "",
                "account_last4": "",
                "amount_or_balance": f"{payment.amount:.2f}",
                "original_balance": "",
                "principal_amount": (
                    f"{payment.principal_amount:.2f}"
                    if payment.principal_amount is not None
                    else ""
                ),
                "interest_amount": (
                    f"{payment.interest_amount:.2f}"
                    if payment.interest_amount is not None
                    else ""
                ),
                "escrow_amount": (
                    f"{payment.escrow_amount:.2f}" if payment.escrow_amount is not None else ""
                ),
                "apr": "",
                "min_payment": "",
                "due_day": "",
                "credit_limit": "",
                "frequency": "",
                "date": payment.payment_date.isoformat(),
                "end_date": "",
                "asset_account_id": (
                    payment.source_asset_id if payment.source_asset_id is not None else ""
                ),
                "to_asset_account_id": "",
                "debt_account_id": payment.debt_account_id,
                "scheduled_id": "",
                "is_active": "",
                "note": payment.note or "",
                "timestamp": payment.created_at.isoformat(),
            }
        )

    for charge in scheduled_debt_charges:
        writer.writerow(
            {
                "record_type": "scheduled_debt_charge",
                "id": charge.id,
                "name_or_title": charge.title,
                "category_or_type": "estimated_charge",
                "subtype": "",
                "account_last4": "",
                "amount_or_balance": f"{charge.estimated_amount:.2f}",
                "original_balance": "",
                "principal_amount": "",
                "interest_amount": "",
                "escrow_amount": "",
                "apr": "",
                "min_payment": "",
                "due_day": "",
                "credit_limit": "",
                "frequency": charge.frequency,
                "date": charge.next_date.isoformat(),
                "end_date": charge.end_date.isoformat() if charge.end_date else "",
                "asset_account_id": "",
                "to_asset_account_id": "",
                "debt_account_id": charge.debt_account_id,
                "scheduled_id": charge.id,
                "is_active": str(charge.is_active).lower(),
                "note": charge.note or "",
                "timestamp": charge.updated_at.isoformat(),
            }
        )

    for asset in asset_accounts:
        writer.writerow(
            {
                "record_type": "asset_account",
                "id": asset.id,
                "name_or_title": asset.name,
                "category_or_type": asset.account_type,
                "subtype": asset.subtype or "",
                "account_last4": asset.account_last4 or "",
                "amount_or_balance": f"{asset.balance:.2f}",
                "original_balance": "",
                "principal_amount": "",
                "interest_amount": "",
                "escrow_amount": "",
                "apr": "",
                "min_payment": "",
                "due_day": "",
                "credit_limit": "",
                "frequency": "",
                "date": "",
                "end_date": "",
                "asset_account_id": asset.id,
                "to_asset_account_id": "",
                "debt_account_id": "",
                "scheduled_id": "",
                "is_active": "",
                "note": asset.notes or "",
                "timestamp": asset.updated_at.isoformat(),
            }
        )

    for sched in scheduled_cashflows:
        writer.writerow(
            {
                "record_type": "scheduled_cashflow",
                "id": sched.id,
                "name_or_title": sched.title,
                "category_or_type": sched.flow_type,
                "subtype": "",
                "account_last4": "",
                "amount_or_balance": f"{sched.amount:.2f}",
                "original_balance": "",
                "principal_amount": "",
                "interest_amount": "",
                "escrow_amount": "",
                "apr": "",
                "min_payment": "",
                "due_day": "",
                "credit_limit": "",
                "frequency": sched.frequency,
                "date": sched.next_date.isoformat(),
                "end_date": sched.end_date.isoformat() if sched.end_date else "",
                "asset_account_id": sched.asset_account_id,
                "to_asset_account_id": (
                    sched.to_asset_account_id if sched.to_asset_account_id is not None else ""
                ),
                "debt_account_id": sched.linked_debt_id if sched.linked_debt_id is not None else "",
                "scheduled_id": sched.id,
                "is_active": str(sched.is_active).lower(),
                "note": "",
                "timestamp": "",
            }
        )

    for entry in cashflow_ledger:
        writer.writerow(
            {
                "record_type": "cashflow_ledger",
                "id": entry.id,
                "name_or_title": entry.title,
                "category_or_type": entry.flow_type,
                "subtype": "",
                "account_last4": "",
                "amount_or_balance": f"{entry.amount:.2f}",
                "original_balance": "",
                "principal_amount": "",
                "interest_amount": "",
                "escrow_amount": "",
                "apr": "",
                "min_payment": "",
                "due_day": "",
                "credit_limit": "",
                "frequency": "recurring" if entry.is_recurring else "one_time",
                "date": entry.posted_date.isoformat(),
                "end_date": "",
                "asset_account_id": entry.asset_account_id,
                "to_asset_account_id": (
                    entry.to_asset_account_id if entry.to_asset_account_id is not None else ""
                ),
                "debt_account_id": entry.linked_debt_id if entry.linked_debt_id is not None else "",
                "scheduled_id": entry.scheduled_id if entry.scheduled_id is not None else "",
                "is_active": "",
                "note": "",
                "timestamp": "",
            }
        )

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="finance-export.csv"'},
    )


@router.post("/me/restore", response_model=BackupRestoreResponse)
def restore_account_backup(
    payload: BackupRestoreRequest,
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> BackupRestoreResponse:
    """Validate (dry_run=true) or atomically restore a JSON backup for the authenticated user."""
    return restore_user_backup(
        db,
        current_user,
        payload.backup,
        dry_run=payload.dry_run,
        confirm=payload.confirm,
    )


@router.delete("/me", response_model=MessageResponse)
def delete_account(
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Permanently delete the authenticated user and cascade-delete all owned data."""
    db.delete(current_user)
    db.commit()
    clear_session_cookie(response, request, settings)
    return MessageResponse(detail="Account deleted")
