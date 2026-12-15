from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import (
    ACCOUNT_LAST4_PATTERN,
    ACCOUNT_NOTES_MAX_LENGTH,
    AprDecimal,
    CashflowFrequency,
    DebtCategory,
    DebtEntryType,
    MoneyDecimal,
    normalize_account_last4,
    normalize_account_notes,
    quantize_money,
)

BREAKDOWN_TOLERANCE = Decimal("0.01")
ZERO_MONEY = Decimal("0.00")


def normalize_payment_breakdown(
    amount: Decimal | None,
    principal_amount: Decimal | None,
    interest_amount: Decimal | None,
    escrow_amount: Decimal | None,
    *,
    require_amount_if_no_breakdown: bool = True,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]:
    """Normalize optional Principal/Interest/Escrow breakdown and validate sum against amount."""
    has_breakdown = (
        principal_amount is not None
        or interest_amount is not None
        or escrow_amount is not None
    )
    if not has_breakdown:
        if require_amount_if_no_breakdown and amount is None:
            raise ValueError("amount is required")
        return (quantize_money(amount) if amount is not None else None), None, None, None

    p = quantize_money(principal_amount if principal_amount is not None else ZERO_MONEY)
    i = quantize_money(interest_amount if interest_amount is not None else ZERO_MONEY)
    e = quantize_money(escrow_amount if escrow_amount is not None else ZERO_MONEY)
    breakdown_sum = quantize_money(p + i + e)

    if amount is None:
        if breakdown_sum <= ZERO_MONEY:
            raise ValueError(
                "principal_amount + interest_amount + escrow_amount must be greater than 0.00"
            )
        return breakdown_sum, p, i, e

    total = quantize_money(amount)
    if abs(breakdown_sum - total) > BREAKDOWN_TOLERANCE:
        raise ValueError(
            f"principal_amount + interest_amount + escrow_amount ({breakdown_sum:.2f}) "
            f"must equal amount ({total:.2f})"
        )
    return total, p, i, e


def validate_debt_entry_amount_and_breakdown(
    entry_type: DebtEntryType | str,
    amount: Decimal | None,
    principal_amount: Decimal | None,
    interest_amount: Decimal | None,
    escrow_amount: Decimal | None,
    *,
    require_amount_if_no_breakdown: bool = True,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]:
    """Validate amount and optional P/I/E breakdown according to entry_type."""
    et = entry_type.value if isinstance(entry_type, DebtEntryType) else str(entry_type)
    has_breakdown = (
        principal_amount is not None
        or interest_amount is not None
        or escrow_amount is not None
    )

    if et != DebtEntryType.payment.value:
        if has_breakdown:
            raise ValueError(
                "principal_amount, interest_amount, and escrow_amount are only valid when entry_type is 'payment'"
            )
        if amount is None:
            raise ValueError("amount is required")
        total = quantize_money(amount)
        if et == DebtEntryType.adjustment.value:
            if total == ZERO_MONEY:
                raise ValueError("adjustment amount must be non-zero")
        elif total <= ZERO_MONEY:
            raise ValueError(f"{et} amount must be greater than 0.00")
        return total, None, None, None

    if amount is not None and quantize_money(amount) <= ZERO_MONEY:
        raise ValueError("payment amount must be greater than 0.00")

    return normalize_payment_breakdown(
        amount,
        principal_amount,
        interest_amount,
        escrow_amount,
        require_amount_if_no_breakdown=require_amount_if_no_breakdown,
    )


class DebtAccountBase(BaseModel):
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


class DebtAccountCreate(DebtAccountBase):
    pass


class DebtAccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    category: DebtCategory | None = None
    account_last4: str | None = Field(
        default=None,
        min_length=4,
        max_length=4,
        pattern=ACCOUNT_LAST4_PATTERN,
    )
    notes: str | None = Field(default=None, max_length=ACCOUNT_NOTES_MAX_LENGTH)
    balance: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    original_balance: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    apr: AprDecimal | None = Field(default=None, ge=Decimal("0.000"), le=Decimal("999.999"))
    min_payment: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    due_day: int | None = Field(default=None, ge=1, le=31)
    credit_limit: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def strip_optional_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name cannot be blank")
        return cleaned

    @field_validator("account_last4", mode="before")
    @classmethod
    def validate_optional_account_last4(cls, v: Any) -> str | None:
        return normalize_account_last4(v)

    @field_validator("notes", mode="before")
    @classmethod
    def validate_optional_notes(cls, v: Any) -> str | None:
        return normalize_account_notes(v)


class DebtAccountResponse(DebtAccountBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    has_scheduled_payment: bool = False
    has_scheduled_charge: bool = False
    estimated_monthly_charge: MoneyDecimal = Decimal("0.00")
    last_transaction_date: date | None = None
    updated_at: datetime


class DebtPaymentCreate(BaseModel):
    entry_type: DebtEntryType = DebtEntryType.payment
    amount: MoneyDecimal | None = Field(default=None)
    principal_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    interest_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    escrow_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    payment_date: date
    note: str | None = Field(default=None, max_length=1000)
    source_asset_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_breakdown(self) -> "DebtPaymentCreate":
        if self.source_asset_id is not None and self.entry_type != DebtEntryType.payment:
            raise ValueError("source_asset_id is only valid when entry_type is 'payment'")
        total, p, i, e = validate_debt_entry_amount_and_breakdown(
            self.entry_type,
            self.amount,
            self.principal_amount,
            self.interest_amount,
            self.escrow_amount,
            require_amount_if_no_breakdown=True,
        )
        self.amount = total
        self.principal_amount = p
        self.interest_amount = i
        self.escrow_amount = e
        return self


class DebtPaymentUpdate(BaseModel):
    entry_type: DebtEntryType | None = None
    amount: MoneyDecimal | None = Field(default=None)
    principal_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    interest_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    escrow_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    payment_date: date | None = None
    note: str | None = Field(default=None, max_length=1000)


class DebtPaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    debt_account_id: int
    user_id: int
    source_asset_id: int | None = None
    entry_type: DebtEntryType = DebtEntryType.payment
    amount: MoneyDecimal
    principal_amount: MoneyDecimal | None = None
    interest_amount: MoneyDecimal | None = None
    escrow_amount: MoneyDecimal | None = None
    payment_date: date
    note: str | None = None
    created_at: datetime


class ScheduledDebtChargeBase(BaseModel):
    title: str = Field(..., min_length=1, max_length=150)
    estimated_amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))
    frequency: CashflowFrequency
    next_date: date
    end_date: date | None = None
    is_active: bool = True
    note: str | None = Field(default=None, max_length=ACCOUNT_NOTES_MAX_LENGTH)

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
    def validate_dates(self) -> "ScheduledDebtChargeBase":
        if self.is_active and self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        return self


class ScheduledDebtChargeCreate(ScheduledDebtChargeBase):
    @model_validator(mode="after")
    def validate_create_dates(self) -> "ScheduledDebtChargeCreate":
        if self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        return self


class ScheduledDebtChargeUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    estimated_amount: MoneyDecimal | None = Field(default=None, gt=Decimal("0.00"))
    frequency: CashflowFrequency | None = None
    next_date: date | None = None
    end_date: date | None = None
    is_active: bool | None = None
    note: str | None = Field(default=None, max_length=ACCOUNT_NOTES_MAX_LENGTH)

    @field_validator("title")
    @classmethod
    def strip_optional_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned

    @field_validator("note", mode="before")
    @classmethod
    def validate_optional_note(cls, v: Any) -> str | None:
        return normalize_account_notes(v)


class ScheduledDebtChargeResponse(ScheduledDebtChargeBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    debt_account_id: int
    last_reconciled_date: date | None = None
    created_at: datetime
    updated_at: datetime


class ScheduledChargeEstimateUpdate(BaseModel):
    charge_id: int = Field(..., ge=1)
    estimated_amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))


class DebtReconcileRequest(BaseModel):
    statement_balance: MoneyDecimal = Field(..., ge=Decimal("0.00"))
    reconcile_date: date
    new_spend_amount: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    interest_amount: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    fee_amount: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    adjustment_amount: MoneyDecimal = Field(default=Decimal("0.00"))
    payment_amount: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    note: str | None = Field(default=None, max_length=ACCOUNT_NOTES_MAX_LENGTH)
    reconciled_charge_ids: list[int] = Field(default_factory=list)
    updated_charge_estimates: list[ScheduledChargeEstimateUpdate] = Field(default_factory=list)

    @field_validator("note", mode="before")
    @classmethod
    def validate_note(cls, v: Any) -> str | None:
        return normalize_account_notes(v)

    @field_validator("reconciled_charge_ids")
    @classmethod
    def validate_reconciled_charge_ids(cls, v: list[int]) -> list[int]:
        deduped: list[int] = []
        seen: set[int] = set()
        for item in v:
            if item < 1:
                raise ValueError("reconciled_charge_ids must contain positive integers")
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        return deduped

    @model_validator(mode="after")
    def validate_estimate_updates(self) -> "DebtReconcileRequest":
        seen_ids: set[int] = set()
        for upd in self.updated_charge_estimates:
            if upd.charge_id in seen_ids:
                raise ValueError(
                    f"Duplicate charge_id {upd.charge_id} in updated_charge_estimates"
                )
            seen_ids.add(upd.charge_id)
        return self


class DebtReconcileResponse(BaseModel):
    debt_account: DebtAccountResponse
    entries: list[DebtPaymentResponse]
    updated_scheduled_charges: list[ScheduledDebtChargeResponse]
    previous_balance: MoneyDecimal
    new_balance: MoneyDecimal
    balance_delta: MoneyDecimal
