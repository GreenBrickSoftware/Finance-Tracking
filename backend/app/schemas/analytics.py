from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

from app.schemas.common import AprDecimal, MoneyDecimal, PayoffStrategy


class DebtSummaryResponse(BaseModel):
    total_debt: MoneyDecimal
    weighted_avg_apr: AprDecimal
    total_monthly_minimums: MoneyDecimal
    total_credit_balance: MoneyDecimal
    total_credit_limit: MoneyDecimal
    credit_utilization_pct: MoneyDecimal
    active_debt_count: int
    total_debt_count: int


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
    interest_saved_vs_minimums: MoneyDecimal = Decimal("0.00")
    months_saved_vs_minimums: int = 0
    capped_at_max_months: bool = False
    accounts: list[PayoffAccountSummary]
    timeline: list[PayoffSchedulePoint]


class PayoffComparisonResponse(BaseModel):
    minimums_only: PayoffSimulationResponse
    avalanche: PayoffSimulationResponse
    snowball: PayoffSimulationResponse
    interest_saved_by_avalanche: MoneyDecimal
    months_saved_by_avalanche: int
    interest_saved_avalanche_vs_minimums: MoneyDecimal
    interest_saved_snowball_vs_minimums: MoneyDecimal
    months_saved_avalanche_vs_minimums: int
    months_saved_snowball_vs_minimums: int


class CashflowProjectionPoint(BaseModel):
    projection_date: date
    asset_account_id: int
    projected_balance: MoneyDecimal
    delta: MoneyDecimal
    events: list[str]
    is_negative: bool
    is_low_balance: bool = False


class CashflowForecastResponse(BaseModel):
    start_date: date
    end_date: date
    starting_liquid_balance: MoneyDecimal
    has_negative_balance_warning: bool
    has_low_balance_warning: bool
    low_balance_threshold: MoneyDecimal
    lowest_balance: MoneyDecimal
    lowest_balance_date: date | None = None
    negative_balance_dates: list[date]
    low_balance_dates: list[date]
    points: list[CashflowProjectionPoint]


class DashboardSummaryResponse(BaseModel):
    total_debt: MoneyDecimal
    liquid_assets: MoneyDecimal
    investment_assets: MoneyDecimal
    total_assets: MoneyDecimal
    net_worth: MoneyDecimal
    total_min_monthly_debt_payment: MoneyDecimal
    weighted_avg_apr: AprDecimal
    credit_utilization_pct: MoneyDecimal
    active_debt_count: int
    asset_account_count: int
    upcoming_cashflows_count: int
    upcoming_14d_obligations_amount: MoneyDecimal = Decimal("0.00")
    estimated_debt_free_date: date | None = None
