import calendar
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal

from app.models import AssetAccount, DebtAccount, ScheduledCashflow, ScheduledDebtCharge
from app.schemas.analytics import (
    CashflowForecastResponse,
    CashflowProjectionPoint,
    DashboardSummaryResponse,
)
from app.schemas.common import CashflowFrequency, PayoffStrategy, quantize_money
from app.services.debt_service import monthly_equivalent_amount
from app.services.payoff_engine import add_months, compute_debt_summary, simulate_payoff

ZERO = Decimal("0.00")
LIQUID_ACCOUNT_TYPES = frozenset({"checking", "savings"})


def _to_money(value: Decimal | int | float | str) -> Decimal:
    if isinstance(value, Decimal):
        return quantize_money(value)
    return quantize_money(Decimal(str(value)))


def advance_cashflow_date(
    current_date: date,
    frequency: CashflowFrequency | str,
) -> date | None:
    """Advance a scheduled cashflow date by one interval, or None for one_time."""
    freq = frequency.value if isinstance(frequency, CashflowFrequency) else str(frequency)

    if freq == CashflowFrequency.one_time.value:
        return None
    if freq == CashflowFrequency.weekly.value:
        return current_date + timedelta(days=7)
    if freq == CashflowFrequency.bi_weekly.value:
        return current_date + timedelta(days=14)
    if freq == CashflowFrequency.semi_monthly.value:
        last_day = calendar.monthrange(current_date.year, current_date.month)[1]
        if current_date.day == 1:
            return date(current_date.year, current_date.month, 15)
        if current_date.day < 15:
            return date(current_date.year, current_date.month, min(current_date.day + 15, last_day))
        next_month_first = add_months(date(current_date.year, current_date.month, 1), 1)
        if current_date.day == 15:
            return next_month_first
        next_last_day = calendar.monthrange(next_month_first.year, next_month_first.month)[1]
        return date(
            next_month_first.year,
            next_month_first.month,
            min(current_date.day - 15, next_last_day),
        )
    if freq == CashflowFrequency.monthly.value:
        return add_months(current_date, 1)
    if freq == CashflowFrequency.quarterly.value:
        return add_months(current_date, 3)
    if freq == CashflowFrequency.annually.value:
        return add_months(current_date, 12)

    raise ValueError(f"Unsupported cashflow frequency: {freq}")


def advance_scheduled_cashflow_in_place(cashflow: ScheduledCashflow) -> None:
    """Advance next_date after execution; deactivate if one_time or past end_date."""
    next_dt = advance_cashflow_date(cashflow.next_date, cashflow.frequency)
    if next_dt is None:
        cashflow.is_active = False
        return

    cashflow.next_date = next_dt
    if cashflow.end_date is not None and next_dt > cashflow.end_date:
        cashflow.is_active = False


def iter_cashflow_occurrences(
    anchor_date: date,
    frequency: CashflowFrequency | str,
    end_date: date | None,
    window_start: date,
    window_end: date,
) -> list[date]:
    """Generate all occurrence dates of a scheduled cashflow within [window_start, window_end]."""
    freq = frequency.value if isinstance(frequency, CashflowFrequency) else str(frequency)
    effective_end = min(window_end, end_date) if end_date is not None else window_end
    if effective_end < window_start:
        return []

    if freq == CashflowFrequency.one_time.value:
        if window_start <= anchor_date <= effective_end:
            return [anchor_date]
        return []

    occurrences: list[date] = []

    month_steps = {
        CashflowFrequency.monthly.value: 1,
        CashflowFrequency.quarterly.value: 3,
        CashflowFrequency.annually.value: 12,
    }
    max_iterations = 5000
    if freq in month_steps:
        step = month_steps[freq]
        k = 0
        if anchor_date < window_start:
            month_diff = (window_start.year - anchor_date.year) * 12 + (window_start.month - anchor_date.month)
            k = max(0, (month_diff // step) - 1)
        iters = 0
        while iters < max_iterations:
            occ = add_months(anchor_date, k * step)
            if occ > effective_end:
                break
            if occ >= window_start:
                occurrences.append(occ)
            k += 1
            iters += 1
        return occurrences

    occ = anchor_date
    iters = 0
    while occ <= effective_end and iters < max_iterations:
        if occ >= window_start:
            occurrences.append(occ)
        next_occ = advance_cashflow_date(occ, freq)
        if next_occ is None or next_occ <= occ:
            break
        occ = next_occ
        iters += 1
    return occurrences


def _iter_year_months(start_date: date, end_date: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = start_date.year, start_date.month
    while (year, month) <= (end_date.year, end_date.month) and len(months) < 1200:
        months.append((year, month))
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
    return months


def compute_cashflow_forecast(
    assets: Sequence[AssetAccount],
    scheduled_cashflows: Sequence[ScheduledCashflow],
    debts: Sequence[DebtAccount],
    *,
    scheduled_debt_charges: Sequence[ScheduledDebtCharge] = (),
    days: int = 90,
    start_date: date | None = None,
    low_balance_threshold: Decimal = ZERO,
    asset_account_id: int | None = None,
    asset_ids: set[int] | None = None,
) -> CashflowForecastResponse:
    """Project day-by-day liquid cash balances over the requested window (e.g., 30/60/90 days)."""
    forecast_start = start_date or date.today()
    forecast_end = forecast_start + timedelta(days=days)
    threshold = _to_money(low_balance_threshold)

    if asset_account_id is not None:
        target_assets = [a for a in assets if a.id == asset_account_id]
        point_asset_id = asset_account_id
    elif asset_ids is not None:
        target_assets = [a for a in assets if a.id in asset_ids]
        point_asset_id = target_assets[0].id if len(target_assets) == 1 else 0
    else:
        target_assets = [a for a in assets if a.account_type in LIQUID_ACCOUNT_TYPES]
        point_asset_id = target_assets[0].id if len(target_assets) == 1 else 0

    target_asset_ids = {a.id for a in target_assets}
    starting_liquid_balance = quantize_money(
        sum((_to_money(a.balance) for a in target_assets), ZERO)
    )

    active_cashflows = [cf for cf in scheduled_cashflows if cf.is_active]
    # Any debt already linked to an active scheduled cashflow is excluded from
    # unlinked debt due-date projection to guarantee zero double-counting.
    linked_debt_ids = {
        cf.linked_debt_id for cf in active_cashflows if cf.linked_debt_id is not None
    }

    active_debt_map = {d.id: d for d in debts if d.is_active}
    active_debt_charges = [
        charge
        for charge in scheduled_debt_charges
        if charge.is_active and charge.debt_account_id in active_debt_map
    ]
    estimated_monthly_debt_charges = quantize_money(
        sum(
            (
                monthly_equivalent_amount(charge.estimated_amount, charge.frequency)
                for charge in active_debt_charges
            ),
            ZERO,
        )
    )

    daily_events: dict[date, list[tuple[Decimal, str]]] = defaultdict(list)
    daily_debt_charges: dict[date, list[tuple[Decimal, str]]] = defaultdict(list)
    debt_charges_by_debt_date: dict[int, dict[date, Decimal]] = defaultdict(
        lambda: defaultdict(lambda: ZERO)
    )

    for charge in sorted(active_debt_charges, key=lambda c: c.id):
        debt_obj = active_debt_map[charge.debt_account_id]
        amt = _to_money(charge.estimated_amount)
        label = f"+${amt:.2f} {debt_obj.name}: {charge.title} (est. debt charge)"
        for occ in iter_cashflow_occurrences(
            charge.next_date,
            charge.frequency,
            charge.end_date,
            forecast_start,
            forecast_end,
        ):
            daily_debt_charges[occ].append((amt, label))
            debt_charges_by_debt_date[charge.debt_account_id][occ] = quantize_money(
                debt_charges_by_debt_date[charge.debt_account_id][occ] + amt
            )

    for cf in active_cashflows:
        amt = _to_money(cf.amount)
        if cf.flow_type == "transfer":
            src_in = cf.asset_account_id in target_asset_ids
            dst_in = (
                cf.to_asset_account_id is not None
                and cf.to_asset_account_id in target_asset_ids
            )
            if not src_in and not dst_in:
                continue
            if src_in and dst_in:
                # Internal liquid-to-liquid transfer is net-zero on total liquid cash.
                signed = ZERO
                label = f"$0.00 {cf.title} (internal transfer ${amt:.2f})"
            elif src_in:
                signed = -amt
                label = f"-${amt:.2f} {cf.title}"
            else:
                signed = amt
                label = f"+${amt:.2f} {cf.title}"
        else:
            if cf.asset_account_id not in target_asset_ids:
                continue
            if cf.flow_type == "deposit":
                signed = amt
                label = f"+${amt:.2f} {cf.title}"
            else:
                signed = -amt
                label = f"-${amt:.2f} {cf.title}"

        for occ in iter_cashflow_occurrences(
            cf.next_date,
            cf.frequency,
            cf.end_date,
            forecast_start,
            forecast_end,
        ):
            daily_events[occ].append((signed, label))

    # Project unlinked active debt minimum payments on their monthly due_day in aggregate mode.
    # Estimated debt charges occurring on/before a due date feed into the debt's projected balance
    # without directly debiting liquid cash (liquid outflow happens on the payment date).
    if asset_account_id is None:
        year_months = _iter_year_months(forecast_start, forecast_end)
        for debt in sorted(debts, key=lambda d: d.id):
            if not debt.is_active or debt.id in linked_debt_ids:
                continue
            remaining_balance = _to_money(debt.balance)
            min_pay = _to_money(debt.min_payment)
            scheduled_charge_dates = debt_charges_by_debt_date.get(debt.id, {})
            if min_pay <= ZERO or (remaining_balance <= ZERO and not scheduled_charge_dates):
                continue

            due_dates: list[date] = []
            for year, month in year_months:
                due_day = min(debt.due_day, calendar.monthrange(year, month)[1])
                due_date = date(year, month, due_day)
                if forecast_start <= due_date <= forecast_end:
                    due_dates.append(due_date)

            all_dates = sorted(set(due_dates) | set(scheduled_charge_dates.keys()))
            due_date_set = set(due_dates)
            for ev_date in all_dates:
                charge_amt = scheduled_charge_dates.get(ev_date, ZERO)
                if charge_amt > ZERO:
                    remaining_balance = quantize_money(remaining_balance + charge_amt)
                if ev_date in due_date_set and remaining_balance > ZERO:
                    payment = min(min_pay, remaining_balance)
                    remaining_balance = quantize_money(remaining_balance - payment)
                    daily_events[ev_date].append(
                        (-payment, f"-${payment:.2f} {debt.name} (min payment due)")
                    )

    running_balance = starting_liquid_balance
    lowest_balance: Decimal | None = None
    lowest_balance_date: date | None = None
    negative_balance_dates: list[date] = []
    low_balance_dates: list[date] = []
    projected_debt_charges_total = ZERO
    points: list[CashflowProjectionPoint] = []

    current_day = forecast_start
    while current_day <= forecast_end:
        events_today = daily_events.get(current_day, [])
        day_delta = quantize_money(sum((delta for delta, _ in events_today), ZERO))
        running_balance = quantize_money(running_balance + day_delta)

        debt_charges_today = daily_debt_charges.get(current_day, [])
        day_debt_charges = quantize_money(sum((amt for amt, _ in debt_charges_today), ZERO))
        projected_debt_charges_total = quantize_money(
            projected_debt_charges_total + day_debt_charges
        )

        is_negative = running_balance < ZERO
        is_low_balance = is_negative or (threshold > ZERO and running_balance < threshold)

        if is_negative:
            negative_balance_dates.append(current_day)
        if is_low_balance:
            low_balance_dates.append(current_day)

        if lowest_balance is None or running_balance < lowest_balance:
            lowest_balance = running_balance
            lowest_balance_date = current_day

        points.append(
            CashflowProjectionPoint(
                projection_date=current_day,
                asset_account_id=point_asset_id,
                projected_balance=running_balance,
                delta=day_delta,
                events=[label for _, label in events_today],
                debt_charges_delta=day_debt_charges,
                debt_charge_events=[label for _, label in debt_charges_today],
                is_negative=is_negative,
                is_low_balance=is_low_balance,
            )
        )
        current_day += timedelta(days=1)

    return CashflowForecastResponse(
        start_date=forecast_start,
        end_date=forecast_end,
        starting_liquid_balance=starting_liquid_balance,
        has_negative_balance_warning=bool(negative_balance_dates),
        has_low_balance_warning=bool(low_balance_dates),
        low_balance_threshold=threshold,
        lowest_balance=lowest_balance if lowest_balance is not None else starting_liquid_balance,
        lowest_balance_date=lowest_balance_date,
        negative_balance_dates=negative_balance_dates,
        low_balance_dates=low_balance_dates,
        projected_debt_charges_total=projected_debt_charges_total,
        estimated_monthly_debt_charges=estimated_monthly_debt_charges,
        points=points,
    )


def compute_dashboard_summary(
    assets: Sequence[AssetAccount],
    debts: Sequence[DebtAccount],
    scheduled_cashflows: Sequence[ScheduledCashflow],
    *,
    scheduled_debt_charges: Sequence[ScheduledDebtCharge] = (),
    today: date | None = None,
) -> DashboardSummaryResponse:
    """Compute Net Worth ((Checking + Savings) + Investments + Property - Total Debt) and dashboard KPIs."""
    ref_date = today or date.today()
    liquid_assets = quantize_money(
        sum(
            (_to_money(a.balance) for a in assets if a.account_type in LIQUID_ACCOUNT_TYPES),
            ZERO,
        )
    )
    investment_assets = quantize_money(
        sum(
            (_to_money(a.balance) for a in assets if a.account_type in ("investment", "annuity")),
            ZERO,
        )
    )
    property_total = quantize_money(
        sum(
            (_to_money(a.balance) for a in assets if a.account_type == "property"),
            ZERO,
        )
    )
    total_assets = quantize_money(liquid_assets + investment_assets + property_total)

    debt_summary = compute_debt_summary(debts, scheduled_charges=scheduled_debt_charges)
    mortgage_debt = quantize_money(
        sum(
            (_to_money(d.balance) for d in debts if d.is_active and d.category == "mortgage"),
            ZERO,
        )
    )
    home_equity = quantize_money(property_total - mortgage_debt)
    net_worth = quantize_money(total_assets - debt_summary.total_debt)

    window_end = ref_date + timedelta(days=14)
    liquid_asset_ids = {a.id for a in assets if a.account_type in LIQUID_ACCOUNT_TYPES}
    active_cashflows = [cf for cf in scheduled_cashflows if cf.is_active]
    linked_debt_ids = {
        cf.linked_debt_id for cf in active_cashflows if cf.linked_debt_id is not None
    }

    upcoming_cashflows_count = 0
    upcoming_14d_obligations = ZERO
    for cf in active_cashflows:
        occs = iter_cashflow_occurrences(
            cf.next_date,
            cf.frequency,
            cf.end_date,
            ref_date,
            window_end,
        )
        if occs:
            upcoming_cashflows_count += len(occs)
            if cf.flow_type == "debit":
                upcoming_14d_obligations = quantize_money(
                    upcoming_14d_obligations + (_to_money(cf.amount) * len(occs))
                )
            elif cf.flow_type == "transfer":
                src_is_liquid = cf.asset_account_id in liquid_asset_ids
                dst_is_liquid = (
                    cf.to_asset_account_id is not None
                    and cf.to_asset_account_id in liquid_asset_ids
                )
                if src_is_liquid and not dst_is_liquid:
                    upcoming_14d_obligations = quantize_money(
                        upcoming_14d_obligations + (_to_money(cf.amount) * len(occs))
                    )

    year_months = _iter_year_months(ref_date, window_end)
    for debt in debts:
        if not debt.is_active or debt.id in linked_debt_ids:
            continue
        bal = _to_money(debt.balance)
        min_pay = _to_money(debt.min_payment)
        if bal <= ZERO or min_pay <= ZERO:
            continue
        for year, month in year_months:
            due_day = min(debt.due_day, calendar.monthrange(year, month)[1])
            due_date = date(year, month, due_day)
            if ref_date <= due_date <= window_end:
                upcoming_14d_obligations = quantize_money(
                    upcoming_14d_obligations + min(min_pay, bal)
                )

    avalanche_sim = simulate_payoff(
        debts,
        strategy=PayoffStrategy.avalanche,
        start_date=ref_date,
        scheduled_charges=scheduled_debt_charges,
        include_estimated_charges=True,
    )

    return DashboardSummaryResponse(
        total_debt=debt_summary.total_debt,
        liquid_assets=liquid_assets,
        investment_assets=investment_assets,
        property_total=property_total,
        mortgage_debt=mortgage_debt,
        home_equity=home_equity,
        total_assets=total_assets,
        net_worth=net_worth,
        total_min_monthly_debt_payment=debt_summary.total_monthly_minimums,
        weighted_avg_apr=debt_summary.weighted_avg_apr,
        credit_utilization_pct=debt_summary.credit_utilization_pct,
        active_debt_count=debt_summary.active_debt_count,
        asset_account_count=len(assets),
        upcoming_cashflows_count=upcoming_cashflows_count,
        upcoming_14d_obligations_amount=upcoming_14d_obligations,
        estimated_monthly_debt_charges=debt_summary.estimated_monthly_debt_charges,
        estimated_debt_free_date=avalanche_sim.debt_free_date,
    )
