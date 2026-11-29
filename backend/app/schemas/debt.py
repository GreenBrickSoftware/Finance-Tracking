from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import AprDecimal, DebtCategory, MoneyDecimal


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


class DebtPaymentUpdate(BaseModel):
    amount: MoneyDecimal | None = Field(default=None, gt=Decimal("0.00"))
    payment_date: date | None = None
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
