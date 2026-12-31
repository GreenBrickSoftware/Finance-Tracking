from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
import re

from app.models import AssetAccount, DebtAccount, DebtPayment
from app.schemas.analytics import (
    HistoricalDebtSummary,
    HistoricalMonthPoint,
    HistoricalReportResponse,
)
from app.schemas.common import DebtCategory, DebtEntryType, quantize_money
from app.services.debt_service import ZERO, effective_balance_delta, to_money

_YM_PATTERN = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
MAX_HISTORY_MONTHS = 60
DEFAULT_HISTORY_MONTHS = 6
LIQUID_ACCOUNT_TYPES = frozenset({"checking", "savings"})
INVESTMENT_ACCOUNT_TYPES = frozenset({"investment", "annuity"})


def _parse_ym(raw: str, field_name: str) -> tuple[int, int]:
    cleaned = raw.strip()
    match = _YM_PATTERN.fullmatch(cleaned)
    if not match:
        raise ValueError(f"{field_name} must be in YYYY-MM format")
    year = int(match.group(1))
    month = int(match.group(2))
    if year < 1900 or year > 2100:
        raise ValueError(f"{field_name} year must be between 1900 and 2100")
    return year, month


def _format_ym_tuple(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def _shift_ym(year: int, month: int, delta_months: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta_months
    return total // 12, (total % 12) + 1


def _iter_months(start_ym: str, end_ym: str) -> list[str]:
    sy, sm = _parse_ym(start_ym, "from_month")
    ey, em = _parse_ym(end_ym, "to_month")
    months: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        months.append(_format_ym_tuple(y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months


def resolve_history_month_range(
    from_month: str | None = None,
    to_month: str | None = None,
    *,
    today: date | None = None,
) -> tuple[str, str, list[str]]:
    """Validate and resolve a YYYY-MM month range (default: last 6 calendar months inclusive)."""
    ref_today = today or date.today()
    current_ym = _format_ym_tuple(ref_today.year, ref_today.month)

    if to_month is not None:
        ey, em = _parse_ym(to_month, "to_month")
        resolved_to = _format_ym_tuple(ey, em)
    else:
        ey, em = ref_today.year, ref_today.month
        resolved_to = current_ym

    if from_month is not None:
        sy, sm = _parse_ym(from_month, "from_month")
        resolved_from = _format_ym_tuple(sy, sm)
    else:
        sy, sm = _shift_ym(ey, em, -(DEFAULT_HISTORY_MONTHS - 1))
        resolved_from = _format_ym_tuple(sy, sm)

    if resolved_from > resolved_to:
        raise ValueError("from_month must be on or before to_month")

    months = _iter_months(resolved_from, resolved_to)
    if len(months) > MAX_HISTORY_MONTHS:
        raise ValueError(f"Date range cannot exceed {MAX_HISTORY_MONTHS} months")

    return resolved_from, resolved_to, months


def compute_historical_report(
    debts: Sequence[DebtAccount],
    payments: Sequence[DebtPayment],
    assets: Sequence[AssetAccount],
    *,
    from_month: str | None = None,
    to_month: str | None = None,
    today: date | None = None,
) -> HistoricalReportResponse:
    """Deterministically reconstruct historical monthly debt balances and activity totals."""
    resolved_from, resolved_to, months = resolve_history_month_range(
        from_month,
        to_month,
        today=today,
    )
    requested_month_set = set(months)

    # Track per-debt monthly net balance deltas across ALL history so we can walk backwards
    # accurately from each debt's current balance (active + inactive) to every month in range.
    delta_by_debt_ym: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))

    month_payments: dict[str, Decimal] = defaultdict(lambda: ZERO)
    month_charges: dict[str, Decimal] = defaultdict(lambda: ZERO)
    month_interest: dict[str, Decimal] = defaultdict(lambda: ZERO)
    month_fees: dict[str, Decimal] = defaultdict(lambda: ZERO)
    month_adjustments: dict[str, Decimal] = defaultdict(lambda: ZERO)
    month_net_delta: dict[str, Decimal] = defaultdict(lambda: ZERO)

    debt_payments_total: dict[int, Decimal] = defaultdict(lambda: ZERO)
    debt_charges_total: dict[int, Decimal] = defaultdict(lambda: ZERO)
    debt_interest_total: dict[int, Decimal] = defaultdict(lambda: ZERO)
    debt_fees_total: dict[int, Decimal] = defaultdict(lambda: ZERO)
    debt_adjustments_total: dict[int, Decimal] = defaultdict(lambda: ZERO)
    debt_net_delta_total: dict[int, Decimal] = defaultdict(lambda: ZERO)

    debt_ids = {d.id for d in debts}
    for entry in payments:
        if entry.debt_account_id not in debt_ids:
            continue
        ym = _format_ym_tuple(entry.payment_date.year, entry.payment_date.month)
        delta = effective_balance_delta(entry)
        delta_by_debt_ym[entry.debt_account_id][ym] = quantize_money(
            delta_by_debt_ym[entry.debt_account_id][ym] + delta
        )

        if ym not in requested_month_set:
            continue

        amt = to_money(entry.amount)
        et = entry.entry_type
        did = entry.debt_account_id

        month_net_delta[ym] = quantize_money(month_net_delta[ym] + delta)
        debt_net_delta_total[did] = quantize_money(debt_net_delta_total[did] + delta)

        if et == DebtEntryType.payment.value:
            month_payments[ym] = quantize_money(month_payments[ym] + amt)
            debt_payments_total[did] = quantize_money(debt_payments_total[did] + amt)
            if entry.interest_amount is not None:
                int_amt = to_money(entry.interest_amount)
                month_interest[ym] = quantize_money(month_interest[ym] + int_amt)
                debt_interest_total[did] = quantize_money(debt_interest_total[did] + int_amt)
        elif et == DebtEntryType.charge.value:
            month_charges[ym] = quantize_money(month_charges[ym] + amt)
            debt_charges_total[did] = quantize_money(debt_charges_total[did] + amt)
        elif et == DebtEntryType.interest_charge.value:
            month_interest[ym] = quantize_money(month_interest[ym] + amt)
            debt_interest_total[did] = quantize_money(debt_interest_total[did] + amt)
        elif et == DebtEntryType.fee.value:
            month_fees[ym] = quantize_money(month_fees[ym] + amt)
            debt_fees_total[did] = quantize_money(debt_fees_total[did] + amt)
        elif et == DebtEntryType.adjustment.value:
            month_adjustments[ym] = quantize_money(month_adjustments[ym] + amt)
            debt_adjustments_total[did] = quantize_money(debt_adjustments_total[did] + amt)

    debt_balance_at_ym: dict[int, dict[str, Decimal]] = {}
    debt_summaries: list[HistoricalDebtSummary] = []

    for debt in sorted(debts, key=lambda d: d.id):
        current_bal = to_money(debt.balance)
        bal = current_bal
        debt_deltas = delta_by_debt_ym.get(debt.id, {})

        # Unwind any entries occurring strictly after the requested to_month.
        for future_ym in sorted((m for m in debt_deltas if m > resolved_to), reverse=True):
            bal = max(ZERO, quantize_money(bal - debt_deltas[future_ym]))

        ending_bal = bal
        per_month_balances: dict[str, Decimal] = {}
        for ym in reversed(months):
            per_month_balances[ym] = bal
            bal = max(ZERO, quantize_money(bal - debt_deltas.get(ym, ZERO)))
        starting_bal = bal
        debt_balance_at_ym[debt.id] = per_month_balances

        debt_summaries.append(
            HistoricalDebtSummary(
                debt_account_id=debt.id,
                name=debt.name,
                category=DebtCategory(debt.category),
                is_active=bool(debt.is_active),
                starting_balance=starting_bal,
                ending_balance=ending_bal,
                current_balance=current_bal,
                total_payments=debt_payments_total[debt.id],
                total_charges=debt_charges_total[debt.id],
                total_interest=debt_interest_total[debt.id],
                total_fees=debt_fees_total[debt.id],
                total_adjustments=debt_adjustments_total[debt.id],
                net_balance_change=debt_net_delta_total[debt.id],
            )
        )

    month_points: list[HistoricalMonthPoint] = []
    total_payments = ZERO
    total_charges = ZERO
    total_interest = ZERO
    total_fees = ZERO
    total_adjustments = ZERO

    for ym in months:
        ending_debt_bal = quantize_money(
            sum((debt_balance_at_ym[d.id][ym] for d in debts), ZERO)
        )
        m_pay = month_payments[ym]
        m_chg = month_charges[ym]
        m_int = month_interest[ym]
        m_fee = month_fees[ym]
        m_adj = month_adjustments[ym]
        m_net = month_net_delta[ym]

        total_payments = quantize_money(total_payments + m_pay)
        total_charges = quantize_money(total_charges + m_chg)
        total_interest = quantize_money(total_interest + m_int)
        total_fees = quantize_money(total_fees + m_fee)
        total_adjustments = quantize_money(total_adjustments + m_adj)

        month_points.append(
            HistoricalMonthPoint(
                month=ym,
                ending_debt_balance=ending_debt_bal,
                payments=m_pay,
                charges=m_chg,
                interest=m_int,
                fees=m_fee,
                adjustments=m_adj,
                net_balance_change=m_net,
            )
        )

    current_liquid_assets = quantize_money(
        sum(
            (to_money(a.balance) for a in assets if a.account_type in LIQUID_ACCOUNT_TYPES),
            ZERO,
        )
    )
    current_investment_assets = quantize_money(
        sum(
            (to_money(a.balance) for a in assets if a.account_type in INVESTMENT_ACCOUNT_TYPES),
            ZERO,
        )
    )
    current_property_total = quantize_money(
        sum(
            (to_money(a.balance) for a in assets if a.account_type == "property"),
            ZERO,
        )
    )
    current_total_assets = quantize_money(
        current_liquid_assets + current_investment_assets + current_property_total
    )
    current_total_debt = quantize_money(
        sum((to_money(d.balance) for d in debts if d.is_active), ZERO)
    )
    current_net_worth = quantize_money(current_total_assets - current_total_debt)

    return HistoricalReportResponse(
        from_month=resolved_from,
        to_month=resolved_to,
        months=month_points,
        total_payments=total_payments,
        total_charges=total_charges,
        total_interest=total_interest,
        total_fees=total_fees,
        total_adjustments=total_adjustments,
        current_total_debt=current_total_debt,
        current_total_assets=current_total_assets,
        current_liquid_assets=current_liquid_assets,
        current_investment_assets=current_investment_assets,
        current_property_total=current_property_total,
        current_net_worth=current_net_worth,
        debts=debt_summaries,
    )
