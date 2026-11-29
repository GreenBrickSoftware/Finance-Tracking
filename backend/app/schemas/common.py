from datetime import datetime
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
)


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def quantize_apr(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


MoneyDecimal = Annotated[
    Decimal,
    AfterValidator(quantize_money),
    PlainSerializer(lambda v: float(v), return_type=float, when_used="json"),
]

AprDecimal = Annotated[
    Decimal,
    AfterValidator(quantize_apr),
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
    mortgage = "mortgage"


class AssetAccountType(StrEnum):
    checking = "checking"
    savings = "savings"
    investment = "investment"
    property = "property"


class AssetSubtype(StrEnum):
    retirement_401k = "401k"
    ira = "ira"
    roth_ira = "roth_ira"
    brokerage = "brokerage"
    primary_home = "primary_home"
    rental_property = "rental_property"
    real_estate = "real_estate"


INVESTMENT_SUBTYPES: frozenset[AssetSubtype] = frozenset(
    {
        AssetSubtype.retirement_401k,
        AssetSubtype.ira,
        AssetSubtype.roth_ira,
        AssetSubtype.brokerage,
    }
)

PROPERTY_SUBTYPES: frozenset[AssetSubtype] = frozenset(
    {
        AssetSubtype.primary_home,
        AssetSubtype.rental_property,
        AssetSubtype.real_estate,
    }
)


class CashflowType(StrEnum):
    deposit = "deposit"
    debit = "debit"
    transfer = "transfer"


class CashflowFrequency(StrEnum):
    one_time = "one_time"
    weekly = "weekly"
    bi_weekly = "bi_weekly"
    semi_monthly = "semi_monthly"
    monthly = "monthly"
    quarterly = "quarterly"
    annually = "annually"


class PayoffStrategy(StrEnum):
    minimums_only = "minimums_only"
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
