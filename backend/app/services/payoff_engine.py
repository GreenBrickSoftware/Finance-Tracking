import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.models import DebtAccount
from app.schemas.analytics import (
    DebtSummaryResponse,
    PayoffAccountSummary,
    PayoffComparisonResponse,
    PayoffSchedulePoint,
    PayoffSimulationResponse,
)
from app.schemas.common import PayoffStrategy, quantize_apr, quantize_money

ZERO = Decimal("0.00")
ZERO_APR = Decimal("0.000")
HUNDRED = Decimal("100")
TWELVE = Decimal("12")
DEFAULT_MAX_MONTHS = 600  # 50-year ceiling prevents infinite loops on negative amortization


def add_months(base_date: date, months: int) -> date:
    """Add calendar months to a date, clamping the day to the target month's length."""
    total_months = (base_date.year * 12 + (base_date.month - 1)) + months
    year = total_months // 12
    month = (total_months % 12) + 1
    day = min(base_date.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _to_money(value: Decimal | int | float | str) -> Decimal:
    if isinstance(value, Decimal):
        return quantize_money(value)
    return quantize_money(Decimal(str(value)))


def _to_apr(value: Decimal | int | float | str) -> Decimal:
    if isinstance(value, Decimal):
        return quantize_apr(value)
    return quantize_apr(Decimal(str(value)))


def compute_debt_summary(debts: Sequence[DebtAccount]) -> DebtSummaryResponse:
    """Compute portfolio debt KPIs: total debt, weighted APR, monthly minimums, credit utilization."""
    active_debts = [d for d in debts if d.is_active]

    total_debt = quantize_money(sum((_to_money(d.balance) for d in active_debts), ZERO))
    total_monthly_minimums = quantize_money(
        sum((_to_money(d.min_payment) for d in active_debts if _to_money(d.balance) > ZERO), ZERO)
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
    )


@dataclass
class _SimDebt:
    id: int
    name: str
    balance: Decimal
    apr: Decimal
    min_payment: Decimal
    total_interest: Decimal = ZERO
    total_paid: Decimal = ZERO
    payoff_month: int | None = None


def _priority_key(debt: _SimDebt, strategy: PayoffStrategy) -> tuple[Decimal, Decimal, int]:
    if strategy == PayoffStrategy.avalanche:
        return (-debt.apr, debt.balance, debt.id)
    if strategy == PayoffStrategy.snowball:
        return (debt.balance, -debt.apr, debt.id)
    return (Decimal(debt.id), debt.balance, debt.id)


def simulate_payoff(
    debts: Sequence[DebtAccount],
    *,
    strategy: PayoffStrategy,
    extra_monthly_payment: Decimal = ZERO,
    lump_sum_payment: Decimal = ZERO,
    start_date: date | None = None,
    max_months: int = DEFAULT_MAX_MONTHS,
) -> PayoffSimulationResponse:
    """Run a month-by-month Decimal payoff simulation for a single strategy."""
    sim_start = start_date or date.today()
    extra = _to_money(extra_monthly_payment) if strategy != PayoffStrategy.minimums_only else ZERO
    lump = _to_money(lump_sum_payment) if strategy != PayoffStrategy.minimums_only else ZERO

    sim_debts = [
        _SimDebt(
            id=d.id,
            name=d.name,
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
            interest_saved_vs_minimums=ZERO,
            months_saved_vs_minimums=0,
            capped_at_max_months=False,
            accounts=[],
            timeline=[],
        )

    cumulative_interest = ZERO
    cumulative_principal = ZERO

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
            balances_by_debt={d.id: d.balance for d in sim_debts},
        )
    ]

    # Fixed monthly snowball/avalanche budget keeps freed minimums rolling forward.
    total_monthly_budget = quantize_money(sum((d.min_payment for d in sim_debts), ZERO) + extra)

    months_elapsed = 0
    while any(d.balance > ZERO for d in sim_debts) and months_elapsed < max_months:
        months_elapsed += 1
        month_date = add_months(sim_start, months_elapsed)

        accrued_interest: dict[int, Decimal] = {}
        for d in sim_debts:
            if d.balance > ZERO and d.apr > ZERO_APR:
                monthly_rate = (d.apr / HUNDRED) / TWELVE
                accrued_interest[d.id] = quantize_money(d.balance * monthly_rate)
            else:
                accrued_interest[d.id] = ZERO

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

        timeline.append(
            PayoffSchedulePoint(
                month_index=months_elapsed,
                month_date=month_date,
                total_balance=quantize_money(sum((d.balance for d in sim_debts), ZERO)),
                total_interest_paid=cumulative_interest,
                total_principal_paid=cumulative_principal,
                balances_by_debt={d.id: d.balance for d in sim_debts},
            )
        )

    capped = any(d.balance > ZERO for d in sim_debts)
    debt_free_date = None if capped else add_months(sim_start, months_elapsed)

    total_interest = quantize_money(sum((d.total_interest for d in sim_debts), ZERO))
    total_paid = quantize_money(sum((d.total_paid for d in sim_debts), ZERO))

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
        )
        for d in sorted(
            sim_debts,
            key=lambda d: (
                d.payoff_month if d.payoff_month is not None else max_months + 1,
                d.id,
            ),
        )
    ]

    return PayoffSimulationResponse(
        strategy=strategy,
        debt_free_date=debt_free_date,
        months_to_debt_free=months_elapsed,
        total_interest=total_interest,
        total_paid=total_paid,
        interest_saved_vs_minimums=ZERO,
        months_saved_vs_minimums=0,
        capped_at_max_months=capped,
        accounts=account_summaries,
        timeline=timeline,
    )


def compare_payoff_strategies(
    debts: Sequence[DebtAccount],
    *,
    extra_monthly_payment: Decimal = ZERO,
    lump_sum_payment: Decimal = ZERO,
    start_date: date | None = None,
    max_months: int = DEFAULT_MAX_MONTHS,
) -> PayoffComparisonResponse:
    """Compare Minimums-Only vs. Debt Avalanche vs. Debt Snowball side-by-side."""
    sim_start = start_date or date.today()

    minimums_only = simulate_payoff(
        debts,
        strategy=PayoffStrategy.minimums_only,
        extra_monthly_payment=ZERO,
        lump_sum_payment=ZERO,
        start_date=sim_start,
        max_months=max_months,
    )
    avalanche = simulate_payoff(
        debts,
        strategy=PayoffStrategy.avalanche,
        extra_monthly_payment=extra_monthly_payment,
        lump_sum_payment=lump_sum_payment,
        start_date=sim_start,
        max_months=max_months,
    )
    snowball = simulate_payoff(
        debts,
        strategy=PayoffStrategy.snowball,
        extra_monthly_payment=extra_monthly_payment,
        lump_sum_payment=lump_sum_payment,
        start_date=sim_start,
        max_months=max_months,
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
    )
