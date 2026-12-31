from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import (
    ACCOUNT_LAST4_PATTERN,
    ACCOUNT_NOTES_MAX_LENGTH,
    INVESTMENT_SUBTYPES,
    PROPERTY_SUBTYPES,
    AssetAccountType,
    AssetSubtype,
    BankTransactionType,
    CashflowFrequency,
    CashflowType,
    MoneyDecimal,
    normalize_account_last4,
    normalize_account_notes,
)
from app.schemas.debt import (
    DebtAccountResponse,
    DebtPaymentResponse,
    normalize_payment_breakdown,
)


def validate_asset_subtype(
    account_type: AssetAccountType | str,
    subtype: AssetSubtype | str | None,
) -> None:
    """Validate that subtype matches the account_type (investment or property)."""
    if subtype is None:
        return
    acc_type_val = (
        account_type.value if isinstance(account_type, AssetAccountType) else str(account_type)
    )
    sub_enum = subtype if isinstance(subtype, AssetSubtype) else AssetSubtype(str(subtype))

    if acc_type_val == AssetAccountType.investment.value:
        if sub_enum not in INVESTMENT_SUBTYPES:
            raise ValueError(
                "Investment accounts only support subtypes: 401k, ira, roth_ira, brokerage"
            )
    elif acc_type_val == AssetAccountType.property.value:
        if sub_enum not in PROPERTY_SUBTYPES:
            raise ValueError(
                "Property accounts only support subtypes: primary_home, rental_property, real_estate"
            )
    else:
        raise ValueError(
            "subtype is only valid when account_type is 'investment' or 'property'"
        )


def validate_cashflow_targets(
    flow_type: CashflowType | str,
    asset_account_id: int,
    to_asset_account_id: int | None,
    linked_debt_id: int | None,
) -> None:
    """Enforce transfer vs deposit/debit target invariants."""
    ft_val = flow_type.value if isinstance(flow_type, CashflowType) else str(flow_type)
    if ft_val == CashflowType.transfer.value:
        has_to_asset = to_asset_account_id is not None
        has_debt = linked_debt_id is not None
        if not has_to_asset and not has_debt:
            raise ValueError(
                "Transfer requires either a destination account (to_asset_account_id) or a linked debt (linked_debt_id)"
            )
        if has_to_asset and has_debt:
            raise ValueError(
                "Transfer cannot specify both to_asset_account_id and linked_debt_id"
            )
        if has_to_asset and to_asset_account_id == asset_account_id:
            raise ValueError(
                "Transfer destination account (to_asset_account_id) must differ from source account (asset_account_id)"
            )
    else:
        if to_asset_account_id is not None:
            raise ValueError("to_asset_account_id is only valid when flow_type is 'transfer'")


class AssetAccountBase(BaseModel):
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
    def validate_subtype_for_account_type(self) -> "AssetAccountBase":
        validate_asset_subtype(self.account_type, self.subtype)
        return self


class AssetAccountCreate(AssetAccountBase):
    pass


class AssetAccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    account_type: AssetAccountType | None = None
    subtype: AssetSubtype | None = None
    account_last4: str | None = Field(
        default=None,
        min_length=4,
        max_length=4,
        pattern=ACCOUNT_LAST4_PATTERN,
    )
    notes: str | None = Field(default=None, max_length=ACCOUNT_NOTES_MAX_LENGTH)
    balance: MoneyDecimal | None = None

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


class AssetBalanceUpdate(BaseModel):
    balance: MoneyDecimal


class AssetAccountResponse(AssetAccountBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    updated_at: datetime


class ScheduledCashflowBase(BaseModel):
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
    def validate_dates(self) -> "ScheduledCashflowBase":
        if self.is_active and self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        if self.to_asset_account_id is not None and self.to_asset_account_id == self.asset_account_id:
            raise ValueError("to_asset_account_id must differ from asset_account_id")
        return self


class ScheduledCashflowCreate(ScheduledCashflowBase):
    @model_validator(mode="after")
    def validate_create_rules(self) -> "ScheduledCashflowCreate":
        if self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        validate_cashflow_targets(
            self.flow_type,
            self.asset_account_id,
            self.to_asset_account_id,
            self.linked_debt_id,
        )
        return self


class ScheduledCashflowUpdate(BaseModel):
    asset_account_id: int | None = None
    to_asset_account_id: int | None = None
    linked_debt_id: int | None = None
    title: str | None = Field(default=None, min_length=1, max_length=150)
    flow_type: CashflowType | None = None
    amount: MoneyDecimal | None = Field(default=None, gt=Decimal("0.00"))
    frequency: CashflowFrequency | None = None
    next_date: date | None = None
    end_date: date | None = None
    is_active: bool | None = None

    @field_validator("title")
    @classmethod
    def strip_optional_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned


class ScheduledCashflowResponse(ScheduledCashflowBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int


class CashflowLedgerCreate(BaseModel):
    asset_account_id: int
    to_asset_account_id: int | None = None
    linked_debt_id: int | None = None
    scheduled_id: int | None = None
    title: str = Field(..., min_length=1, max_length=150)
    flow_type: CashflowType
    amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))
    principal_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    interest_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    escrow_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    posted_date: date

    @field_validator("title")
    @classmethod
    def strip_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned

    @model_validator(mode="after")
    def validate_targets(self) -> "CashflowLedgerCreate":
        validate_cashflow_targets(
            self.flow_type,
            self.asset_account_id,
            self.to_asset_account_id,
            self.linked_debt_id,
        )
        has_breakdown = (
            self.principal_amount is not None
            or self.interest_amount is not None
            or self.escrow_amount is not None
        )
        if has_breakdown:
            if self.linked_debt_id is None or self.flow_type == CashflowType.deposit:
                raise ValueError(
                    "Payment breakdown (principal, interest, escrow) is only valid for debits or transfers linked to a debt"
                )
            _, p, i, e = normalize_payment_breakdown(
                self.amount,
                self.principal_amount,
                self.interest_amount,
                self.escrow_amount,
                require_amount_if_no_breakdown=True,
            )
            self.principal_amount = p
            self.interest_amount = i
            self.escrow_amount = e
        return self


class CashflowLedgerUpdate(BaseModel):
    asset_account_id: int | None = None
    to_asset_account_id: int | None = None
    linked_debt_id: int | None = None
    title: str | None = Field(default=None, min_length=1, max_length=150)
    flow_type: CashflowType | None = None
    amount: MoneyDecimal | None = Field(default=None, gt=Decimal("0.00"))
    principal_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    interest_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    escrow_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    posted_date: date | None = None

    @field_validator("title")
    @classmethod
    def strip_optional_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned


class CashflowLedgerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    asset_account_id: int
    to_asset_account_id: int | None = None
    linked_debt_id: int | None = None
    linked_payment_id: int | None = None
    scheduled_id: int | None = None
    title: str
    flow_type: CashflowType
    amount: MoneyDecimal
    posted_date: date
    is_recurring: bool = False
    is_reversed: bool = False
    reversed_entry_id: int | None = None


class BankAccountTransactionCreate(BaseModel):
    transaction_type: BankTransactionType
    amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))
    description: str = Field(..., min_length=1, max_length=150)
    posted_date: date = Field(default_factory=date.today)
    is_recurring: Literal[False] = False

    @field_validator("description")
    @classmethod
    def strip_description(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Description cannot be blank")
        return cleaned


class BankAccountTransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    asset_account_id: int
    to_asset_account_id: int | None = None
    linked_debt_id: int | None = None
    linked_payment_id: int | None = None
    scheduled_id: int | None = None
    description: str
    title: str
    transaction_type: BankTransactionType
    flow_type: CashflowType
    amount: MoneyDecimal
    signed_amount: MoneyDecimal
    running_balance: MoneyDecimal
    posted_date: date
    is_recurring: bool = False
    is_reversed: bool = False
    reversed_entry_id: int | None = None


class BankAccountTransactionListResponse(BaseModel):
    asset_account_id: int
    current_balance: MoneyDecimal
    starting_balance: MoneyDecimal
    total_count: int
    transactions: list[BankAccountTransactionResponse]


class BankAccountTransactionCreateResponse(BaseModel):
    transaction: BankAccountTransactionResponse
    asset_account: AssetAccountResponse


class BankTransactionImportItem(BaseModel):
    title: str = Field(..., min_length=1, max_length=150)
    transaction_type: BankTransactionType
    amount: MoneyDecimal = Field(..., gt=Decimal("0.00"), le=Decimal("999999999.99"))
    posted_date: date
    skip_if_duplicate: bool = True

    @field_validator("title")
    @classmethod
    def strip_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned

    @field_validator("amount")
    @classmethod
    def validate_quantized_amount(cls, v: Decimal) -> Decimal:
        if v <= Decimal("0.00"):
            raise ValueError("Amount must be greater than 0.00")
        if v > Decimal("999999999.99"):
            raise ValueError("Amount must be at most 999999999.99")
        return v


class BankTransactionImportRequest(BaseModel):
    transactions: list[BankTransactionImportItem] = Field(..., min_length=1, max_length=500)
    apply_to_balance: bool = True


class BankTransactionImportResponse(BaseModel):
    imported_count: int
    skipped_duplicate_count: int
    net_balance_change: MoneyDecimal
    account: AssetAccountResponse


class CashflowLedgerReverseRequest(BaseModel):
    posted_date: date | None = None


class CashflowLedgerReverseResponse(BaseModel):
    original_entry: CashflowLedgerResponse
    reversal_entry: CashflowLedgerResponse
    asset_account: AssetAccountResponse
    destination_asset_account: AssetAccountResponse | None = None
    debt_account: DebtAccountResponse | None = None


class CashflowExecuteRequest(BaseModel):
    posted_date: date | None = None
    amount: MoneyDecimal | None = Field(default=None, gt=Decimal("0.00"))
    principal_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    interest_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    escrow_amount: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
    title: str | None = Field(default=None, min_length=1, max_length=150)
    asset_account_id: int | None = None
    to_asset_account_id: int | None = None
    linked_debt_id: int | None = None

    @field_validator("title")
    @classmethod
    def strip_optional_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned


class CashflowExecuteResponse(BaseModel):
    ledger_entry: CashflowLedgerResponse
    scheduled_cashflow: ScheduledCashflowResponse
    asset_account: AssetAccountResponse
    destination_asset_account: AssetAccountResponse | None = None
    debt_payment: DebtPaymentResponse | None = None
    debt_account: DebtAccountResponse | None = None
