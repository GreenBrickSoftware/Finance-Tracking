import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import json
from typing import Any, Literal

from app.models import DebtAccount, DebtPayment, PayoffPlan, ScheduledDebtCharge
from app.services.debt_service import effective_balance_delta, monthly_equivalent_amount
from app.schemas.analytics import (
    DebtSummaryResponse,
    GoalDateSolution,
    PayoffAccountSummary,
    PayoffComparisonResponse,
    PayoffOrderStep,
    PayoffPlanComparisonResponse,
    PayoffPlanResponse,
    PayoffPlanSchedulePoint,
    PayoffSchedulePoint,
    PayoffSimulationResponse,
    PlanActualMonthPoint,
)
from app.schemas.common import DebtEntryType, PayoffStrategy, quantize_apr, quantize_money

ZERO = Decimal("0.00")
ZERO_APR = Decimal("0.000")
HUNDRED = Decimal("100")
TWELVE = Decimal("12")
ON_TRACK_TOLERANCE = Decimal("1.00")
DEFAULT_MAX_MONTHS = 600  # 50-year ceiling prevents infinite loops on negative amortization


def add_months(base_date: date, months: int) -> date:
    """Add calendar months to a date, clamping the day to the target month's length."""
    total_months = (base_date.year * 12 + (base_date.month - 1)) + months
    year = total_months // 12
    month = (total_months % 12) + 1
    day = min(base_date.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _format_ym(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def _parse_ym(ym: str) -> tuple[int, int]:
    year_str, month_str = ym.split("-")
    return int(year_str), int(month_str)


def _iter_months(start_ym: str, end_ym: str) -> list[str]:
    """Return inclusive list of YYYY-MM strings from start_ym through end_ym."""
    sy, sm = _parse_ym(start_ym)
    ey, em = _parse_ym(end_ym)
    if (sy, sm) > (ey, em):
        return [start_ym]
    months: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months


def compute_target_months(start_date: date, goal_date: date) -> int:
    """Return the largest whole number of billing months m >= 0 such that add_months(start_date, m) <= goal_date."""
    if goal_date <= start_date:
        return 0
    months = (goal_date.year - start_date.year) * 12 + (goal_date.month - start_date.month)
    months = max(months, 0)
    while months > 0 and add_months(start_date, months) > goal_date:
        months -= 1
    while add_months(start_date, months + 1) <= goal_date:
        months += 1
    return months


def _to_money(value: Decimal | int | float | str) -> Decimal:
    if isinstance(value, Decimal):
        return quantize_money(value)
    return quantize_money(Decimal(str(value)))


def _to_apr(value: Decimal | int | float | str) -> Decimal:
    if isinstance(value, Decimal):
        return quantize_apr(value)
    return quantize_apr(Decimal(str(value)))


def compute_debt_summary(
    debts: Sequence[DebtAccount],
    scheduled_charges: Sequence[ScheduledDebtCharge] = (),
) -> DebtSummaryResponse:
    """Compute portfolio debt KPIs: total debt, weighted APR, monthly minimums, credit utilization, estimated charges."""
    active_debts = [d for d in debts if d.is_active]
    active_debt_ids = {d.id for d in active_debts}

    total_debt = quantize_money(sum((_to_money(d.balance) for d in active_debts), ZERO))
    total_monthly_minimums = quantize_money(
        sum((_to_money(d.min_payment) for d in active_debts if _to_money(d.balance) > ZERO), ZERO)
    )
    estimated_monthly_debt_charges = quantize_money(
        sum(
            (
                monthly_equivalent_amount(c.estimated_amount, c.frequency)
                for c in scheduled_charges
                if c.is_active and c.debt_account_id in active_debt_ids
            ),
            ZERO,
        )
    )

    if total_debt > ZERO:
        weighted_apr_numerator = sum(
            (_to_money(d.balance) * _to_apr(d.apr) for d in active_debts),
            Decimal("0"),
        )
        weighted_avg_apr = quantize_apr(weighted_apr_numerator / total_debt)
    else:
        weighted_avg_apr = ZERO_APR

    revolving_debts = [
        d for d in active_debts if d.credit_limit is not None and _to_money(d.credit_limit) > ZERO
    ]
    total_credit_balance = quantize_money(
        sum((_to_money(d.balance) for d in revolving_debts), ZERO)
    )
    total_credit_limit = quantize_money(
        sum((_to_money(d.credit_limit) for d in revolving_debts if d.credit_limit is not None), ZERO)
    )
    if total_credit_limit > ZERO:
        credit_utilization_pct = quantize_money(
            (total_credit_balance / total_credit_limit) * HUNDRED
        )
    else:
        credit_utilization_pct = ZERO

    return DebtSummaryResponse(
        total_debt=total_debt,
        weighted_avg_apr=weighted_avg_apr,
        total_monthly_minimums=total_monthly_minimums,
        total_credit_balance=total_credit_balance,
        total_credit_limit=total_credit_limit,
        credit_utilization_pct=credit_utilization_pct,
        active_debt_count=len(active_debts),
        total_debt_count=len(debts),
        estimated_monthly_debt_charges=estimated_monthly_debt_charges,
    )


@dataclass
class _SimDebt:
    id: int
    name: str
    initial_balance: Decimal
    balance: Decimal
    apr: Decimal
    min_payment: Decimal
    total_interest: Decimal = ZERO
    total_paid: Decimal = ZERO
    total_estimated_charges: Decimal = ZERO
    payoff_month: int | None = None


def _sum_charges_in_window(
    charges: Sequence[ScheduledDebtCharge],
    window_start: date,
    window_end: date,
) -> Decimal:
    """Return total estimated debt charges occurring within [window_start, window_end]."""
    if not charges:
        return ZERO
    from app.services.forecast_engine import iter_cashflow_occurrences

    total = ZERO
    for charge in charges:
        if not charge.is_active:
            continue
        occurrences = iter_cashflow_occurrences(
            charge.next_date,
            charge.frequency,
            charge.end_date,
            window_start,
            window_end,
        )
        if occurrences:
            total = quantize_money(total + (_to_money(charge.estimated_amount) * len(occurrences)))
    return total


def _priority_key(debt: _SimDebt, strategy: PayoffStrategy) -> tuple[Decimal, Decimal, int]:
    if strategy == PayoffStrategy.avalanche:
        return (-debt.apr, debt.balance, debt.id)
    if strategy == PayoffStrategy.snowball:
        return (debt.balance, -debt.apr, debt.id)
    return (Decimal(debt.id), debt.balance, debt.id)


def _initial_priority_key(debt: _SimDebt, strategy: PayoffStrategy) -> tuple[Decimal, Decimal, int]:
    if strategy == PayoffStrategy.avalanche:
        return (-debt.apr, debt.initial_balance, debt.id)
    if strategy == PayoffStrategy.snowball:
        return (debt.initial_balance, -debt.apr, debt.id)
    return (Decimal(debt.id), debt.initial_balance, debt.id)


def simulate_payoff(
    debts: Sequence[DebtAccount],
    *,
    strategy: PayoffStrategy,
    extra_monthly_payment: Decimal = ZERO,
    lump_sum_payment: Decimal = ZERO,
    start_date: date | None = None,
    max_months: int = DEFAULT_MAX_MONTHS,
    scheduled_charges: Sequence[ScheduledDebtCharge] = (),
    include_estimated_charges: bool = True,
) -> PayoffSimulationResponse:
    """Run a month-by-month Decimal payoff simulation for a single strategy."""
    sim_start = start_date or date.today()
    extra = _to_money(extra_monthly_payment) if strategy != PayoffStrategy.minimums_only else ZERO
    lump = _to_money(lump_sum_payment) if strategy != PayoffStrategy.minimums_only else ZERO

    sim_debts = [
        _SimDebt(
            id=d.id,
            name=d.name,
            initial_balance=_to_money(d.balance),
            balance=_to_money(d.balance),
            apr=_to_apr(d.apr),
            min_payment=_to_money(d.min_payment),
        )
        for d in debts
        if d.is_active and _to_money(d.balance) > ZERO
    ]

    if not sim_debts:
        return PayoffSimulationResponse(
            strategy=strategy,
            debt_free_date=None,
            months_to_debt_free=0,
            total_interest=ZERO,
            total_paid=ZERO,
            total_estimated_charges=ZERO,
            include_estimated_charges=include_estimated_charges,
            interest_saved_vs_minimums=ZERO,
            months_saved_vs_minimums=0,
            capped_at_max_months=False,
            accounts=[],
            payoff_order=[],
            timeline=[],
        )

    charges_by_debt: dict[int, list[ScheduledDebtCharge]] = {}
    if include_estimated_charges and scheduled_charges:
        sim_debt_ids = {d.id for d in sim_debts}
        for charge in scheduled_charges:
            if charge.is_active and charge.debt_account_id in sim_debt_ids:
                charges_by_debt.setdefault(charge.debt_account_id, []).append(charge)

    cumulative_interest = ZERO
    cumulative_principal = ZERO
    cumulative_estimated_charges = ZERO

    # Apply upfront lump sum before month 1 interest accrues.
    if lump > ZERO:
        remaining_lump = lump
        for debt in sorted(sim_debts, key=lambda d: _priority_key(d, strategy)):
            if remaining_lump <= ZERO:
                break
            pay = min(remaining_lump, debt.balance)
            debt.balance = quantize_money(debt.balance - pay)
            debt.total_paid = quantize_money(debt.total_paid + pay)
            cumulative_principal = quantize_money(cumulative_principal + pay)
            remaining_lump = quantize_money(remaining_lump - pay)
            if debt.balance == ZERO:
                debt.payoff_month = 0

    timeline: list[PayoffSchedulePoint] = [
        PayoffSchedulePoint(
            month_index=0,
            month_date=sim_start,
            total_balance=quantize_money(sum((d.balance for d in sim_debts), ZERO)),
            total_interest_paid=cumulative_interest,
            total_principal_paid=cumulative_principal,
            total_estimated_charges=cumulative_estimated_charges,
            balances_by_debt={d.id: d.balance for d in sim_debts},
        )
    ]

    # Fixed monthly snowball/avalanche budget keeps freed minimums rolling forward.
    total_monthly_budget = quantize_money(sum((d.min_payment for d in sim_debts), ZERO) + extra)

    months_elapsed = 0
    while any(d.balance > ZERO for d in sim_debts) and months_elapsed < max_months:
        prev_month_date = sim_start if months_elapsed == 0 else add_months(sim_start, months_elapsed)
        months_elapsed += 1
        month_date = add_months(sim_start, months_elapsed)
        window_start = sim_start if months_elapsed == 1 else (prev_month_date + timedelta(days=1))

        accrued_interest: dict[int, Decimal] = {}
        for d in sim_debts:
            if d.balance > ZERO and d.apr > ZERO_APR:
                monthly_rate = (d.apr / HUNDRED) / TWELVE
                accrued_interest[d.id] = quantize_money(d.balance * monthly_rate)
            else:
                accrued_interest[d.id] = ZERO

            # Add estimated recurring/one-time charges occurring in this billing window.
            debt_charges = charges_by_debt.get(d.id)
            if debt_charges:
                month_charges = _sum_charges_in_window(debt_charges, window_start, month_date)
                if month_charges > ZERO:
                    d.balance = quantize_money(d.balance + month_charges)
                    d.total_estimated_charges = quantize_money(
                        d.total_estimated_charges + month_charges
                    )
                    cumulative_estimated_charges = quantize_money(
                        cumulative_estimated_charges + month_charges
                    )

        if strategy == PayoffStrategy.minimums_only:
            for d in sim_debts:
                if d.balance <= ZERO:
                    continue
                interest = accrued_interest[d.id]
                payoff_needed = quantize_money(d.balance + interest)
                payment = min(d.min_payment, payoff_needed)

                if payment >= interest:
                    interest_paid = interest
                    principal_paid = quantize_money(payment - interest)
                    d.balance = quantize_money(d.balance - principal_paid)
                else:
                    interest_paid = payment
                    unpaid_interest = quantize_money(interest - payment)
                    principal_paid = ZERO
                    d.balance = quantize_money(d.balance + unpaid_interest)

                d.total_interest = quantize_money(d.total_interest + interest_paid)
                d.total_paid = quantize_money(d.total_paid + payment)
                cumulative_interest = quantize_money(cumulative_interest + interest_paid)
                cumulative_principal = quantize_money(cumulative_principal + principal_paid)

                if d.balance == ZERO and d.payoff_month is None:
                    d.payoff_month = months_elapsed
        else:
            remaining_budget = total_monthly_budget
            unpaid_interest_map: dict[int, Decimal] = {d.id: ZERO for d in sim_debts}

            # Pass 1: pay each active debt's minimum (capped at balance + interest).
            # Any surplus when a debt pays off mid-month stays in remaining_budget.
            for d in sim_debts:
                if d.balance <= ZERO:
                    continue
                interest = accrued_interest[d.id]
                payoff_needed = quantize_money(d.balance + interest)
                payment = min(d.min_payment, payoff_needed, remaining_budget)
                remaining_budget = quantize_money(remaining_budget - payment)

                if payment >= interest:
                    interest_paid = interest
                    principal_paid = quantize_money(payment - interest)
                    d.balance = quantize_money(d.balance - principal_paid)
                    unpaid_interest_map[d.id] = ZERO
                else:
                    interest_paid = payment
                    unpaid_interest_map[d.id] = quantize_money(interest - payment)
                    principal_paid = ZERO

                d.total_interest = quantize_money(d.total_interest + interest_paid)
                d.total_paid = quantize_money(d.total_paid + payment)
                cumulative_interest = quantize_money(cumulative_interest + interest_paid)
                cumulative_principal = quantize_money(cumulative_principal + principal_paid)

                if d.balance == ZERO and unpaid_interest_map[d.id] == ZERO and d.payoff_month is None:
                    d.payoff_month = months_elapsed

            # Pass 2: cascade remaining budget (extra + rolled minimums + mid-month surplus)
            # to debts in priority order until budget or all balances are exhausted.
            while remaining_budget > ZERO:
                candidates = [
                    d
                    for d in sim_debts
                    if d.balance > ZERO or unpaid_interest_map[d.id] > ZERO
                ]
                if not candidates:
                    break
                target = min(candidates, key=lambda d: _priority_key(d, strategy))
                unpaid_int = unpaid_interest_map[target.id]
                needed = quantize_money(target.balance + unpaid_int)
                extra_pay = min(remaining_budget, needed)
                remaining_budget = quantize_money(remaining_budget - extra_pay)

                if extra_pay >= unpaid_int:
                    int_pay = unpaid_int
                    prin_pay = quantize_money(extra_pay - unpaid_int)
                    unpaid_interest_map[target.id] = ZERO
                    target.balance = quantize_money(target.balance - prin_pay)
                else:
                    int_pay = extra_pay
                    prin_pay = ZERO
                    unpaid_interest_map[target.id] = quantize_money(unpaid_int - extra_pay)

                target.total_interest = quantize_money(target.total_interest + int_pay)
                target.total_paid = quantize_money(target.total_paid + extra_pay)
                cumulative_interest = quantize_money(cumulative_interest + int_pay)
                cumulative_principal = quantize_money(cumulative_principal + prin_pay)

                if (
                    target.balance == ZERO
                    and unpaid_interest_map[target.id] == ZERO
                    and target.payoff_month is None
                ):
                    target.payoff_month = months_elapsed

            # Pass 3: capitalize any unpaid interest if total budget < total accrued interest.
            for d in sim_debts:
                if unpaid_interest_map[d.id] > ZERO:
                    d.balance = quantize_money(d.balance + unpaid_interest_map[d.id])

        # If new estimated charges left a previously paid-off debt with a carried balance, clear payoff_month.
        for d in sim_debts:
            if d.balance > ZERO and d.payoff_month is not None:
                d.payoff_month = None

        timeline.append(
            PayoffSchedulePoint(
                month_index=months_elapsed,
                month_date=month_date,
                total_balance=quantize_money(sum((d.balance for d in sim_debts), ZERO)),
                total_interest_paid=cumulative_interest,
                total_principal_paid=cumulative_principal,
                total_estimated_charges=cumulative_estimated_charges,
                balances_by_debt={d.id: d.balance for d in sim_debts},
            )
        )

    capped = any(d.balance > ZERO for d in sim_debts)
    debt_free_date = None if capped else add_months(sim_start, months_elapsed)

    total_interest = quantize_money(sum((d.total_interest for d in sim_debts), ZERO))
    total_paid = quantize_money(sum((d.total_paid for d in sim_debts), ZERO))
    total_estimated_charges = quantize_money(
        sum((d.total_estimated_charges for d in sim_debts), ZERO)
    )

    account_summaries = [
        PayoffAccountSummary(
            debt_account_id=d.id,
            name=d.name,
            payoff_date=add_months(
                sim_start,
                d.payoff_month if d.payoff_month is not None else months_elapsed,
            ),
            months_to_payoff=d.payoff_month if d.payoff_month is not None else months_elapsed,
            total_interest=d.total_interest,
            total_paid=d.total_paid,
            total_estimated_charges=d.total_estimated_charges,
        )
        for d in sorted(
            sim_debts,
            key=lambda d: (
                d.payoff_month if d.payoff_month is not None else max_months + 1,
                d.id,
            ),
        )
    ]

    # Step-by-step ordered payoff plan in strategy priority order (1, 2, 3...)
    if strategy == PayoffStrategy.minimums_only:
        priority_sorted = sorted(
            sim_debts,
            key=lambda d: (
                d.payoff_month if d.payoff_month is not None else max_months + 1,
                d.id,
            ),
        )
    else:
        priority_sorted = sorted(sim_debts, key=lambda d: _initial_priority_key(d, strategy))

    payoff_order: list[PayoffOrderStep] = []
    cumulative_prior_minimums = ZERO
    prev_payoff_month = 1

    for idx, d in enumerate(priority_sorted, start=1):
        target_month = d.payoff_month if d.payoff_month is not None else months_elapsed
        target_date = add_months(sim_start, d.payoff_month) if d.payoff_month is not None else None

        if strategy == PayoffStrategy.minimums_only:
            rollover = ZERO
            focus_start = 1
            focused_payment = d.min_payment
        else:
            rollover = cumulative_prior_minimums
            focus_start = 1 if idx == 1 else max(1, prev_payoff_month)
            focused_payment = quantize_money(d.min_payment + extra + cumulative_prior_minimums)
            cumulative_prior_minimums = quantize_money(cumulative_prior_minimums + d.min_payment)
            prev_payoff_month = target_month

        payoff_order.append(
            PayoffOrderStep(
                priority=idx,
                debt_account_id=d.id,
                name=d.name,
                initial_balance=d.initial_balance,
                apr=d.apr,
                min_payment=d.min_payment,
                target_payoff_month=target_month,
                target_payoff_date=target_date,
                total_interest=d.total_interest,
                total_paid=d.total_paid,
                focus_start_month=focus_start,
                rollover_amount=rollover,
                focused_monthly_payment=focused_payment,
            )
        )

    return PayoffSimulationResponse(
        strategy=strategy,
        debt_free_date=debt_free_date,
        months_to_debt_free=months_elapsed,
        total_interest=total_interest,
        total_paid=total_paid,
        total_estimated_charges=total_estimated_charges,
        include_estimated_charges=include_estimated_charges,
        interest_saved_vs_minimums=ZERO,
        months_saved_vs_minimums=0,
        capped_at_max_months=capped,
        accounts=account_summaries,
        payoff_order=payoff_order,
        timeline=timeline,
    )


def solve_goal_date_payoff(
    debts: Sequence[DebtAccount],
    *,
    strategy: PayoffStrategy,
    goal_date: date,
    lump_sum_payment: Decimal = ZERO,
    start_date: date | None = None,
    max_months: int = DEFAULT_MAX_MONTHS,
    scheduled_charges: Sequence[ScheduledDebtCharge] = (),
    include_estimated_charges: bool = True,
) -> tuple[GoalDateSolution, PayoffSimulationResponse]:
    """Solve for the minimum extra monthly payment (to $0.01) needed to be debt-free by goal_date."""
    if strategy not in (PayoffStrategy.avalanche, PayoffStrategy.snowball):
        raise ValueError("Goal-date solver requires strategy to be 'avalanche' or 'snowball'.")

    sim_start = start_date or date.today()
    if goal_date <= sim_start:
        raise ValueError("goal_date must be in the future (after start_date).")

    plan_strategy: Literal["avalanche", "snowball"] = (
        "avalanche" if strategy == PayoffStrategy.avalanche else "snowball"
    )
    active_payable = [d for d in debts if d.is_active and _to_money(d.balance) > ZERO]
    total_minimums = quantize_money(sum((_to_money(d.min_payment) for d in active_payable), ZERO))
    target_months = compute_target_months(sim_start, goal_date)

    if not active_payable:
        empty_sim = simulate_payoff(
            debts,
            strategy=strategy,
            extra_monthly_payment=ZERO,
            lump_sum_payment=lump_sum_payment,
            start_date=sim_start,
            max_months=max_months,
            scheduled_charges=scheduled_charges,
            include_estimated_charges=include_estimated_charges,
        )
        return (
            GoalDateSolution(
                strategy=plan_strategy,
                goal_date=goal_date,
                target_months=target_months,
                is_feasible=True,
                already_achievable_with_minimums=True,
                total_monthly_minimums=ZERO,
                required_extra_monthly_payment=ZERO,
                required_monthly_payment=ZERO,
                projected_debt_free_date=None,
                projected_months_to_debt_free=0,
                message="No active debt balance remaining.",
            ),
            empty_sim,
        )

    # First check if $0 extra (minimums + rollover + optional lump sum) already achieves goal_date.
    effective_cap = min(max(target_months, 1), max_months)
    baseline_sim = simulate_payoff(
        active_payable,
        strategy=strategy,
        extra_monthly_payment=ZERO,
        lump_sum_payment=lump_sum_payment,
        start_date=sim_start,
        max_months=effective_cap,
        scheduled_charges=scheduled_charges,
        include_estimated_charges=include_estimated_charges,
    )

    # Lump sum alone cleared everything immediately at month 0.
    if not baseline_sim.capped_at_max_months and baseline_sim.months_to_debt_free == 0:
        return (
            GoalDateSolution(
                strategy=plan_strategy,
                goal_date=goal_date,
                target_months=target_months,
                is_feasible=True,
                already_achievable_with_minimums=True,
                total_monthly_minimums=total_minimums,
                required_extra_monthly_payment=ZERO,
                required_monthly_payment=ZERO,
                projected_debt_free_date=baseline_sim.debt_free_date,
                projected_months_to_debt_free=0,
                message="Lump sum payment clears all active debt immediately.",
            ),
            baseline_sim,
        )

    if target_months < 1:
        raise ValueError(
            "Goal date is too soon to allow at least one monthly payment cycle before payoff."
        )

    if not baseline_sim.capped_at_max_months and baseline_sim.months_to_debt_free <= target_months:
        return (
            GoalDateSolution(
                strategy=plan_strategy,
                goal_date=goal_date,
                target_months=target_months,
                is_feasible=True,
                already_achievable_with_minimums=True,
                total_monthly_minimums=total_minimums,
                required_extra_monthly_payment=ZERO,
                required_monthly_payment=total_minimums,
                projected_debt_free_date=baseline_sim.debt_free_date,
                projected_months_to_debt_free=baseline_sim.months_to_debt_free,
                message="Already achievable with current minimum payments and rollover.",
            ),
            baseline_sim,
        )

    # Binary search in integer cents for the smallest extra payment that achieves payoff within effective_cap months.
    active_ids = {d.id for d in active_payable}
    charges_upper = (
        _sum_charges_in_window(
            [c for c in scheduled_charges if c.is_active and c.debt_account_id in active_ids],
            sim_start,
            add_months(sim_start, effective_cap),
        )
        if include_estimated_charges and scheduled_charges
        else ZERO
    )
    initial_upper_dollars = (
        sum(
            (
                _to_money(d.balance)
                + quantize_money(_to_money(d.balance) * ((_to_apr(d.apr) / HUNDRED) / TWELVE))
                + Decimal("1.00")
                for d in active_payable
            ),
            ZERO,
        )
        + charges_upper
    )
    hi_cents = max(int((initial_upper_dollars * HUNDRED).to_integral_value()), 100)

    def _is_paid_in_time(extra_cents: int) -> bool:
        extra = quantize_money(Decimal(extra_cents) / HUNDRED)
        sim = simulate_payoff(
            active_payable,
            strategy=strategy,
            extra_monthly_payment=extra,
            lump_sum_payment=lump_sum_payment,
            start_date=sim_start,
            max_months=effective_cap,
            scheduled_charges=scheduled_charges,
            include_estimated_charges=include_estimated_charges,
        )
        return (not sim.capped_at_max_months) and sim.months_to_debt_free <= effective_cap

    # Ensure upper bound is guaranteed feasible.
    expansions = 0
    while not _is_paid_in_time(hi_cents) and expansions < 40:
        hi_cents *= 2
        expansions += 1

    if not _is_paid_in_time(hi_cents):
        raise ValueError("Unable to find a feasible monthly payment for the requested goal date.")

    lo_cents = 1
    while lo_cents < hi_cents:
        mid_cents = (lo_cents + hi_cents) // 2
        if _is_paid_in_time(mid_cents):
            hi_cents = mid_cents
        else:
            lo_cents = mid_cents + 1

    required_extra = quantize_money(Decimal(lo_cents) / HUNDRED)
    required_monthly = quantize_money(total_minimums + required_extra)

    solved_sim = simulate_payoff(
        active_payable,
        strategy=strategy,
        extra_monthly_payment=required_extra,
        lump_sum_payment=lump_sum_payment,
        start_date=sim_start,
        max_months=max_months,
        scheduled_charges=scheduled_charges,
        include_estimated_charges=include_estimated_charges,
    )

    solution = GoalDateSolution(
        strategy=plan_strategy,
        goal_date=goal_date,
        target_months=target_months,
        is_feasible=True,
        already_achievable_with_minimums=False,
        total_monthly_minimums=total_minimums,
        required_extra_monthly_payment=required_extra,
        required_monthly_payment=required_monthly,
        projected_debt_free_date=solved_sim.debt_free_date,
        projected_months_to_debt_free=solved_sim.months_to_debt_free,
        message=None,
    )
    return solution, solved_sim


def compare_payoff_strategies(
    debts: Sequence[DebtAccount],
    *,
    strategy: PayoffStrategy = PayoffStrategy.avalanche,
    extra_monthly_payment: Decimal = ZERO,
    lump_sum_payment: Decimal = ZERO,
    start_date: date | None = None,
    goal_date: date | None = None,
    max_months: int = DEFAULT_MAX_MONTHS,
    scheduled_charges: Sequence[ScheduledDebtCharge] = (),
    include_estimated_charges: bool = True,
) -> PayoffComparisonResponse:
    """Compare Minimums-Only vs. Debt Avalanche vs. Debt Snowball side-by-side."""
    sim_start = start_date or date.today()
    goal_solution: GoalDateSolution | None = None
    effective_extra = extra_monthly_payment

    if goal_date is not None:
        goal_solution, _ = solve_goal_date_payoff(
            debts,
            strategy=strategy,
            goal_date=goal_date,
            lump_sum_payment=lump_sum_payment,
            start_date=sim_start,
            max_months=max_months,
            scheduled_charges=scheduled_charges,
            include_estimated_charges=include_estimated_charges,
        )
        effective_extra = goal_solution.required_extra_monthly_payment

    minimums_only = simulate_payoff(
        debts,
        strategy=PayoffStrategy.minimums_only,
        extra_monthly_payment=ZERO,
        lump_sum_payment=ZERO,
        start_date=sim_start,
        max_months=max_months,
        scheduled_charges=scheduled_charges,
        include_estimated_charges=include_estimated_charges,
    )
    avalanche = simulate_payoff(
        debts,
        strategy=PayoffStrategy.avalanche,
        extra_monthly_payment=effective_extra,
        lump_sum_payment=lump_sum_payment,
        start_date=sim_start,
        max_months=max_months,
        scheduled_charges=scheduled_charges,
        include_estimated_charges=include_estimated_charges,
    )
    snowball = simulate_payoff(
        debts,
        strategy=PayoffStrategy.snowball,
        extra_monthly_payment=effective_extra,
        lump_sum_payment=lump_sum_payment,
        start_date=sim_start,
        max_months=max_months,
        scheduled_charges=scheduled_charges,
        include_estimated_charges=include_estimated_charges,
    )

    interest_saved_avalanche_vs_minimums = quantize_money(
        minimums_only.total_interest - avalanche.total_interest
    )
    interest_saved_snowball_vs_minimums = quantize_money(
        minimums_only.total_interest - snowball.total_interest
    )
    months_saved_avalanche_vs_minimums = (
        minimums_only.months_to_debt_free - avalanche.months_to_debt_free
    )
    months_saved_snowball_vs_minimums = (
        minimums_only.months_to_debt_free - snowball.months_to_debt_free
    )

    avalanche.interest_saved_vs_minimums = interest_saved_avalanche_vs_minimums
    avalanche.months_saved_vs_minimums = months_saved_avalanche_vs_minimums
    snowball.interest_saved_vs_minimums = interest_saved_snowball_vs_minimums
    snowball.months_saved_vs_minimums = months_saved_snowball_vs_minimums

    interest_saved_by_avalanche = quantize_money(
        snowball.total_interest - avalanche.total_interest
    )
    months_saved_by_avalanche = snowball.months_to_debt_free - avalanche.months_to_debt_free

    return PayoffComparisonResponse(
        minimums_only=minimums_only,
        avalanche=avalanche,
        snowball=snowball,
        interest_saved_by_avalanche=interest_saved_by_avalanche,
        months_saved_by_avalanche=months_saved_by_avalanche,
        interest_saved_avalanche_vs_minimums=interest_saved_avalanche_vs_minimums,
        interest_saved_snowball_vs_minimums=interest_saved_snowball_vs_minimums,
        months_saved_avalanche_vs_minimums=months_saved_avalanche_vs_minimums,
        months_saved_snowball_vs_minimums=months_saved_snowball_vs_minimums,
        goal_solution=goal_solution,
    )


def build_plan_monthly_schedule(
    sim: PayoffSimulationResponse,
) -> list[PayoffPlanSchedulePoint]:
    """Convert a PayoffSimulationResponse timeline into month-keyed planned schedule points."""
    schedule: list[PayoffPlanSchedulePoint] = []
    prev_cumulative_paid = ZERO

    for idx, pt in enumerate(sim.timeline):
        cumulative_paid = quantize_money(pt.total_interest_paid + pt.total_principal_paid)
        monthly_paid = (
            cumulative_paid if idx == 0 else quantize_money(cumulative_paid - prev_cumulative_paid)
        )
        prev_cumulative_paid = cumulative_paid
        schedule.append(
            PayoffPlanSchedulePoint(
                month=_format_ym(pt.month_date),
                month_index=pt.month_index,
                month_date=pt.month_date,
                planned_monthly_payment=monthly_paid,
                planned_cumulative_paid=cumulative_paid,
                planned_remaining_balance=pt.total_balance,
                planned_cumulative_interest=pt.total_interest_paid,
                planned_cumulative_principal=pt.total_principal_paid,
            )
        )
    return schedule


def serialize_plan_snapshot_fields(
    *,
    projected_debt_free_date: date | None,
    projected_months_to_debt_free: int,
    projected_total_interest: Decimal,
    projected_total_paid: Decimal,
    payoff_order: Sequence[PayoffOrderStep],
    monthly_schedule: Sequence[PayoffPlanSchedulePoint],
) -> str:
    """Serialize payoff snapshot fields into exact Decimal-safe JSON."""
    payload: dict[str, Any] = {
        "projected_debt_free_date": (
            projected_debt_free_date.isoformat() if projected_debt_free_date else None
        ),
        "projected_months_to_debt_free": int(projected_months_to_debt_free),
        "projected_total_interest": f"{_to_money(projected_total_interest):.2f}",
        "projected_total_paid": f"{_to_money(projected_total_paid):.2f}",
        "payoff_order": [
            {
                "priority": step.priority,
                "debt_account_id": step.debt_account_id,
                "name": step.name,
                "initial_balance": f"{step.initial_balance:.2f}",
                "apr": f"{step.apr:.3f}",
                "min_payment": f"{step.min_payment:.2f}",
                "target_payoff_month": step.target_payoff_month,
                "target_payoff_date": (
                    step.target_payoff_date.isoformat() if step.target_payoff_date else None
                ),
                "total_interest": f"{step.total_interest:.2f}",
                "total_paid": f"{step.total_paid:.2f}",
                "focus_start_month": step.focus_start_month,
                "rollover_amount": f"{step.rollover_amount:.2f}",
                "focused_monthly_payment": f"{step.focused_monthly_payment:.2f}",
            }
            for step in payoff_order
        ],
        "monthly_schedule": [
            {
                "month": pt.month,
                "month_index": pt.month_index,
                "month_date": pt.month_date.isoformat(),
                "planned_monthly_payment": f"{pt.planned_monthly_payment:.2f}",
                "planned_cumulative_paid": f"{pt.planned_cumulative_paid:.2f}",
                "planned_remaining_balance": f"{pt.planned_remaining_balance:.2f}",
                "planned_cumulative_interest": f"{pt.planned_cumulative_interest:.2f}",
                "planned_cumulative_principal": f"{pt.planned_cumulative_principal:.2f}",
            }
            for pt in monthly_schedule
        ],
    }
    return json.dumps(payload)


def serialize_plan_snapshot(
    sim: PayoffSimulationResponse,
    monthly_schedule: list[PayoffPlanSchedulePoint],
) -> str:
    """Serialize a payoff simulation snapshot into exact Decimal-safe JSON."""
    return serialize_plan_snapshot_fields(
        projected_debt_free_date=sim.debt_free_date,
        projected_months_to_debt_free=sim.months_to_debt_free,
        projected_total_interest=sim.total_interest,
        projected_total_paid=sim.total_paid,
        payoff_order=sim.payoff_order,
        monthly_schedule=monthly_schedule,
    )


def parse_plan_snapshot(snapshot_json: str) -> dict[str, Any]:
    """Parse stored plan_snapshot_json into typed Python/Pydantic objects."""
    raw = json.loads(snapshot_json)
    payoff_order = [PayoffOrderStep.model_validate(item) for item in raw.get("payoff_order", [])]
    monthly_schedule = [
        PayoffPlanSchedulePoint.model_validate(item) for item in raw.get("monthly_schedule", [])
    ]
    raw_df_date = raw.get("projected_debt_free_date")
    projected_debt_free_date = date.fromisoformat(raw_df_date) if raw_df_date else None
    return {
        "projected_debt_free_date": projected_debt_free_date,
        "projected_months_to_debt_free": int(raw.get("projected_months_to_debt_free", 0)),
        "projected_total_interest": _to_money(raw.get("projected_total_interest", "0.00")),
        "projected_total_paid": _to_money(raw.get("projected_total_paid", "0.00")),
        "payoff_order": payoff_order,
        "monthly_schedule": monthly_schedule,
    }


def plan_model_to_response(plan: PayoffPlan) -> PayoffPlanResponse:
    """Convert a persisted PayoffPlan ORM row into a PayoffPlanResponse."""
    snapshot = parse_plan_snapshot(plan.plan_snapshot_json)
    strategy_val: Literal["avalanche", "snowball"] = (
        "snowball" if plan.strategy == "snowball" else "avalanche"
    )
    return PayoffPlanResponse(
        id=plan.id,
        user_id=plan.user_id,
        strategy=strategy_val,
        goal_date=plan.goal_date,
        extra_monthly_payment=_to_money(plan.extra_monthly_payment),
        target_monthly_payment=_to_money(plan.target_monthly_payment),
        baseline_total_debt=_to_money(plan.baseline_total_debt),
        plan_start_date=plan.plan_start_date,
        projected_debt_free_date=snapshot["projected_debt_free_date"],
        projected_months_to_debt_free=snapshot["projected_months_to_debt_free"],
        projected_total_interest=snapshot["projected_total_interest"],
        projected_total_paid=snapshot["projected_total_paid"],
        payoff_order=snapshot["payoff_order"],
        monthly_schedule=snapshot["monthly_schedule"],
        created_at=plan.created_at,
        updated_at=plan.updated_at,
    )


def compute_plan_vs_actual(
    plan: PayoffPlan,
    debts: Sequence[DebtAccount],
    payments: Sequence[DebtPayment],
    *,
    as_of_date: date | None = None,
) -> PayoffPlanComparisonResponse:
    """Compare a persisted payoff plan against historical debt_payments and live debt balances."""
    effective_as_of = as_of_date or date.today()
    snapshot = parse_plan_snapshot(plan.plan_snapshot_json)
    monthly_schedule: list[PayoffPlanSchedulePoint] = snapshot["monthly_schedule"]
    projected_total_paid: Decimal = snapshot["projected_total_paid"]

    plan_start_ym = _format_ym(plan.plan_start_date)
    current_ym = _format_ym(effective_as_of)

    eligible_payments = [p for p in payments if p.payment_date <= effective_as_of]

    # Monthly actual payment totals across all historical payments (excludes charges/fees/adjustments)
    monthly_actual_all: dict[str, Decimal] = {}
    # Monthly signed balance deltas across all debt entries (payments, interest charges, fees, adjustments)
    # for accurate backward end-of-month balance reconstruction from today's live balance.
    monthly_balance_delta_all: dict[str, Decimal] = {}
    # Monthly actual payment totals within the active plan window (for apples-to-apples plan progress KPIs)
    monthly_actual_plan: dict[str, Decimal] = {}
    for entry in eligible_payments:
        ym = _format_ym(entry.payment_date)
        bal_delta = effective_balance_delta(entry)
        monthly_balance_delta_all[ym] = quantize_money(
            monthly_balance_delta_all.get(ym, ZERO) + bal_delta
        )
        if entry.entry_type == DebtEntryType.payment.value:
            amt = _to_money(entry.amount)
            monthly_actual_all[ym] = quantize_money(monthly_actual_all.get(ym, ZERO) + amt)
            if entry.payment_date >= plan.plan_start_date:
                monthly_actual_plan[ym] = quantize_money(monthly_actual_plan.get(ym, ZERO) + amt)

    if eligible_payments:
        earliest_payment_ym = min(_format_ym(p.payment_date) for p in eligible_payments)
        first_ym = min(plan_start_ym, earliest_payment_ym)
    else:
        first_ym = plan_start_ym

    end_ym = max(plan_start_ym, current_ym)
    months = _iter_months(first_ym, end_ym)

    # Index planned monthly schedule by YYYY-MM (later month_index wins if duplicate month ever occurs).
    planned_by_ym: dict[str, PayoffPlanSchedulePoint] = {}
    for pt in monthly_schedule:
        planned_by_ym[pt.month] = pt

    last_planned_ym = monthly_schedule[-1].month if monthly_schedule else plan_start_ym

    actual_remaining_balance = quantize_money(
        sum((_to_money(d.balance) for d in debts if d.is_active), ZERO)
    )

    # Reconstruct historical end-of-month actual debt balances backwards from today's actual balance.
    # Because end_balance(m) = end_balance(m-1) + net_delta(m), walking backwards subtracts net_delta(m).
    actual_balance_by_ym: dict[str, Decimal] = {}
    running_balance = actual_remaining_balance
    actual_balance_by_ym[months[-1]] = running_balance
    for idx in range(len(months) - 2, -1, -1):
        next_ym = months[idx + 1]
        running_balance = max(
            ZERO,
            quantize_money(running_balance - monthly_balance_delta_all.get(next_ym, ZERO)),
        )
        actual_balance_by_ym[months[idx]] = running_balance

    series: list[PlanActualMonthPoint] = []
    running_actual_cumulative = ZERO
    last_planned_balance: Decimal | None = None
    last_planned_cumulative: Decimal | None = None

    for ym in months:
        actual_monthly = monthly_actual_all.get(ym, ZERO)
        if ym >= plan_start_ym:
            running_actual_cumulative = quantize_money(
                running_actual_cumulative + monthly_actual_plan.get(ym, ZERO)
            )
            if ym in planned_by_ym:
                pt = planned_by_ym[ym]
                p_bal: Decimal | None = pt.planned_remaining_balance
                p_cum: Decimal | None = pt.planned_cumulative_paid
                p_mo: Decimal | None = pt.planned_monthly_payment
            elif ym > last_planned_ym:
                p_bal = ZERO
                p_cum = projected_total_paid
                p_mo = ZERO
            else:
                p_bal = last_planned_balance if last_planned_balance is not None else _to_money(plan.baseline_total_debt)
                p_cum = last_planned_cumulative if last_planned_cumulative is not None else ZERO
                p_mo = ZERO
            last_planned_balance = p_bal
            last_planned_cumulative = p_cum
        else:
            p_bal = None
            p_cum = None
            p_mo = None

        series.append(
            PlanActualMonthPoint(
                month=ym,
                planned_balance=p_bal,
                actual_balance=actual_balance_by_ym[ym],
                planned_cumulative_paid=p_cum,
                actual_cumulative_paid=running_actual_cumulative,
                actual_monthly_paid=actual_monthly,
                planned_monthly_payment=p_mo,
            )
        )

    latest = series[-1]
    planned_paid_to_date = latest.planned_cumulative_paid if latest.planned_cumulative_paid is not None else ZERO
    actual_paid_to_date = latest.actual_cumulative_paid
    payment_variance = quantize_money(actual_paid_to_date - planned_paid_to_date)

    planned_remaining_balance = (
        latest.planned_balance
        if latest.planned_balance is not None
        else _to_money(plan.baseline_total_debt)
    )
    balance_variance = quantize_money(planned_remaining_balance - actual_remaining_balance)

    baseline_total = _to_money(plan.baseline_total_debt)
    if actual_remaining_balance == ZERO and baseline_total > ZERO:
        plan_status: Literal["ahead", "on_track", "behind"] = (
            "ahead" if planned_remaining_balance > ZERO else "on_track"
        )
    elif payment_variance > ON_TRACK_TOLERANCE:
        plan_status = "ahead"
    elif payment_variance < -ON_TRACK_TOLERANCE:
        plan_status = "behind"
    else:
        plan_status = "on_track"

    strategy_val: Literal["avalanche", "snowball"] = (
        "snowball" if plan.strategy == "snowball" else "avalanche"
    )

    return PayoffPlanComparisonResponse(
        plan_id=plan.id,
        strategy=strategy_val,
        plan_start_date=plan.plan_start_date,
        goal_date=plan.goal_date,
        as_of_date=effective_as_of,
        target_monthly_payment=_to_money(plan.target_monthly_payment),
        baseline_total_debt=baseline_total,
        planned_paid_to_date=planned_paid_to_date,
        actual_paid_to_date=actual_paid_to_date,
        payment_variance=payment_variance,
        planned_remaining_balance=planned_remaining_balance,
        actual_remaining_balance=actual_remaining_balance,
        balance_variance=balance_variance,
        status=plan_status,
        series=series,
    )
