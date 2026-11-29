from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas.analytics import (
    CashflowForecastResponse,
    CashflowProjectionPoint,
    DashboardSummaryResponse,
    DebtSummaryResponse,
    PayoffAccountSummary,
    PayoffComparisonResponse,
    PayoffSchedulePoint,
    PayoffSimulationRequest,
    PayoffSimulationResponse,
)
from app.schemas.cashflow import (
    AssetAccountBase,
    AssetAccountCreate,
    AssetAccountResponse,
    AssetAccountUpdate,
    AssetBalanceUpdate,
    CashflowExecuteRequest,
    CashflowExecuteResponse,
    CashflowLedgerCreate,
    CashflowLedgerResponse,
    ScheduledCashflowBase,
    ScheduledCashflowCreate,
    ScheduledCashflowResponse,
    ScheduledCashflowUpdate,
)
from app.schemas.common import (
    AprDecimal,
    AssetAccountType,
    AssetSubtype,
    AuthConfigResponse,
    CashflowFrequency,
    CashflowType,
    DebtCategory,
    HealthResponse,
    MessageResponse,
    MoneyDecimal,
    PasswordChangeRequest,
    PayoffStrategy,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
    quantize_apr,
    quantize_money,
)
from app.schemas.debt import (
    DebtAccountBase,
    DebtAccountCreate,
    DebtAccountResponse,
    DebtAccountUpdate,
    DebtPaymentCreate,
    DebtPaymentResponse,
    DebtPaymentUpdate,
)


class UserDataExport(BaseModel):
    exported_at: datetime
    user: UserResponse
    debt_accounts: list[DebtAccountResponse]
    debt_payments: list[DebtPaymentResponse]
    asset_accounts: list[AssetAccountResponse]
    scheduled_cashflows: list[ScheduledCashflowResponse]
    cashflow_ledger: list[CashflowLedgerResponse]


# Canonical Milestone 1, 2, & 3 schemas registered in OpenAPI components.schemas
# so backend engines and frontend SPA share one locked schema contract.
CANONICAL_OPENAPI_SCHEMAS: tuple[tuple[type[BaseModel], Literal["validation", "serialization"]], ...] = (
    (DebtAccountCreate, "validation"),
    (DebtAccountUpdate, "validation"),
    (DebtAccountResponse, "serialization"),
    (DebtPaymentCreate, "validation"),
    (DebtPaymentUpdate, "validation"),
    (DebtPaymentResponse, "serialization"),
    (AssetAccountCreate, "validation"),
    (AssetAccountUpdate, "validation"),
    (AssetBalanceUpdate, "validation"),
    (AssetAccountResponse, "serialization"),
    (ScheduledCashflowCreate, "validation"),
    (ScheduledCashflowUpdate, "validation"),
    (ScheduledCashflowResponse, "serialization"),
    (CashflowLedgerCreate, "validation"),
    (CashflowLedgerResponse, "serialization"),
    (CashflowExecuteRequest, "validation"),
    (CashflowExecuteResponse, "serialization"),
    (UserDataExport, "serialization"),
    (DebtSummaryResponse, "serialization"),
    (PayoffSimulationRequest, "validation"),
    (PayoffAccountSummary, "serialization"),
    (PayoffSchedulePoint, "serialization"),
    (PayoffSimulationResponse, "serialization"),
    (PayoffComparisonResponse, "serialization"),
    (CashflowProjectionPoint, "serialization"),
    (CashflowForecastResponse, "serialization"),
    (DashboardSummaryResponse, "serialization"),
)

__all__ = [
    "AprDecimal",
    "AssetAccountBase",
    "AssetAccountCreate",
    "AssetAccountResponse",
    "AssetAccountType",
    "AssetAccountUpdate",
    "AssetBalanceUpdate",
    "AssetSubtype",
    "AuthConfigResponse",
    "CANONICAL_OPENAPI_SCHEMAS",
    "CashflowExecuteRequest",
    "CashflowExecuteResponse",
    "CashflowForecastResponse",
    "CashflowFrequency",
    "CashflowLedgerCreate",
    "CashflowLedgerResponse",
    "CashflowProjectionPoint",
    "CashflowType",
    "DashboardSummaryResponse",
    "DebtAccountBase",
    "DebtAccountCreate",
    "DebtAccountResponse",
    "DebtAccountUpdate",
    "DebtCategory",
    "DebtPaymentCreate",
    "DebtPaymentResponse",
    "DebtPaymentUpdate",
    "DebtSummaryResponse",
    "HealthResponse",
    "MessageResponse",
    "MoneyDecimal",
    "PasswordChangeRequest",
    "PayoffAccountSummary",
    "PayoffComparisonResponse",
    "PayoffSchedulePoint",
    "PayoffSimulationRequest",
    "PayoffSimulationResponse",
    "PayoffStrategy",
    "ScheduledCashflowBase",
    "ScheduledCashflowCreate",
    "ScheduledCashflowResponse",
    "ScheduledCashflowUpdate",
    "UserDataExport",
    "UserLoginRequest",
    "UserRegisterRequest",
    "UserResponse",
    "quantize_apr",
    "quantize_money",
]
