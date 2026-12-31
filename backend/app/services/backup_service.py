from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypeVar

from fastapi import HTTPException, status
from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.database import lock_for_update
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
    utcnow,
)
from app.schemas.analytics import PayoffOrderStep
from app.schemas.backup import (
    BACKUP_SCHEMA_VERSION,
    BackupAssetAccountItem,
    BackupCashflowLedgerItem,
    BackupDebtAccountItem,
    BackupDebtPaymentItem,
    BackupEmailNotificationSettingsItem,
    BackupPayoffPlanItem,
    BackupRestoreCounts,
    BackupRestoreResponse,
    BackupScheduledCashflowItem,
    BackupScheduledDebtChargeItem,
)
from app.services.audit_service import record_audit
from app.services.notification_service import dump_day_list
from app.services.payoff_engine import serialize_plan_snapshot_fields

TModel = TypeVar("TModel", bound=BaseModel)

_DATETIME_ADAPTER = TypeAdapter(datetime)

RECOGNIZED_BACKUP_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "exported_at",
        "user",
        "asset_accounts",
        "debt_accounts",
        "debt_payments",
        "scheduled_debt_charges",
        "scheduled_cashflows",
        "cashflow_ledger",
        "payoff_plans",
        "email_notification_settings",
    }
)


@dataclass
class BackupValidationResult:
    schema_version: int | None = None
    source_exported_at: datetime | None = None
    source_username: str | None = None
    asset_accounts: list[BackupAssetAccountItem] = field(default_factory=list)
    debt_accounts: list[BackupDebtAccountItem] = field(default_factory=list)
    debt_payments: list[BackupDebtPaymentItem] = field(default_factory=list)
    scheduled_debt_charges: list[BackupScheduledDebtChargeItem] = field(default_factory=list)
    scheduled_cashflows: list[BackupScheduledCashflowItem] = field(default_factory=list)
    cashflow_ledger: list[BackupCashflowLedgerItem] = field(default_factory=list)
    payoff_plans: list[BackupPayoffPlanItem] = field(default_factory=list)
    has_email_settings_key: bool = False
    email_notification_settings: BackupEmailNotificationSettingsItem | None = None
    preserve_existing_smtp_password: bool = False
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return len(self.errors) == 0

    @property
    def counts(self) -> BackupRestoreCounts:
        return BackupRestoreCounts(
            asset_accounts=len(self.asset_accounts),
            debt_accounts=len(self.debt_accounts),
            debt_payments=len(self.debt_payments),
            scheduled_debt_charges=len(self.scheduled_debt_charges),
            scheduled_cashflows=len(self.scheduled_cashflows),
            cashflow_ledger=len(self.cashflow_ledger),
            payoff_plans=len(self.payoff_plans),
            email_notification_settings=1 if self.email_notification_settings is not None else 0,
        )


def _format_validation_error(prefix: str, exc: ValidationError) -> list[str]:
    messages: list[str] = []
    for err in exc.errors():
        loc_parts = [str(part) for part in err.get("loc", ())]
        loc_str = f"{prefix}.{'.'.join(loc_parts)}" if loc_parts else prefix
        msg = err.get("msg", "Invalid value")
        messages.append(f"{loc_str}: {msg}")
    return messages


def _parse_list_section(
    raw_backup: dict[str, Any],
    section: str,
    model_cls: type[TModel],
    errors: list[str],
    *,
    check_unique_id: bool = True,
) -> tuple[list[TModel], set[int]]:
    raw_items = raw_backup.get(section)
    if raw_items is None:
        return [], set()
    if not isinstance(raw_items, list):
        errors.append(f"{section}: must be a JSON array")
        return [], set()

    parsed: list[TModel] = []
    seen_ids: set[int] = set()
    for idx, raw_item in enumerate(raw_items):
        if not isinstance(raw_item, dict):
            errors.append(f"{section}[{idx}]: must be a JSON object")
            continue
        try:
            item = model_cls.model_validate(raw_item)
        except ValidationError as exc:
            errors.extend(_format_validation_error(f"{section}[{idx}]", exc))
            continue

        item_id = getattr(item, "id", None)
        if check_unique_id and item_id is not None:
            if item_id in seen_ids:
                errors.append(f"{section}[{idx}]: duplicate id {item_id}")
                continue
            seen_ids.add(item_id)
        parsed.append(item)

    return parsed, seen_ids


def count_existing_records(db: Session, user_id: int) -> BackupRestoreCounts:
    """Return current record counts owned by user_id across all restorable tables."""
    return BackupRestoreCounts(
        asset_accounts=int(
            db.scalar(select(func.count(AssetAccount.id)).where(AssetAccount.user_id == user_id))
            or 0
        ),
        debt_accounts=int(
            db.scalar(select(func.count(DebtAccount.id)).where(DebtAccount.user_id == user_id))
            or 0
        ),
        debt_payments=int(
            db.scalar(select(func.count(DebtPayment.id)).where(DebtPayment.user_id == user_id))
            or 0
        ),
        scheduled_debt_charges=int(
            db.scalar(
                select(func.count(ScheduledDebtCharge.id)).where(
                    ScheduledDebtCharge.user_id == user_id
                )
            )
            or 0
        ),
        scheduled_cashflows=int(
            db.scalar(
                select(func.count(ScheduledCashflow.id)).where(
                    ScheduledCashflow.user_id == user_id
                )
            )
            or 0
        ),
        cashflow_ledger=int(
            db.scalar(
                select(func.count(CashflowLedger.id)).where(CashflowLedger.user_id == user_id)
            )
            or 0
        ),
        payoff_plans=int(
            db.scalar(select(func.count(PayoffPlan.id)).where(PayoffPlan.user_id == user_id)) or 0
        ),
        email_notification_settings=int(
            db.scalar(
                select(func.count(EmailNotificationSettings.id)).where(
                    EmailNotificationSettings.user_id == user_id
                )
            )
            or 0
        ),
    )


def validate_backup_payload(
    raw_backup: dict[str, Any],
    current_user: User,
    db: Session,
) -> BackupValidationResult:
    """Validate structure, types, enums, and internal FK consistency without mutating the DB."""
    result = BackupValidationResult()

    if not isinstance(raw_backup, dict):
        result.errors.append("Backup payload must be a JSON object.")
        return result

    if not (RECOGNIZED_BACKUP_KEYS & set(raw_backup.keys())):
        result.errors.append(
            "Uploaded JSON does not appear to be a valid Debt & Cashflow Tracker backup."
        )
        return result

    # 1. Schema version metadata
    if "schema_version" in raw_backup and raw_backup["schema_version"] is not None:
        raw_version = raw_backup["schema_version"]
        if isinstance(raw_version, bool) or not isinstance(raw_version, int):
            result.errors.append("schema_version: must be an integer")
        elif raw_version != BACKUP_SCHEMA_VERSION:
            result.errors.append(
                f"Unsupported backup schema_version {raw_version} (supported: {BACKUP_SCHEMA_VERSION})"
            )
        else:
            result.schema_version = raw_version
    else:
        result.warnings.append(
            "Backup omits schema_version (older export format); omitted optional fields will use defaults."
        )

    # 2. Optional export metadata
    if "exported_at" in raw_backup and raw_backup["exported_at"] is not None:
        try:
            result.source_exported_at = _DATETIME_ADAPTER.validate_python(raw_backup["exported_at"])
        except ValidationError as exc:
            result.errors.extend(_format_validation_error("exported_at", exc))

    if "user" in raw_backup and raw_backup["user"] is not None:
        raw_user = raw_backup["user"]
        if not isinstance(raw_user, dict):
            result.errors.append("user: must be a JSON object")
        else:
            username = raw_user.get("username")
            if isinstance(username, str) and username.strip():
                result.source_username = username.strip()

    # 3. Validate each entity section
    result.asset_accounts, asset_ids = _parse_list_section(
        raw_backup, "asset_accounts", BackupAssetAccountItem, result.errors
    )
    result.debt_accounts, debt_ids = _parse_list_section(
        raw_backup, "debt_accounts", BackupDebtAccountItem, result.errors
    )
    result.debt_payments, payment_ids = _parse_list_section(
        raw_backup, "debt_payments", BackupDebtPaymentItem, result.errors
    )
    result.scheduled_debt_charges, _ = _parse_list_section(
        raw_backup, "scheduled_debt_charges", BackupScheduledDebtChargeItem, result.errors
    )
    result.scheduled_cashflows, scheduled_ids = _parse_list_section(
        raw_backup, "scheduled_cashflows", BackupScheduledCashflowItem, result.errors
    )
    result.cashflow_ledger, ledger_ids = _parse_list_section(
        raw_backup, "cashflow_ledger", BackupCashflowLedgerItem, result.errors
    )
    result.payoff_plans, _ = _parse_list_section(
        raw_backup,
        "payoff_plans",
        BackupPayoffPlanItem,
        result.errors,
        check_unique_id=False,
    )
    if len(result.payoff_plans) > 1:
        result.errors.append(
            "payoff_plans: backup contains multiple payoff plans, but each account supports at most one active payoff plan"
        )

    # 4. Email notification settings (optional; omitted preserves existing settings)
    existing_email = db.scalar(
        select(EmailNotificationSettings).where(
            EmailNotificationSettings.user_id == current_user.id
        )
    )
    result.has_email_settings_key = "email_notification_settings" in raw_backup
    if result.has_email_settings_key:
        raw_email = raw_backup["email_notification_settings"]
        if raw_email is not None:
            if not isinstance(raw_email, dict):
                result.errors.append("email_notification_settings: must be a JSON object or null")
            else:
                try:
                    email_item = BackupEmailNotificationSettingsItem.model_validate(raw_email)
                except ValidationError as exc:
                    result.errors.extend(
                        _format_validation_error("email_notification_settings", exc)
                    )
                else:
                    result.email_notification_settings = email_item
                    if email_item.has_smtp_password:
                        if (
                            existing_email is not None
                            and existing_email.smtp_password_encrypted
                            and (existing_email.smtp_host or "").strip().lower() == email_item.smtp_host.strip().lower()
                            and int(existing_email.smtp_port) == int(email_item.smtp_port)
                            and existing_email.smtp_security == email_item.smtp_security.value
                            and (existing_email.smtp_username or "") == email_item.smtp_username
                        ):
                            result.preserve_existing_smtp_password = True
                        else:
                            result.warnings.append(
                                "SMTP password is redacted in JSON backups and could not be matched to an existing password; re-enter it in Email Notifications if your SMTP relay requires authentication."
                            )
    elif existing_email is not None:
        result.warnings.append(
            "Backup does not include email_notification_settings; your existing email notification settings will be preserved."
        )

    # 5. Internal foreign-key consistency checks
    for idx, payment in enumerate(result.debt_payments):
        if payment.debt_account_id not in debt_ids:
            result.errors.append(
                f"debt_payments[{idx}].debt_account_id: references unknown debt account id {payment.debt_account_id}"
            )
        if payment.source_asset_id is not None and payment.source_asset_id not in asset_ids:
            result.errors.append(
                f"debt_payments[{idx}].source_asset_id: references unknown asset account id {payment.source_asset_id}"
            )

    for idx, charge in enumerate(result.scheduled_debt_charges):
        if charge.debt_account_id not in debt_ids:
            result.errors.append(
                f"scheduled_debt_charges[{idx}].debt_account_id: references unknown debt account id {charge.debt_account_id}"
            )

    for idx, sched in enumerate(result.scheduled_cashflows):
        if sched.asset_account_id not in asset_ids:
            result.errors.append(
                f"scheduled_cashflows[{idx}].asset_account_id: references unknown asset account id {sched.asset_account_id}"
            )
        if sched.to_asset_account_id is not None and sched.to_asset_account_id not in asset_ids:
            result.errors.append(
                f"scheduled_cashflows[{idx}].to_asset_account_id: references unknown asset account id {sched.to_asset_account_id}"
            )
        if sched.linked_debt_id is not None and sched.linked_debt_id not in debt_ids:
            result.errors.append(
                f"scheduled_cashflows[{idx}].linked_debt_id: references unknown debt account id {sched.linked_debt_id}"
            )

    for idx, entry in enumerate(result.cashflow_ledger):
        if entry.asset_account_id not in asset_ids:
            result.errors.append(
                f"cashflow_ledger[{idx}].asset_account_id: references unknown asset account id {entry.asset_account_id}"
            )
        if entry.to_asset_account_id is not None and entry.to_asset_account_id not in asset_ids:
            result.errors.append(
                f"cashflow_ledger[{idx}].to_asset_account_id: references unknown asset account id {entry.to_asset_account_id}"
            )
        if entry.linked_debt_id is not None and entry.linked_debt_id not in debt_ids:
            result.errors.append(
                f"cashflow_ledger[{idx}].linked_debt_id: references unknown debt account id {entry.linked_debt_id}"
            )
        if entry.linked_payment_id is not None and entry.linked_payment_id not in payment_ids:
            result.errors.append(
                f"cashflow_ledger[{idx}].linked_payment_id: references unknown debt payment id {entry.linked_payment_id}"
            )
        if entry.scheduled_id is not None and entry.scheduled_id not in scheduled_ids:
            result.errors.append(
                f"cashflow_ledger[{idx}].scheduled_id: references unknown scheduled cashflow id {entry.scheduled_id}"
            )
        if entry.reversed_entry_id is not None:
            if entry.id is not None and entry.reversed_entry_id == entry.id:
                result.errors.append(
                    f"cashflow_ledger[{idx}].reversed_entry_id: cannot reference itself"
                )
            elif entry.reversed_entry_id not in ledger_ids:
                result.errors.append(
                    f"cashflow_ledger[{idx}].reversed_entry_id: references unknown cashflow ledger id {entry.reversed_entry_id}"
                )

    for plan in result.payoff_plans:
        if any(step.debt_account_id not in debt_ids for step in plan.payoff_order):
            result.warnings.append(
                "Saved payoff plan snapshot references debt account ID(s) not present in debt_accounts; historical snapshot entries will be preserved."
            )

    return result


def _insert_remapped_backup(
    db: Session,
    *,
    current_user: User,
    validated: BackupValidationResult,
    preserved_smtp_password: str | None,
) -> None:
    """Delete current user's financial data and insert remapped backup rows in the active transaction."""
    now = utcnow()
    user_id = current_user.id

    # Delete owned records in strict FK-safe child-to-parent order, strictly scoped to user_id.
    db.execute(delete(CashflowLedger).where(CashflowLedger.user_id == user_id))
    db.execute(delete(ScheduledCashflow).where(ScheduledCashflow.user_id == user_id))
    db.execute(delete(ScheduledDebtCharge).where(ScheduledDebtCharge.user_id == user_id))
    db.execute(delete(DebtPayment).where(DebtPayment.user_id == user_id))
    db.execute(delete(PayoffPlan).where(PayoffPlan.user_id == user_id))
    db.execute(delete(DebtAccount).where(DebtAccount.user_id == user_id))
    db.execute(delete(AssetAccount).where(AssetAccount.user_id == user_id))
    current_user.default_forecast_asset_ids_json = None
    db.add(current_user)
    if validated.has_email_settings_key:
        db.execute(
            delete(EmailNotificationSettings).where(
                EmailNotificationSettings.user_id == user_id
            )
        )
    db.flush()

    # 1. Insert asset_accounts and build old_id -> new_id map.
    asset_id_map: dict[int, int] = {}
    for asset_item in validated.asset_accounts:
        row = AssetAccount(
            user_id=user_id,
            name=asset_item.name,
            account_type=asset_item.account_type.value,
            subtype=asset_item.subtype.value if asset_item.subtype is not None else None,
            account_last4=asset_item.account_last4,
            notes=asset_item.notes,
            balance=asset_item.balance,
            updated_at=asset_item.updated_at or now,
        )
        db.add(row)
        db.flush()
        if asset_item.id is not None:
            asset_id_map[asset_item.id] = row.id

    # 2. Insert debt_accounts and build old_id -> new_id map.
    debt_id_map: dict[int, int] = {}
    for debt_item in validated.debt_accounts:
        row = DebtAccount(
            user_id=user_id,
            name=debt_item.name,
            category=debt_item.category.value,
            account_last4=debt_item.account_last4,
            notes=debt_item.notes,
            balance=debt_item.balance,
            original_balance=debt_item.original_balance,
            apr=debt_item.apr,
            min_payment=debt_item.min_payment,
            due_day=debt_item.due_day,
            credit_limit=debt_item.credit_limit,
            is_active=debt_item.is_active,
            updated_at=debt_item.updated_at or now,
        )
        db.add(row)
        db.flush()
        if debt_item.id is not None:
            debt_id_map[debt_item.id] = row.id

    # 3. Insert debt_payments with remapped debt_account_id and optional source_asset_id.
    payment_id_map: dict[int, int] = {}
    for payment_item in validated.debt_payments:
        row = DebtPayment(
            debt_account_id=debt_id_map[payment_item.debt_account_id],
            user_id=user_id,
            source_asset_id=(
                asset_id_map[payment_item.source_asset_id]
                if payment_item.source_asset_id is not None
                else None
            ),
            entry_type=payment_item.entry_type.value,
            amount=payment_item.amount,
            principal_amount=payment_item.principal_amount,
            interest_amount=payment_item.interest_amount,
            escrow_amount=payment_item.escrow_amount,
            payment_date=payment_item.payment_date,
            note=payment_item.note,
            created_at=payment_item.created_at or now,
        )
        db.add(row)
        db.flush()
        if payment_item.id is not None:
            payment_id_map[payment_item.id] = row.id

    # 3b. Insert scheduled_debt_charges with remapped debt_account_id.
    for charge_item in validated.scheduled_debt_charges:
        row = ScheduledDebtCharge(
            user_id=user_id,
            debt_account_id=debt_id_map[charge_item.debt_account_id],
            title=charge_item.title,
            estimated_amount=charge_item.estimated_amount,
            frequency=charge_item.frequency.value,
            next_date=charge_item.next_date,
            end_date=charge_item.end_date,
            is_active=charge_item.is_active,
            note=charge_item.note,
            last_reconciled_date=charge_item.last_reconciled_date,
            created_at=charge_item.created_at or now,
            updated_at=charge_item.updated_at or now,
        )
        db.add(row)
        db.flush()

    # 4. Insert scheduled_cashflows with remapped asset & debt FKs.
    scheduled_id_map: dict[int, int] = {}
    for sched_item in validated.scheduled_cashflows:
        row = ScheduledCashflow(
            user_id=user_id,
            asset_account_id=asset_id_map[sched_item.asset_account_id],
            to_asset_account_id=(
                asset_id_map[sched_item.to_asset_account_id]
                if sched_item.to_asset_account_id is not None
                else None
            ),
            linked_debt_id=(
                debt_id_map[sched_item.linked_debt_id]
                if sched_item.linked_debt_id is not None
                else None
            ),
            title=sched_item.title,
            flow_type=sched_item.flow_type.value,
            amount=sched_item.amount,
            frequency=sched_item.frequency.value,
            next_date=sched_item.next_date,
            end_date=sched_item.end_date,
            is_active=sched_item.is_active,
        )
        db.add(row)
        db.flush()
        if sched_item.id is not None:
            scheduled_id_map[sched_item.id] = row.id

    # 5. Insert cashflow_ledger in two passes so self-referential reversed_entry_id remaps cleanly.
    ledger_id_map: dict[int, int] = {}
    pending_reversals: list[tuple[CashflowLedger, int]] = []
    for ledger_item in validated.cashflow_ledger:
        row = CashflowLedger(
            user_id=user_id,
            asset_account_id=asset_id_map[ledger_item.asset_account_id],
            to_asset_account_id=(
                asset_id_map[ledger_item.to_asset_account_id]
                if ledger_item.to_asset_account_id is not None
                else None
            ),
            linked_debt_id=(
                debt_id_map[ledger_item.linked_debt_id]
                if ledger_item.linked_debt_id is not None
                else None
            ),
            linked_payment_id=(
                payment_id_map[ledger_item.linked_payment_id]
                if ledger_item.linked_payment_id is not None
                else None
            ),
            scheduled_id=(
                scheduled_id_map[ledger_item.scheduled_id]
                if ledger_item.scheduled_id is not None
                else None
            ),
            title=ledger_item.title,
            flow_type=ledger_item.flow_type.value,
            amount=ledger_item.amount,
            posted_date=ledger_item.posted_date,
            is_recurring=ledger_item.is_recurring,
            is_reversed=ledger_item.is_reversed,
            reversed_entry_id=None,
        )
        db.add(row)
        db.flush()
        if ledger_item.id is not None:
            ledger_id_map[ledger_item.id] = row.id
        if ledger_item.reversed_entry_id is not None:
            pending_reversals.append((row, ledger_item.reversed_entry_id))

    for row, old_reversed_id in pending_reversals:
        row.reversed_entry_id = ledger_id_map[old_reversed_id]
        db.add(row)
    if pending_reversals:
        db.flush()

    # 6. Insert payoff_plans with debt_account_id remapped in payoff_order snapshot.
    for plan_item in validated.payoff_plans:
        remapped_order = [
            PayoffOrderStep(
                **{
                    **step.model_dump(),
                    "debt_account_id": debt_id_map.get(step.debt_account_id, step.debt_account_id),
                }
            )
            for step in plan_item.payoff_order
        ]
        snapshot_json = serialize_plan_snapshot_fields(
            projected_debt_free_date=plan_item.projected_debt_free_date,
            projected_months_to_debt_free=plan_item.projected_months_to_debt_free,
            projected_total_interest=plan_item.projected_total_interest,
            projected_total_paid=plan_item.projected_total_paid,
            payoff_order=remapped_order,
            monthly_schedule=plan_item.monthly_schedule,
        )
        row = PayoffPlan(
            user_id=user_id,
            strategy=plan_item.strategy,
            goal_date=plan_item.goal_date,
            extra_monthly_payment=plan_item.extra_monthly_payment,
            target_monthly_payment=plan_item.target_monthly_payment,
            baseline_total_debt=plan_item.baseline_total_debt,
            plan_start_date=plan_item.plan_start_date,
            plan_snapshot_json=snapshot_json,
            created_at=plan_item.created_at or now,
            updated_at=plan_item.updated_at or now,
        )
        db.add(row)
        db.flush()

    # 7. Insert email_notification_settings when provided in backup.
    if validated.has_email_settings_key and validated.email_notification_settings is not None:
        es = validated.email_notification_settings
        row = EmailNotificationSettings(
            user_id=user_id,
            enabled=es.enabled,
            smtp_host=es.smtp_host,
            smtp_port=es.smtp_port,
            smtp_security=es.smtp_security.value,
            smtp_username=es.smtp_username,
            smtp_password_encrypted=preserved_smtp_password,
            from_email=es.from_email,
            from_name=es.from_name,
            to_email=es.to_email,
            upcoming_enabled=es.upcoming_enabled,
            upcoming_days=dump_day_list(es.upcoming_days),
            low_balance_enabled=es.low_balance_enabled,
            low_balance_days=dump_day_list(es.low_balance_days),
            low_balance_threshold=es.low_balance_threshold,
            missed_items_enabled=es.missed_items_enabled,
            digest_hour_utc=es.digest_hour_utc,
            weekly_summary_enabled=es.weekly_summary_enabled,
            weekly_summary_day=es.weekly_summary_day,
            last_evaluated_at=es.last_evaluated_at,
            last_sent_at=es.last_sent_at,
            last_error=es.last_error,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.flush()


def restore_user_backup(
    db: Session,
    current_user: User,
    raw_backup: dict[str, Any],
    *,
    dry_run: bool = False,
    confirm: bool = False,
) -> BackupRestoreResponse:
    """Validate and optionally restore a JSON backup atomically for current_user."""
    locked_user: User | None = None
    if not dry_run:
        locked_user = db.scalar(
            lock_for_update(select(User).where(User.id == current_user.id), db)
        )
    existing_counts = count_existing_records(db, current_user.id)
    validated = validate_backup_payload(raw_backup, current_user, db)

    if dry_run:
        detail = (
            "Backup validated successfully. Ready to restore."
            if validated.valid
            else f"Backup validation failed with {len(validated.errors)} error(s)."
        )
        return BackupRestoreResponse(
            dry_run=True,
            restored=False,
            valid=validated.valid,
            schema_version=validated.schema_version,
            source_exported_at=validated.source_exported_at,
            source_username=validated.source_username,
            counts=validated.counts,
            existing_counts=existing_counts,
            warnings=validated.warnings,
            errors=validated.errors,
            detail=detail,
        )

    if not confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Confirmation required: set confirm=true to replace all existing account data, "
                "or use dry_run=true to preview."
            ),
        )

    if not validated.valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="; ".join(validated.errors),
        )

    preserved_smtp_password: str | None = None
    if validated.preserve_existing_smtp_password:
        existing_email = db.scalar(
            select(EmailNotificationSettings).where(
                EmailNotificationSettings.user_id == current_user.id
            )
        )
        if existing_email is not None:
            preserved_smtp_password = existing_email.smtp_password_encrypted

    try:
        _insert_remapped_backup(
            db,
            current_user=locked_user or current_user,
            validated=validated,
            preserved_smtp_password=preserved_smtp_password,
        )
        record_audit(
            db,
            workspace_owner_id=current_user.id,
            actor_user=current_user,
            action="backup.restored",
            entity_type="backup",
            summary=(
                f"Restored workspace backup ({validated.counts.debt_accounts} debts, "
                f"{validated.counts.asset_accounts} assets, "
                f"{validated.counts.cashflow_ledger} ledger entries)"
            ),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return BackupRestoreResponse(
        dry_run=False,
        restored=True,
        valid=True,
        schema_version=validated.schema_version,
        source_exported_at=validated.source_exported_at,
        source_username=validated.source_username,
        counts=validated.counts,
        existing_counts=existing_counts,
        warnings=validated.warnings,
        errors=[],
        detail="Backup restored successfully.",
    )
