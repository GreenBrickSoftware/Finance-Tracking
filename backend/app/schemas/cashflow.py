from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import (
    AssetAccountType,
    AssetSubtype,
    CashflowFrequency,
    CashflowType,
    MoneyDecimal,
)
from app.schemas.debt import DebtAccountResponse, DebtPaymentResponse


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


class AssetBalanceUpdate(BaseModel):
    balance: MoneyDecimal


class AssetAccountResponse(AssetAccountBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    updated_at: datetime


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
        if self.is_active and self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        return self


class ScheduledCashflowCreate(ScheduledCashflowBase):
    @model_validator(mode="after")
    def validate_create_dates(self) -> "ScheduledCashflowCreate":
        if self.end_date is not None and self.end_date < self.next_date:
            raise ValueError("end_date cannot be earlier than next_date")
        return self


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


class CashflowExecuteRequest(BaseModel):
    posted_date: date | None = None
    amount: MoneyDecimal | None = Field(default=None, gt=Decimal("0.00"))


class CashflowExecuteResponse(BaseModel):
    ledger_entry: CashflowLedgerResponse
    scheduled_cashflow: ScheduledCashflowResponse
    asset_account: AssetAccountResponse
    debt_payment: DebtPaymentResponse | None = None
    debt_account: DebtAccountResponse | None = None
