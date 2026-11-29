from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import AssetAccount, DebtAccount, ScheduledCashflow, User
from app.schemas.analytics import (
    CashflowForecastResponse,
    DashboardSummaryResponse,
    DebtSummaryResponse,
    PayoffComparisonResponse,
    PayoffSimulationRequest,
)
from app.services.forecast_engine import compute_cashflow_forecast, compute_dashboard_summary
from app.services.payoff_engine import compare_payoff_strategies, compute_debt_summary

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/debt-summary", response_model=DebtSummaryResponse)
def get_debt_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DebtSummaryResponse:
    """Return Total Debt, Weighted Average APR, Monthly Minimums, and Aggregate Credit Utilization %."""
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == current_user.id)
            .order_by(DebtAccount.id.asc())
        )
    )
    return compute_debt_summary(debts)


@router.post("/payoff-simulation", response_model=PayoffComparisonResponse)
def run_payoff_simulation(
    payload: PayoffSimulationRequest = Body(default_factory=PayoffSimulationRequest),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PayoffComparisonResponse:
    """Compare Minimums-Only vs. Debt Avalanche vs. Debt Snowball payoff schedules."""
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == current_user.id)
            .order_by(DebtAccount.id.asc())
        )
    )
    return compare_payoff_strategies(
        debts,
        extra_monthly_payment=payload.extra_monthly_payment,
        lump_sum_payment=payload.lump_sum_payment,
        start_date=payload.start_date,
    )


@router.get("/cashflow-forecast", response_model=CashflowForecastResponse)
def get_cashflow_forecast(
    days: int = Query(default=90, ge=1, le=365),
    start_date: date | None = Query(default=None),
    low_balance_threshold: Decimal = Query(default=Decimal("0.00"), ge=Decimal("0.00")),
    asset_account_id: int | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CashflowForecastResponse:
    """Return a day-by-day liquid balance projection (30/60/90 days) without double-counting linked debts."""
    assets = list(
        db.scalars(
            select(AssetAccount)
            .where(AssetAccount.user_id == current_user.id)
            .order_by(AssetAccount.id.asc())
        )
    )
    if asset_account_id is not None and not any(a.id == asset_account_id for a in assets):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Asset account not found",
        )

    cashflows = list(
        db.scalars(
            select(ScheduledCashflow)
            .where(ScheduledCashflow.user_id == current_user.id)
            .order_by(ScheduledCashflow.id.asc())
        )
    )
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == current_user.id)
            .order_by(DebtAccount.id.asc())
        )
    )

    return compute_cashflow_forecast(
        assets,
        cashflows,
        debts,
        days=days,
        start_date=start_date,
        low_balance_threshold=low_balance_threshold,
        asset_account_id=asset_account_id,
    )


@router.get("/dashboard", response_model=DashboardSummaryResponse)
@router.get("/dashboard-summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardSummaryResponse:
    """Return Net Worth ((Checking + Savings) + Investments - Total Debt), 14-day obligations, and KPIs."""
    assets = list(
        db.scalars(
            select(AssetAccount)
            .where(AssetAccount.user_id == current_user.id)
            .order_by(AssetAccount.id.asc())
        )
    )
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == current_user.id)
            .order_by(DebtAccount.id.asc())
        )
    )
    cashflows = list(
        db.scalars(
            select(ScheduledCashflow)
            .where(ScheduledCashflow.user_id == current_user.id)
            .order_by(ScheduledCashflow.id.asc())
        )
    )
    return compute_dashboard_summary(assets, debts, cashflows)
