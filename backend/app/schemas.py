from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    PlainSerializer,
    field_validator,
    model_validator,
)


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _quantize_apr(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


MoneyDecimal = Annotated[
    Decimal,
    AfterValidator(_quantize_money),
    PlainSerializer(lambda v: float(v), return_type=float, when_used="json"),
]

AprDecimal = Annotated[
    Decimal,
    AfterValidator(_quantize_apr),
    PlainSerializer(lambda v: float(v), return_type=float, when_used="json"),
]


# ---------------------------------------------------------------------------
# Canonical Enums (locked for Milestone 1, 2, and 3)
# ---------------------------------------------------------------------------


class DebtCategory(StrEnum):
    credit_card = "credit_card"
    personal_loan = "personal_loan"
    auto_loan = "auto_loan"
    student_loan = "student_loan"
    line_of_credit = "line_of_credit"


class AssetAccountType(StrEnum):
    checking = "checking"
    savings = "savings"
    investment = "investment"


class AssetSubtype(StrEnum):
    retirement_401k = "401k"
    ira = "ira"
    roth_ira = "roth_ira"
    brokerage = "brokerage"


class CashflowType(StrEnum):
    deposit = "deposit"
    debit = "debit"


class CashflowFrequency(StrEnum):
    one_time = "one_time"
    weekly = "weekly"
    bi_weekly = "bi_weekly"
    semi_monthly = "semi_monthly"
    monthly = "monthly"
    quarterly = "quarterly"
    annually = "annually"


class PayoffStrategy(StrEnum):
    avalanche = "avalanche"
    snowball = "snowball"


# ---------------------------------------------------------------------------
# System / Health
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    db: Literal["connected"] = "connected"


class MessageResponse(BaseModel):
    detail: str


# ---------------------------------------------------------------------------
# Auth & User Schemas (Milestone 1)
# ---------------------------------------------------------------------------


class AuthConfigResponse(BaseModel):
    allow_registration: bool


class UserRegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("username")
    @classmethod
    def strip_username(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3:
            raise ValueError("Username must be at least 3 characters")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_password_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Password cannot be blank or whitespace only")
        return v


class UserLoginRequest(BaseModel):
    username: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Username or email address",
    )
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username_not_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Username or email is required")
        return cleaned


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: EmailStr
    created_at: datetime


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("New password cannot be blank or whitespace only")
        return v


# ---------------------------------------------------------------------------
# Debt Accounts & Payments (Canonical Contract for Milestone 2 & 3)
# ---------------------------------------------------------------------------


class DebtAccountBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    category: DebtCategory
    balance: MoneyDecimal = Field(..., ge=Decimal("0.00"))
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


class DebtAccountCreate(DebtAccountBase):
    pass


class DebtAccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    category: DebtCategory | None = None
    balance: MoneyDecimal | None = Field(default=None, ge=Decimal("0.00"))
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


class DebtAccountResponse(DebtAccountBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    updated_at: datetime


class DebtPaymentCreate(BaseModel):
    amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))
    payment_date: date
    note: str | None = Field(default=None, max_length=1000)


class DebtPaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    debt_account_id: int
    user_id: int
    amount: MoneyDecimal
    payment_date: date
    note: str | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Asset Accounts (Canonical Contract for Milestone 2 & 3)
# ---------------------------------------------------------------------------


class AssetAccountBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    account_type: AssetAccountType
    subtype: AssetSubtype | None = None
    balance: MoneyDecimal = Field(default=Decimal("0.00"))

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name cannot be blank")
        return cleaned

    @model_validator(mode="after")
    def validate_subtype_for_account_type(self) -> "AssetAccountBase":
        if self.subtype is not None and self.account_type != AssetAccountType.investment:
            raise ValueError("subtype is only valid when account_type is 'investment'")
        return self


class AssetAccountCreate(AssetAccountBase):
    pass


class AssetAccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    account_type: AssetAccountType | None = None
    subtype: AssetSubtype | None = None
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


class AssetAccountResponse(AssetAccountBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    updated_at: datetime


# ---------------------------------------------------------------------------
# Scheduled Cashflows & Ledger (Canonical Contract for Milestone 2 & 3)
# ---------------------------------------------------------------------------


class ScheduledCashflowBase(BaseModel):
    asset_account_id: int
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
        if self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        return self


class ScheduledCashflowCreate(ScheduledCashflowBase):
    pass


class ScheduledCashflowUpdate(BaseModel):
    asset_account_id: int | None = None
    linked_debt_id: int | None = None
    title: str | None = Field(default=None, min_length=1, max_length=150)
    flow_type: CashflowType | None = None
    amount: MoneyDecimal | None = Field(default=None, gt=Decimal("0.00"))
    frequency: CashflowFrequency | None = None
    next_date: date | None = None
    end_date: date | None = None
    is_active: bool | None = None


class ScheduledCashflowResponse(ScheduledCashflowBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int


class CashflowLedgerCreate(BaseModel):
    asset_account_id: int
    scheduled_id: int | None = None
    title: str = Field(..., min_length=1, max_length=150)
    flow_type: CashflowType
    amount: MoneyDecimal = Field(..., gt=Decimal("0.00"))
    posted_date: date

    @field_validator("title")
    @classmethod
    def strip_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned


class CashflowLedgerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    asset_account_id: int
    scheduled_id: int | None = None
    title: str
    flow_type: CashflowType
    amount: MoneyDecimal
    posted_date: date


# ---------------------------------------------------------------------------
# User Data Export (Milestone 1)
# ---------------------------------------------------------------------------


class UserDataExport(BaseModel):
    exported_at: datetime
    user: UserResponse
    debt_accounts: list[DebtAccountResponse]
    debt_payments: list[DebtPaymentResponse]
    asset_accounts: list[AssetAccountResponse]
    scheduled_cashflows: list[ScheduledCashflowResponse]
    cashflow_ledger: list[CashflowLedgerResponse]


# ---------------------------------------------------------------------------
# Analytics, Payoff Simulation & Cashflow Forecast (Canonical Contract M2/M3)
# ---------------------------------------------------------------------------


class PayoffSimulationRequest(BaseModel):
    strategy: PayoffStrategy = PayoffStrategy.avalanche
    extra_monthly_payment: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    lump_sum_payment: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    start_date: date | None = None


class PayoffAccountSummary(BaseModel):
    debt_account_id: int
    name: str
    payoff_date: date
    months_to_payoff: int
    total_interest: MoneyDecimal
    total_paid: MoneyDecimal


class PayoffSchedulePoint(BaseModel):
    month_index: int
    month_date: date
    total_balance: MoneyDecimal
    total_interest_paid: MoneyDecimal
    total_principal_paid: MoneyDecimal
    balances_by_debt: dict[int, MoneyDecimal]


class PayoffSimulationResponse(BaseModel):
    strategy: PayoffStrategy
    debt_free_date: date | None = None
    months_to_debt_free: int
    total_interest: MoneyDecimal
    total_paid: MoneyDecimal
    accounts: list[PayoffAccountSummary]
    timeline: list[PayoffSchedulePoint]


class PayoffComparisonResponse(BaseModel):
    avalanche: PayoffSimulationResponse
    snowball: PayoffSimulationResponse
    interest_saved_by_avalanche: MoneyDecimal
    months_saved_by_avalanche: int


class CashflowProjectionPoint(BaseModel):
    projection_date: date
    asset_account_id: int
    projected_balance: MoneyDecimal
    delta: MoneyDecimal
    events: list[str]
    is_negative: bool


class CashflowForecastResponse(BaseModel):
    start_date: date
    end_date: date
    has_negative_balance_warning: bool
    lowest_balance: MoneyDecimal
    lowest_balance_date: date | None = None
    points: list[CashflowProjectionPoint]


class DashboardSummaryResponse(BaseModel):
    total_debt: MoneyDecimal
    total_assets: MoneyDecimal
    net_worth: MoneyDecimal
    total_min_monthly_debt_payment: MoneyDecimal
    weighted_avg_apr: AprDecimal
    active_debt_count: int
    asset_account_count: int
    upcoming_cashflows_count: int
    estimated_debt_free_date: date | None = None


# Canonical Milestone 2 & 3 schemas registered in OpenAPI components.schemas
# so backend engines and frontend SPA share one locked schema contract.
CANONICAL_OPENAPI_SCHEMAS: tuple[tuple[type[BaseModel], Literal["validation", "serialization"]], ...] = (
    (DebtAccountCreate, "validation"),
    (DebtAccountUpdate, "validation"),
    (DebtAccountResponse, "serialization"),
    (DebtPaymentCreate, "validation"),
    (DebtPaymentResponse, "serialization"),
    (AssetAccountCreate, "validation"),
    (AssetAccountUpdate, "validation"),
    (AssetAccountResponse, "serialization"),
    (ScheduledCashflowCreate, "validation"),
    (ScheduledCashflowUpdate, "validation"),
    (ScheduledCashflowResponse, "serialization"),
    (CashflowLedgerCreate, "validation"),
    (CashflowLedgerResponse, "serialization"),
    (UserDataExport, "serialization"),
    (PayoffSimulationRequest, "validation"),
    (PayoffAccountSummary, "serialization"),
    (PayoffSchedulePoint, "serialization"),
    (PayoffSimulationResponse, "serialization"),
    (PayoffComparisonResponse, "serialization"),
    (CashflowProjectionPoint, "serialization"),
    (CashflowForecastResponse, "serialization"),
    (DashboardSummaryResponse, "serialization"),
)
