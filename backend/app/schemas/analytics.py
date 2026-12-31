import calendar
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import AprDecimal, DebtCategory, MoneyDecimal, PayoffStrategy

PlanStrategy = Literal["avalanche", "snowball"]
PlanStatus = Literal["ahead", "on_track", "behind"]


def _parse_goal_date_input(value: Any) -> date | None:
    """Accept either YYYY-MM-DD or YYYY-MM (normalized to the last day of that month)."""
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) == 7 and cleaned[4] == "-":
            try:
                year_str, month_str = cleaned.split("-")
                year = int(year_str)
                month = int(month_str)
                last_day = calendar.monthrange(year, month)[1]
                return date(year, month, last_day)
            except (ValueError, calendar.IllegalMonthError) as exc:
                raise ValueError(
                    "goal_date must be a valid YYYY-MM or YYYY-MM-DD date"
                ) from exc
        try:
            return date.fromisoformat(cleaned)
        except ValueError as exc:
            raise ValueError(
                "goal_date must be a valid YYYY-MM or YYYY-MM-DD date"
            ) from exc
    raise ValueError("goal_date must be a valid YYYY-MM or YYYY-MM-DD date")


class DebtSummaryResponse(BaseModel):
    total_debt: MoneyDecimal
    weighted_avg_apr: AprDecimal
    total_monthly_minimums: MoneyDecimal
    total_credit_balance: MoneyDecimal
    total_credit_limit: MoneyDecimal
    credit_utilization_pct: MoneyDecimal
    active_debt_count: int
    total_debt_count: int
    estimated_monthly_debt_charges: MoneyDecimal = Decimal("0.00")


class PayoffSimulationRequest(BaseModel):
    strategy: PayoffStrategy = PayoffStrategy.avalanche
    extra_monthly_payment: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    lump_sum_payment: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    start_date: date | None = None
    goal_date: date | None = None
    include_estimated_charges: bool = True

    @field_validator("goal_date", mode="before")
    @classmethod
    def validate_goal_date(cls, value: Any) -> date | None:
        return _parse_goal_date_input(value)


class PayoffAccountSummary(BaseModel):
    debt_account_id: int
    name: str
    payoff_date: date
    months_to_payoff: int
    total_interest: MoneyDecimal
    total_paid: MoneyDecimal
    total_estimated_charges: MoneyDecimal = Decimal("0.00")


class PayoffOrderStep(BaseModel):
    priority: int
    debt_account_id: int
    name: str
    initial_balance: MoneyDecimal
    apr: AprDecimal
    min_payment: MoneyDecimal
    target_payoff_month: int
    target_payoff_date: date | None = None
    total_interest: MoneyDecimal
    total_paid: MoneyDecimal
    focus_start_month: int = 1
    rollover_amount: MoneyDecimal = Decimal("0.00")
    focused_monthly_payment: MoneyDecimal = Decimal("0.00")


class PayoffSchedulePoint(BaseModel):
    month_index: int
    month_date: date
    total_balance: MoneyDecimal
    total_interest_paid: MoneyDecimal
    total_principal_paid: MoneyDecimal
    total_estimated_charges: MoneyDecimal = Decimal("0.00")
    balances_by_debt: dict[int, MoneyDecimal]


class GoalDateSolution(BaseModel):
    strategy: PlanStrategy
    goal_date: date
    target_months: int
    is_feasible: bool
    already_achievable_with_minimums: bool = False
    total_monthly_minimums: MoneyDecimal
    required_extra_monthly_payment: MoneyDecimal
    required_monthly_payment: MoneyDecimal
    projected_debt_free_date: date | None = None
    projected_months_to_debt_free: int = 0
    message: str | None = None


class PayoffSimulationResponse(BaseModel):
    strategy: PayoffStrategy
    debt_free_date: date | None = None
    months_to_debt_free: int
    total_interest: MoneyDecimal
    total_paid: MoneyDecimal
    total_estimated_charges: MoneyDecimal = Decimal("0.00")
    include_estimated_charges: bool = True
    interest_saved_vs_minimums: MoneyDecimal = Decimal("0.00")
    months_saved_vs_minimums: int = 0
    capped_at_max_months: bool = False
    accounts: list[PayoffAccountSummary]
    payoff_order: list[PayoffOrderStep] = Field(default_factory=list)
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
    goal_solution: GoalDateSolution | None = None


class PayoffPlanSchedulePoint(BaseModel):
    month: str
    month_index: int
    month_date: date
    planned_monthly_payment: MoneyDecimal
    planned_cumulative_paid: MoneyDecimal
    planned_remaining_balance: MoneyDecimal
    planned_cumulative_interest: MoneyDecimal
    planned_cumulative_principal: MoneyDecimal


class PayoffPlanUpsertRequest(BaseModel):
    strategy: PlanStrategy = "avalanche"
    goal_date: date | None = None
    extra_monthly_payment: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    lump_sum_payment: MoneyDecimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    plan_start_date: date | None = None
    include_estimated_charges: bool = True

    @field_validator("goal_date", mode="before")
    @classmethod
    def validate_goal_date(cls, value: Any) -> date | None:
        return _parse_goal_date_input(value)


class PayoffPlanResponse(BaseModel):
    id: int
    user_id: int
    strategy: PlanStrategy
    goal_date: date | None = None
    extra_monthly_payment: MoneyDecimal
    target_monthly_payment: MoneyDecimal
    baseline_total_debt: MoneyDecimal
    plan_start_date: date
    projected_debt_free_date: date | None = None
    projected_months_to_debt_free: int
    projected_total_interest: MoneyDecimal
    projected_total_paid: MoneyDecimal
    payoff_order: list[PayoffOrderStep]
    monthly_schedule: list[PayoffPlanSchedulePoint]
    created_at: datetime
    updated_at: datetime


class PlanActualMonthPoint(BaseModel):
    month: str
    planned_balance: MoneyDecimal | None = None
    actual_balance: MoneyDecimal
    planned_cumulative_paid: MoneyDecimal | None = None
    actual_cumulative_paid: MoneyDecimal
    actual_monthly_paid: MoneyDecimal
    planned_monthly_payment: MoneyDecimal | None = None


class PayoffPlanComparisonResponse(BaseModel):
    plan_id: int
    strategy: PlanStrategy
    plan_start_date: date
    goal_date: date | None = None
    as_of_date: date
    target_monthly_payment: MoneyDecimal
    baseline_total_debt: MoneyDecimal
    planned_paid_to_date: MoneyDecimal
    actual_paid_to_date: MoneyDecimal
    payment_variance: MoneyDecimal
    planned_remaining_balance: MoneyDecimal
    actual_remaining_balance: MoneyDecimal
    balance_variance: MoneyDecimal
    status: PlanStatus
    series: list[PlanActualMonthPoint]


class CashflowProjectionPoint(BaseModel):
    projection_date: date
    asset_account_id: int
    projected_balance: MoneyDecimal
    delta: MoneyDecimal
    events: list[str]
    debt_charges_delta: MoneyDecimal = Decimal("0.00")
    debt_charge_events: list[str] = Field(default_factory=list)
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
    projected_debt_charges_total: MoneyDecimal = Decimal("0.00")
    estimated_monthly_debt_charges: MoneyDecimal = Decimal("0.00")
    points: list[CashflowProjectionPoint]


class CashflowForecastDefaultsResponse(BaseModel):
    asset_ids: list[int] | None = None


class CashflowForecastDefaultsUpdate(BaseModel):
    asset_ids: list[int] | None = Field(...)

    @field_validator("asset_ids", mode="before")
    @classmethod
    def reject_booleans_in_asset_ids(cls, value: Any) -> Any:
        if isinstance(value, list):
            for item in value:
                if isinstance(item, bool):
                    raise ValueError("asset_ids must contain positive integer account IDs")
        return value

    @field_validator("asset_ids")
    @classmethod
    def validate_asset_ids(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        if len(value) == 0:
            raise ValueError(
                "asset_ids must contain at least one account ID, or be null to use all liquid checking and savings accounts"
            )
        deduped: list[int] = []
        seen: set[int] = set()
        for account_id in value:
            if account_id <= 0:
                raise ValueError("asset_ids must contain positive integer account IDs")
            if account_id not in seen:
                seen.add(account_id)
                deduped.append(account_id)
        return deduped


class DashboardSummaryResponse(BaseModel):
    total_debt: MoneyDecimal
    liquid_assets: MoneyDecimal
    investment_assets: MoneyDecimal
    property_total: MoneyDecimal = Decimal("0.00")
    mortgage_debt: MoneyDecimal = Decimal("0.00")
    home_equity: MoneyDecimal = Decimal("0.00")
    total_assets: MoneyDecimal
    net_worth: MoneyDecimal
    total_min_monthly_debt_payment: MoneyDecimal
    weighted_avg_apr: AprDecimal
    credit_utilization_pct: MoneyDecimal
    active_debt_count: int
    asset_account_count: int
    upcoming_cashflows_count: int
    upcoming_14d_obligations_amount: MoneyDecimal = Decimal("0.00")
    estimated_monthly_debt_charges: MoneyDecimal = Decimal("0.00")
    estimated_debt_free_date: date | None = None


class HistoricalMonthPoint(BaseModel):
    month: str
    ending_debt_balance: MoneyDecimal
    payments: MoneyDecimal
    charges: MoneyDecimal
    interest: MoneyDecimal
    fees: MoneyDecimal
    adjustments: MoneyDecimal
    net_balance_change: MoneyDecimal


class HistoricalDebtSummary(BaseModel):
    debt_account_id: int
    name: str
    category: DebtCategory
    is_active: bool
    starting_balance: MoneyDecimal
    ending_balance: MoneyDecimal
    current_balance: MoneyDecimal
    total_payments: MoneyDecimal
    total_charges: MoneyDecimal
    total_interest: MoneyDecimal
    total_fees: MoneyDecimal
    total_adjustments: MoneyDecimal
    net_balance_change: MoneyDecimal


class HistoricalReportResponse(BaseModel):
    from_month: str
    to_month: str
    months: list[HistoricalMonthPoint]
    total_payments: MoneyDecimal
    total_charges: MoneyDecimal
    total_interest: MoneyDecimal
    total_fees: MoneyDecimal
    total_adjustments: MoneyDecimal
    current_total_debt: MoneyDecimal
    current_total_assets: MoneyDecimal
    current_liquid_assets: MoneyDecimal
    current_investment_assets: MoneyDecimal
    current_property_total: MoneyDecimal
    current_net_worth: MoneyDecimal
    debts: list[HistoricalDebtSummary]
