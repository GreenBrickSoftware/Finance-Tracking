from datetime import date
from decimal import Decimal
import json

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_workspace_owner_id, require_writer
from app.database import get_db
from app.models import (
    AssetAccount,
    DebtAccount,
    DebtPayment,
    PayoffPlan,
    ScheduledCashflow,
    ScheduledDebtCharge,
    User,
    utcnow,
)
from app.schemas.analytics import (
    CashflowForecastDefaultsResponse,
    CashflowForecastDefaultsUpdate,
    CashflowForecastResponse,
    DashboardSummaryResponse,
    DebtSummaryResponse,
    HistoricalReportResponse,
    PayoffComparisonResponse,
    PayoffPlanComparisonResponse,
    PayoffPlanResponse,
    PayoffPlanUpsertRequest,
    PayoffSimulationRequest,
)
from app.schemas.common import MessageResponse, PayoffStrategy, quantize_money
from app.services.audit_service import record_audit
from app.services.forecast_engine import compute_cashflow_forecast, compute_dashboard_summary
from app.services.report_service import compute_historical_report
from app.services.payoff_engine import (
    ZERO,
    build_plan_monthly_schedule,
    compare_payoff_strategies,
    compute_debt_summary,
    compute_plan_vs_actual,
    plan_model_to_response,
    serialize_plan_snapshot,
    simulate_payoff,
    solve_goal_date_payoff,
)

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/debt-summary", response_model=DebtSummaryResponse)
def get_debt_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DebtSummaryResponse:
    """Return Total Debt, Weighted Average APR, Monthly Minimums, Credit Utilization %, and Estimated Monthly Debt Charges."""
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == get_workspace_owner_id(current_user))
            .order_by(DebtAccount.id.asc())
        )
    )
    scheduled_charges = list(
        db.scalars(
            select(ScheduledDebtCharge)
            .where(ScheduledDebtCharge.user_id == get_workspace_owner_id(current_user))
            .order_by(ScheduledDebtCharge.id.asc())
        )
    )
    return compute_debt_summary(debts, scheduled_charges=scheduled_charges)


@router.post("/payoff-simulation", response_model=PayoffComparisonResponse)
def run_payoff_simulation(
    payload: PayoffSimulationRequest = Body(default_factory=PayoffSimulationRequest),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PayoffComparisonResponse:
    """Compare Minimums-Only vs. Debt Avalanche vs. Debt Snowball payoff schedules (with optional Goal-Date solver)."""
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == get_workspace_owner_id(current_user))
            .order_by(DebtAccount.id.asc())
        )
    )
    scheduled_charges = list(
        db.scalars(
            select(ScheduledDebtCharge)
            .where(ScheduledDebtCharge.user_id == get_workspace_owner_id(current_user))
            .order_by(ScheduledDebtCharge.id.asc())
        )
    )
    try:
        return compare_payoff_strategies(
            debts,
            strategy=payload.strategy,
            extra_monthly_payment=payload.extra_monthly_payment,
            lump_sum_payment=payload.lump_sum_payment,
            start_date=payload.start_date,
            goal_date=payload.goal_date,
            scheduled_charges=scheduled_charges,
            include_estimated_charges=payload.include_estimated_charges,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.get("/payoff-plan", response_model=PayoffPlanResponse | None)
def get_active_payoff_plan(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PayoffPlanResponse | None:
    """Fetch the authenticated user's currently saved active payoff plan (or null if none saved)."""
    plan = db.scalar(
        select(PayoffPlan).where(PayoffPlan.user_id == get_workspace_owner_id(current_user))
    )
    if plan is None:
        return None
    return plan_model_to_response(plan)


@router.put("/payoff-plan", response_model=PayoffPlanResponse)
def upsert_active_payoff_plan(
    payload: PayoffPlanUpsertRequest,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> PayoffPlanResponse:
    """Create or replace the authenticated user's persistent active payoff plan."""
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == get_workspace_owner_id(current_user))
            .order_by(DebtAccount.id.asc())
        )
    )
    scheduled_charges = list(
        db.scalars(
            select(ScheduledDebtCharge)
            .where(ScheduledDebtCharge.user_id == get_workspace_owner_id(current_user))
            .order_by(ScheduledDebtCharge.id.asc())
        )
    )
    active_payable = [
        d for d in debts if d.is_active and quantize_money(Decimal(str(d.balance))) > ZERO
    ]
    if not active_payable:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one active debt with a positive balance is required to save a payoff plan.",
        )

    plan_start = payload.plan_start_date or date.today()
    strategy_enum = PayoffStrategy(payload.strategy)
    baseline_total_debt = quantize_money(
        sum((quantize_money(Decimal(str(d.balance))) for d in active_payable), ZERO)
    )
    total_minimums = quantize_money(
        sum((quantize_money(Decimal(str(d.min_payment))) for d in active_payable), ZERO)
    )

    if payload.goal_date is not None:
        try:
            solution, sim = solve_goal_date_payoff(
                active_payable,
                strategy=strategy_enum,
                goal_date=payload.goal_date,
                lump_sum_payment=payload.lump_sum_payment,
                start_date=plan_start,
                scheduled_charges=scheduled_charges,
                include_estimated_charges=payload.include_estimated_charges,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        extra_monthly = solution.required_extra_monthly_payment
        target_monthly = solution.required_monthly_payment
    else:
        extra_monthly = payload.extra_monthly_payment
        target_monthly = quantize_money(total_minimums + extra_monthly)
        sim = simulate_payoff(
            active_payable,
            strategy=strategy_enum,
            extra_monthly_payment=extra_monthly,
            lump_sum_payment=payload.lump_sum_payment,
            start_date=plan_start,
            scheduled_charges=scheduled_charges,
            include_estimated_charges=payload.include_estimated_charges,
        )

    monthly_schedule = build_plan_monthly_schedule(sim)
    snapshot_json = serialize_plan_snapshot(sim, monthly_schedule)
    now = utcnow()

    existing = db.scalar(
        select(PayoffPlan).where(PayoffPlan.user_id == get_workspace_owner_id(current_user))
    )
    if existing is None:
        plan = PayoffPlan(
            user_id=get_workspace_owner_id(current_user),
            strategy=payload.strategy,
            goal_date=payload.goal_date,
            extra_monthly_payment=extra_monthly,
            target_monthly_payment=target_monthly,
            baseline_total_debt=baseline_total_debt,
            plan_start_date=plan_start,
            plan_snapshot_json=snapshot_json,
            created_at=now,
            updated_at=now,
        )
        db.add(plan)
    else:
        plan = existing
        plan.strategy = payload.strategy
        plan.goal_date = payload.goal_date
        plan.extra_monthly_payment = extra_monthly
        plan.target_monthly_payment = target_monthly
        plan.baseline_total_debt = baseline_total_debt
        plan.plan_start_date = plan_start
        plan.plan_snapshot_json = snapshot_json
        plan.updated_at = now
        db.add(plan)

    db.flush()
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="payoff_plan.saved",
        entity_type="payoff_plan",
        entity_id=plan.id,
        summary=f"Saved {plan.strategy} payoff plan (${plan.target_monthly_payment:.2f}/mo)",
    )
    db.commit()
    db.refresh(plan)
    return plan_model_to_response(plan)


@router.delete("/payoff-plan", response_model=MessageResponse)
def delete_active_payoff_plan(
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Clear the authenticated user's active payoff plan."""
    plan = db.scalar(
        select(PayoffPlan).where(PayoffPlan.user_id == get_workspace_owner_id(current_user))
    )
    if plan is not None:
        plan_id = plan.id
        db.delete(plan)
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="payoff_plan.deleted",
            entity_type="payoff_plan",
            entity_id=plan_id,
            summary="Cleared active payoff plan",
        )
        db.commit()
    return MessageResponse(detail="Active payoff plan cleared")


@router.get("/payoff-plan/comparison", response_model=PayoffPlanComparisonResponse)
def get_payoff_plan_comparison(
    as_of_date: date | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PayoffPlanComparisonResponse:
    """Compare the saved payoff plan against historical debt_payments and live debt balances."""
    plan = db.scalar(
        select(PayoffPlan).where(PayoffPlan.user_id == get_workspace_owner_id(current_user))
    )
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active payoff plan found",
        )

    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == get_workspace_owner_id(current_user))
            .order_by(DebtAccount.id.asc())
        )
    )
    payments = list(
        db.scalars(
            select(DebtPayment)
            .where(DebtPayment.user_id == get_workspace_owner_id(current_user))
            .order_by(DebtPayment.payment_date.asc(), DebtPayment.id.asc())
        )
    )
    return compute_plan_vs_actual(
        plan,
        debts,
        payments,
        as_of_date=as_of_date,
    )


def _get_workspace_owner(db: Session, current_user: User) -> User | None:
    owner_id = get_workspace_owner_id(current_user)
    if current_user.id == owner_id:
        return current_user
    return db.scalar(select(User).where(User.id == owner_id))


def _parse_default_forecast_asset_ids(
    raw_json: str | None,
    valid_asset_ids: set[int],
) -> list[int] | None:
    if not raw_json:
        return None
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, list):
        return None

    cleaned: list[int] = []
    seen: set[int] = set()
    for item in parsed:
        if (
            isinstance(item, int)
            and not isinstance(item, bool)
            and item in valid_asset_ids
            and item not in seen
        ):
            seen.add(item)
            cleaned.append(item)
    return cleaned or None


@router.get("/cashflow-forecast/defaults", response_model=CashflowForecastDefaultsResponse)
def get_cashflow_forecast_defaults(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CashflowForecastDefaultsResponse:
    """Return the workspace's configured default asset account IDs for Dashboard Cashflow Projection."""
    owner_id = get_workspace_owner_id(current_user)
    owner = _get_workspace_owner(db, current_user)
    existing_asset_ids = set(
        db.scalars(select(AssetAccount.id).where(AssetAccount.user_id == owner_id))
    )
    resolved_ids = _parse_default_forecast_asset_ids(
        owner.default_forecast_asset_ids_json if owner is not None else None,
        existing_asset_ids,
    )
    return CashflowForecastDefaultsResponse(asset_ids=resolved_ids)


@router.put("/cashflow-forecast/defaults", response_model=CashflowForecastDefaultsResponse)
def update_cashflow_forecast_defaults(
    payload: CashflowForecastDefaultsUpdate,
    current_user: User = Depends(require_writer),
    db: Session = Depends(get_db),
) -> CashflowForecastDefaultsResponse:
    """Save or reset the workspace's default asset account IDs for Dashboard Cashflow Projection."""
    owner_id = get_workspace_owner_id(current_user)
    owner = _get_workspace_owner(db, current_user)
    if owner is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace owner not found",
        )

    if payload.asset_ids is not None:
        owned_asset_ids = set(
            db.scalars(select(AssetAccount.id).where(AssetAccount.user_id == owner_id))
        )
        missing_ids = [aid for aid in payload.asset_ids if aid not in owned_asset_ids]
        if missing_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more asset accounts were not found",
            )
        owner.default_forecast_asset_ids_json = json.dumps(payload.asset_ids)
        audit_summary = (
            f"Updated default cashflow forecast accounts ({len(payload.asset_ids)} selected)"
        )
    else:
        owner.default_forecast_asset_ids_json = None
        audit_summary = "Reset default cashflow forecast accounts to all checking and savings"

    db.add(owner)
    record_audit(
        db,
        workspace_owner_id=owner_id,
        actor_user=current_user,
        action="forecast.defaults_updated",
        entity_type="user",
        entity_id=owner.id,
        summary=audit_summary,
    )
    db.commit()
    db.refresh(owner)
    return CashflowForecastDefaultsResponse(asset_ids=payload.asset_ids)


@router.get("/cashflow-forecast", response_model=CashflowForecastResponse)
def get_cashflow_forecast(
    days: int = Query(default=90, ge=1, le=365),
    start_date: date | None = Query(default=None),
    low_balance_threshold: Decimal = Query(default=Decimal("0.00"), ge=Decimal("0.00")),
    asset_account_id: int | None = Query(default=None),
    asset_ids: list[int] | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CashflowForecastResponse:
    """Return a day-by-day liquid balance projection (30/60/90 days) without double-counting linked debts."""
    owner_id = get_workspace_owner_id(current_user)
    assets = list(
        db.scalars(
            select(AssetAccount)
            .where(AssetAccount.user_id == owner_id)
            .order_by(AssetAccount.id.asc())
        )
    )
    owned_asset_ids = {a.id for a in assets}

    resolved_asset_account_id: int | None = None
    resolved_asset_ids: set[int] | None = None

    if asset_account_id is not None:
        if asset_account_id not in owned_asset_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Asset account not found",
            )
        resolved_asset_account_id = asset_account_id
    elif asset_ids is not None:
        if len(asset_ids) == 0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="asset_ids must contain at least one account ID",
            )
        missing_ids = [aid for aid in asset_ids if aid not in owned_asset_ids]
        if missing_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more asset accounts were not found",
            )
        resolved_asset_ids = set(asset_ids)
    else:
        owner = _get_workspace_owner(db, current_user)
        saved_default_ids = _parse_default_forecast_asset_ids(
            owner.default_forecast_asset_ids_json if owner is not None else None,
            owned_asset_ids,
        )
        if saved_default_ids is not None:
            resolved_asset_ids = set(saved_default_ids)

    cashflows = list(
        db.scalars(
            select(ScheduledCashflow)
            .where(ScheduledCashflow.user_id == owner_id)
            .order_by(ScheduledCashflow.id.asc())
        )
    )
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == owner_id)
            .order_by(DebtAccount.id.asc())
        )
    )
    scheduled_charges = list(
        db.scalars(
            select(ScheduledDebtCharge)
            .where(ScheduledDebtCharge.user_id == owner_id)
            .order_by(ScheduledDebtCharge.id.asc())
        )
    )

    return compute_cashflow_forecast(
        assets,
        cashflows,
        debts,
        scheduled_debt_charges=scheduled_charges,
        days=days,
        start_date=start_date,
        low_balance_threshold=low_balance_threshold,
        asset_account_id=resolved_asset_account_id,
        asset_ids=resolved_asset_ids,
    )


@router.get("/dashboard", response_model=DashboardSummaryResponse)
@router.get("/dashboard-summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardSummaryResponse:
    """Return Net Worth ((Checking + Savings) + Investments + Property - Total Debt), 14-day obligations, and KPIs."""
    assets = list(
        db.scalars(
            select(AssetAccount)
            .where(AssetAccount.user_id == get_workspace_owner_id(current_user))
            .order_by(AssetAccount.id.asc())
        )
    )
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == get_workspace_owner_id(current_user))
            .order_by(DebtAccount.id.asc())
        )
    )
    cashflows = list(
        db.scalars(
            select(ScheduledCashflow)
            .where(ScheduledCashflow.user_id == get_workspace_owner_id(current_user))
            .order_by(ScheduledCashflow.id.asc())
        )
    )
    scheduled_charges = list(
        db.scalars(
            select(ScheduledDebtCharge)
            .where(ScheduledDebtCharge.user_id == get_workspace_owner_id(current_user))
            .order_by(ScheduledDebtCharge.id.asc())
        )
    )
    return compute_dashboard_summary(
        assets,
        debts,
        cashflows,
        scheduled_debt_charges=scheduled_charges,
    )


@router.get("/reports/history", response_model=HistoricalReportResponse)
def get_historical_report(
    from_month: str | None = Query(default=None),
    to_month: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HistoricalReportResponse:
    """Return reconstructed end-of-month debt balances, monthly activity, and current snapshot totals."""
    owner_id = get_workspace_owner_id(current_user)
    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == owner_id)
            .order_by(DebtAccount.id.asc())
        )
    )
    payments = list(
        db.scalars(
            select(DebtPayment)
            .where(DebtPayment.user_id == owner_id)
            .order_by(DebtPayment.payment_date.asc(), DebtPayment.id.asc())
        )
    )
    assets = list(
        db.scalars(
            select(AssetAccount)
            .where(AssetAccount.user_id == owner_id)
            .order_by(AssetAccount.id.asc())
        )
    )
    try:
        return compute_historical_report(
            debts,
            payments,
            assets,
            from_month=from_month,
            to_month=to_month,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
