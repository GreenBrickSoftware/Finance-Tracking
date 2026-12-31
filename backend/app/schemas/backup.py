from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.analytics import (
    PayoffOrderStep,
    PayoffPlanSchedulePoint,
    PlanStrategy,
)
from app.schemas.cashflow import validate_asset_subtype
from app.schemas.debt import validate_debt_entry_amount_and_breakdown
from app.schemas.common import (
    ACCOUNT_LAST4_PATTERN,
    ACCOUNT_NOTES_MAX_LENGTH,
    AprDecimal,
    AssetAccountType,
    AssetSubtype,
    CashflowFrequency,
    CashflowType,
    DebtCategory,
    DebtEntryType,
    MoneyDecimal,
    normalize_account_last4,
    normalize_account_notes,
)
from app.schemas.notification import (
    ALLOWED_LOW_BALANCE_DAYS,
    ALLOWED_UPCOMING_DAYS,
    SmtpSecurity,
    _validate_header_text,
    _validate_host,
    _validate_optional_email,
)

BACKUP_SCHEMA_VERSION = 1


class BackupAssetAccountItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    user_id: int | None = None
    name: str = Field(..., min_length=1, max_length=150)
    account_type: AssetAccountType
    subtype: AssetSubtype | None = None
    account_last4: str | None = Field(
        default=None,
        min_length=4,
        max_length=4,
        pattern=ACCOUNT_LAST4_PATTERN,
    )
    notes: str | None = Field(default=None, max_length=ACCOUNT_NOTES_MAX_LENGTH)
    balance: MoneyDecimal = Field(default=Decimal("0.00"))
    updated_at: datetime | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name cannot be blank")
        return cleaned

    @field_validator("account_last4", mode="before")
    @classmethod
    def validate_account_last4(cls, v: Any) -> str | None:
        return normalize_account_last4(v)

    @field_validator("notes", mode="before")
    @classmethod
    def validate_notes(cls, v: Any) -> str | None:
        return normalize_account_notes(v)

    @model_validator(mode="after")
    def validate_subtype(self) -> "BackupAssetAccountItem":
        validate_asset_subtype(self.account_type, self.subtype)
        return self


class BackupDebtAccountItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    user_id: int | None = None
    name: str = Field(..., min_length=1, max_length=150)
    category: DebtCategory
    account_last4: str | None = Field(
        default=None,
        min_length=4,
        max_length=4,
        pattern=ACCOUNT_LAST4_PATTERN,
    )
    notes: str | None = Field(default=None, max_length=ACCOUNT_NOTES_MAX_LENGTH)
    balance: MoneyDecimal = Field(..., ge=Decimal("0.00"))
    original_balance: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    apr: AprDecimal = Field(..., ge=Decimal("0.000"), le=Decimal("999.999"))
    min_payment: MoneyDecimal = Field(..., ge=Decimal("0.00"))
    due_day: int = Field(..., ge=1, le=31)
    credit_limit: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    is_active: bool = True
    updated_at: datetime | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name cannot be blank")
        return cleaned

    @field_validator("account_last4", mode="before")
    @classmethod
    def validate_account_last4(cls, v: Any) -> str | None:
        return normalize_account_last4(v)

    @field_validator("notes", mode="before")
    @classmethod
    def validate_notes(cls, v: Any) -> str | None:
        return normalize_account_notes(v)


class BackupDebtPaymentItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    debt_account_id: int
    user_id: int | None = None
    source_asset_id: int | None = None
    entry_type: DebtEntryType = DebtEntryType.payment
    amount: MoneyDecimal
    principal_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    interest_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    escrow_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    payment_date: date
    note: str | None = Field(default=None, max_length=1000)
    created_at: datetime | None = None

    @model_validator(mode="after")
    def validate_breakdown(self) -> "BackupDebtPaymentItem":
        if self.source_asset_id is not None and self.entry_type != DebtEntryType.payment:
            raise ValueError("source_asset_id is only valid when entry_type is 'payment'")
        resolved_amt, p, i, e = validate_debt_entry_amount_and_breakdown(
            self.entry_type,
            self.amount,
            self.principal_amount,
            self.interest_amount,
            self.escrow_amount,
            require_amount_if_no_breakdown=True,
        )
        assert resolved_amt is not None
        self.amount = resolved_amt
        self.principal_amount = p
        self.interest_amount = i
        self.escrow_amount = e
        return self


class BackupScheduledDebtChargeItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    user_id: int | None = None
    debt_account_id: int
    title: str = Field(..., min_length=1, max_length=150)
    estimated_amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))
    frequency: CashflowFrequency
    next_date: date
    end_date: date | None = None
    is_active: bool = True
    note: str | None = Field(default=None, max_length=ACCOUNT_NOTES_MAX_LENGTH)
    last_reconciled_date: date | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned

    @field_validator("note", mode="before")
    @classmethod
    def validate_note(cls, v: Any) -> str | None:
        return normalize_account_notes(v)

    @model_validator(mode="after")
    def validate_dates(self) -> "BackupScheduledDebtChargeItem":
        if self.is_active and self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        return self


class BackupScheduledCashflowItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    user_id: int | None = None
    asset_account_id: int
    to_asset_account_id: int | None = None
    linked_debt_id: int | None = None
    title: str = Field(..., min_length=1, max_length=150)
    flow_type: CashflowType
    amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))
    frequency: CashflowFrequency
    next_date: date
    end_date: date | None = None
    is_active: bool = True

    @field_validator("title")
    @classmethod
    def strip_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned

    @model_validator(mode="after")
    def validate_schedule_invariants(self) -> "BackupScheduledCashflowItem":
        if self.is_active and self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        if self.to_asset_account_id is not None and self.to_asset_account_id == self.asset_account_id:
            raise ValueError("to_asset_account_id must differ from asset_account_id")
        if self.flow_type != CashflowType.transfer and self.to_asset_account_id is not None:
            raise ValueError("to_asset_account_id is only valid when flow_type is 'transfer'")
        if (
            self.flow_type == CashflowType.transfer
            and self.to_asset_account_id is not None
            and self.linked_debt_id is not None
        ):
            raise ValueError("Transfer cannot specify both to_asset_account_id and linked_debt_id")
        return self


class BackupCashflowLedgerItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    user_id: int | None = None
    asset_account_id: int
    to_asset_account_id: int | None = None
    linked_debt_id: int | None = None
    linked_payment_id: int | None = None
    scheduled_id: int | None = None
    title: str = Field(..., min_length=1, max_length=150)
    flow_type: CashflowType
    amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))
    posted_date: date
    is_recurring: bool = False
    is_reversed: bool = False
    reversed_entry_id: int | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned

    @model_validator(mode="after")
    def validate_ledger_invariants(self) -> "BackupCashflowLedgerItem":
        if self.to_asset_account_id is not None and self.to_asset_account_id == self.asset_account_id:
            raise ValueError("to_asset_account_id must differ from asset_account_id")
        if self.flow_type != CashflowType.transfer and self.to_asset_account_id is not None:
            raise ValueError("to_asset_account_id is only valid when flow_type is 'transfer'")
        if (
            self.flow_type == CashflowType.transfer
            and self.to_asset_account_id is not None
            and self.linked_debt_id is not None
        ):
            raise ValueError("Transfer cannot specify both to_asset_account_id and linked_debt_id")
        return self


class BackupPayoffPlanItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    user_id: int | None = None
    strategy: PlanStrategy
    goal_date: date | None = None
    extra_monthly_payment: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    target_monthly_payment: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    baseline_total_debt: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    plan_start_date: date
    projected_debt_free_date: date | None = None
    projected_months_to_debt_free: int = Field(default=0, ge=0)
    projected_total_interest: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    projected_total_paid: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    payoff_order: list[PayoffOrderStep] = Field(default_factory=list, max_length=500)
    monthly_schedule: list[PayoffPlanSchedulePoint] = Field(default_factory=list, max_length=1200)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class BackupEmailNotificationSettingsItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    smtp_host: str = Field(default="", max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: SmtpSecurity = SmtpSecurity.starttls
    smtp_username: str = Field(default="", max_length=255)
    has_smtp_password: bool = False
    from_email: str = Field(default="", max_length=255)
    from_name: str = Field(default="Debt & Cashflow Tracker", max_length=150)
    to_email: str = Field(default="", max_length=255)
    effective_to_email: str | None = None
    upcoming_enabled: bool = True
    upcoming_days: list[int] = Field(default_factory=lambda: [1, 3, 7])
    low_balance_enabled: bool = True
    low_balance_days: list[int] = Field(default_factory=lambda: [7, 14, 21, 30])
    low_balance_threshold: MoneyDecimal = Field(
        default=Decimal("0.00"),
        ge=Decimal("0.00"),
        le=Decimal("999999999.99"),
    )
    missed_items_enabled: bool = True
    digest_hour_utc: int = Field(default=13, ge=0, le=23)
    weekly_summary_enabled: bool = False
    weekly_summary_day: int = Field(default=0, ge=0, le=6)
    last_evaluated_at: datetime | None = None
    last_sent_at: datetime | None = None
    last_error: str | None = None

    @field_validator("smtp_host")
    @classmethod
    def validate_smtp_host(cls, v: str) -> str:
        return _validate_host(v)

    @field_validator("smtp_username")
    @classmethod
    def validate_smtp_username(cls, v: str) -> str:
        return _validate_header_text(v)

    @field_validator("from_email")
    @classmethod
    def validate_from_email(cls, v: str) -> str:
        return _validate_optional_email(v, "from_email")

    @field_validator("to_email")
    @classmethod
    def validate_to_email(cls, v: str) -> str:
        return _validate_optional_email(v, "to_email")

    @field_validator("from_name")
    @classmethod
    def validate_from_name(cls, v: str) -> str:
        cleaned = _validate_header_text(v)
        return cleaned or "Debt & Cashflow Tracker"

    @field_validator("upcoming_days")
    @classmethod
    def validate_upcoming_days(cls, v: list[int]) -> list[int]:
        invalid = [d for d in v if d not in ALLOWED_UPCOMING_DAYS]
        if invalid:
            raise ValueError(
                f"upcoming_days may only contain values from {sorted(ALLOWED_UPCOMING_DAYS)}"
            )
        return sorted(set(v))

    @field_validator("low_balance_days")
    @classmethod
    def validate_low_balance_days(cls, v: list[int]) -> list[int]:
        invalid = [d for d in v if d not in ALLOWED_LOW_BALANCE_DAYS]
        if invalid:
            raise ValueError(
                f"low_balance_days may only contain values from {sorted(ALLOWED_LOW_BALANCE_DAYS)}"
            )
        return sorted(set(v))

    @model_validator(mode="after")
    def validate_enabled_requires_relay(self) -> "BackupEmailNotificationSettingsItem":
        if self.enabled:
            if not self.smtp_host:
                raise ValueError("smtp_host is required when email notifications are enabled")
            if not self.from_email:
                raise ValueError("from_email is required when email notifications are enabled")
        return self


class BackupPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int | None = None
    exported_at: datetime | None = None
    user: dict[str, Any] | None = None
    asset_accounts: list[BackupAssetAccountItem] = Field(default_factory=list, max_length=500)
    debt_accounts: list[BackupDebtAccountItem] = Field(default_factory=list, max_length=500)
    debt_payments: list[BackupDebtPaymentItem] = Field(default_factory=list, max_length=20000)
    scheduled_debt_charges: list[BackupScheduledDebtChargeItem] = Field(default_factory=list, max_length=2000)
    scheduled_cashflows: list[BackupScheduledCashflowItem] = Field(default_factory=list, max_length=2000)
    cashflow_ledger: list[BackupCashflowLedgerItem] = Field(default_factory=list, max_length=50000)
    payoff_plans: list[BackupPayoffPlanItem] = Field(default_factory=list, max_length=100)
    email_notification_settings: BackupEmailNotificationSettingsItem | None = None


class BackupRestoreCounts(BaseModel):
    asset_accounts: int = 0
    debt_accounts: int = 0
    debt_payments: int = 0
    scheduled_debt_charges: int = 0
    scheduled_cashflows: int = 0
    cashflow_ledger: int = 0
    payoff_plans: int = 0
    email_notification_settings: int = 0


class BackupRestoreRequest(BaseModel):
    backup: dict[str, Any]
    dry_run: bool = False
    confirm: bool = False


class BackupRestoreResponse(BaseModel):
    dry_run: bool
    restored: bool
    valid: bool
    schema_version: int | None = None
    source_exported_at: datetime | None = None
    source_username: str | None = None
    counts: BackupRestoreCounts
    existing_counts: BackupRestoreCounts
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    detail: str
