from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import StrEnum
import re
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    PlainSerializer,
    field_validator,
)


MAX_MONEY_MAGNITUDE = Decimal("999999999999.99")
MAX_APR_MAGNITUDE = Decimal("999.999")


def quantize_money(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise ValueError("Monetary value must be finite")
    if abs(value) > MAX_MONEY_MAGNITUDE:
        raise ValueError(f"Monetary value exceeds allowed limit ({MAX_MONEY_MAGNITUDE})")
    try:
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("Invalid monetary value") from exc


def quantize_apr(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise ValueError("APR value must be finite")
    if abs(value) > MAX_APR_MAGNITUDE:
        raise ValueError(f"APR value exceeds allowed limit ({MAX_APR_MAGNITUDE})")
    try:
        return value.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("Invalid APR value") from exc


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

ACCOUNT_LAST4_PATTERN = r"^[0-9]{4}$"
_ACCOUNT_LAST4_RE = re.compile(ACCOUNT_LAST4_PATTERN)
ACCOUNT_NOTES_MAX_LENGTH = 1000


def normalize_account_last4(value: Any) -> str | None:
    """Validate optional 4 ASCII digits (0-9); normalize blank/whitespace to None."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("account_last4 must be a 4-digit string (0-9)")
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _ACCOUNT_LAST4_RE.fullmatch(cleaned):
        raise ValueError("account_last4 must be exactly 4 digits (0-9)")
    return cleaned


def normalize_account_notes(value: Any) -> str | None:
    """Trim optional account notes; normalize blank/whitespace to None and enforce max length."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("notes must be a string")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > ACCOUNT_NOTES_MAX_LENGTH:
        raise ValueError(f"notes must be at most {ACCOUNT_NOTES_MAX_LENGTH} characters")
    return cleaned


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


class DebtEntryType(StrEnum):
    payment = "payment"
    charge = "charge"
    interest_charge = "interest_charge"
    fee = "fee"
    adjustment = "adjustment"


class AssetAccountType(StrEnum):
    checking = "checking"
    savings = "savings"
    investment = "investment"
    annuity = "annuity"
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


class BankTransactionType(StrEnum):
    debit = "debit"
    credit = "credit"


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


class UserRole(StrEnum):
    owner = "owner"
    full = "full"
    read_only = "read_only"


class MemberRole(StrEnum):
    full = "full"
    read_only = "read_only"


class WorkspaceInviteStatus(StrEnum):
    pending = "pending"
    accepted = "accepted"
    revoked = "revoked"
    expired = "expired"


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
    role: UserRole = UserRole.owner
    workspace_owner_id: int | None = None
    created_at: datetime


class WorkspaceMemberCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    role: MemberRole = MemberRole.read_only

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


class WorkspaceMemberUpdateRequest(BaseModel):
    role: MemberRole | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def validate_optional_password_not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("Password cannot be blank or whitespace only")
        return v


class WorkspaceInviteCreateRequest(BaseModel):
    email: EmailStr
    role: MemberRole = MemberRole.read_only
    expires_in_days: int = Field(default=7, ge=1, le=30)
    send_email: bool = True


class WorkspaceInviteResponse(BaseModel):
    id: int
    email: EmailStr
    role: MemberRole
    status: WorkspaceInviteStatus
    expires_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class WorkspaceInviteCreateResponse(WorkspaceInviteResponse):
    invite_token: str
    invite_url: str
    email_sent: bool = False
    email_error: str | None = None


class WorkspaceInvitePublicResponse(BaseModel):
    email: EmailStr
    role: MemberRole
    workspace_owner_username: str
    expires_at: datetime


class WorkspaceInviteAcceptRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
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


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("New password cannot be blank or whitespace only")
        return v
