from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DebtAccount, DebtPayment, ScheduledDebtCharge, utcnow
from app.schemas.common import CashflowFrequency, DebtEntryType, quantize_money
from app.schemas.debt import validate_debt_entry_amount_and_breakdown

ZERO = Decimal("0.00")
_TWELVE = Decimal("12")
_FIFTY_TWO = Decimal("52")
_TWENTY_SIX = Decimal("26")
_TWO = Decimal("2")
_THREE = Decimal("3")


def to_money(value: Decimal | int | float | str) -> Decimal:
    """Convert any numeric value to quantized 2-decimal-place Decimal."""
    if isinstance(value, Decimal):
        return quantize_money(value)
    return quantize_money(Decimal(str(value)))


def payment_has_breakdown(
    principal_amount: Decimal | None,
    interest_amount: Decimal | None,
    escrow_amount: Decimal | None,
) -> bool:
    """Return True when any Principal/Interest/Escrow breakdown field is populated."""
    return (
        principal_amount is not None
        or interest_amount is not None
        or escrow_amount is not None
    )


def effective_balance_reduction(payment: DebtPayment) -> Decimal:
    """Return the portion of a payment entry that reduces the parent debt account's balance."""
    if payment.entry_type != DebtEntryType.payment.value:
        return ZERO
    if payment_has_breakdown(
        payment.principal_amount,
        payment.interest_amount,
        payment.escrow_amount,
    ):
        return to_money(payment.principal_amount or ZERO)
    return to_money(payment.amount)


def _compute_balance_delta(
    entry_type: str,
    amount: Decimal,
    principal_amount: Decimal | None,
) -> Decimal:
    """Compute signed debt balance change for an entry (negative reduces, positive increases)."""
    if entry_type == DebtEntryType.payment.value:
        reduction = principal_amount if principal_amount is not None else amount
        return quantize_money(-reduction)
    return quantize_money(amount)


def effective_balance_delta(payment: DebtPayment) -> Decimal:
    """Return the exact signed balance delta applied to the parent debt account by this entry."""
    if payment.applied_balance_delta is not None:
        return to_money(payment.applied_balance_delta)
    if payment.entry_type == DebtEntryType.payment.value:
        return quantize_money(-effective_balance_reduction(payment))
    return to_money(payment.amount)


def apply_debt_payment(
    db: Session,
    debt: DebtAccount,
    user_id: int,
    amount: Decimal | None,
    payment_date: date,
    note: str | None = None,
    *,
    entry_type: DebtEntryType | str = DebtEntryType.payment,
    principal_amount: Decimal | None = None,
    interest_amount: Decimal | None = None,
    escrow_amount: Decimal | None = None,
    source_asset_id: int | None = None,
) -> DebtPayment:
    """Stage an atomic debt entry (payment, interest charge, fee, or adjustment) and balance update.

    - ``payment``: reduces ``debt.balance`` by ``principal_amount`` (when split) or ``amount``,
      floored at ``0.00``. Reaching ``0.00`` leaves ``debt.is_active`` unchanged (deactivation
      is strictly manual).
    - ``interest_charge`` / ``fee`` / positive ``adjustment``: increases ``debt.balance`` by
      ``amount`` and reactivates ``is_active = True`` when balance becomes ``> 0.00``.
    - negative ``adjustment``: reduces ``debt.balance`` by ``abs(amount)`` without counting as a
      payment, floored at ``0.00`` without changing ``debt.is_active``.

    Caller commits the session so multi-table operations stay in a single transaction.
    """
    et = entry_type.value if isinstance(entry_type, DebtEntryType) else str(entry_type)
    if source_asset_id is not None and et != DebtEntryType.payment.value:
        raise ValueError("source_asset_id is only valid when entry_type is 'payment'")
    resolved_amount, resolved_p, resolved_i, resolved_e = validate_debt_entry_amount_and_breakdown(
        et,
        to_money(amount) if amount is not None else None,
        to_money(principal_amount) if principal_amount is not None else None,
        to_money(interest_amount) if interest_amount is not None else None,
        to_money(escrow_amount) if escrow_amount is not None else None,
        require_amount_if_no_breakdown=True,
    )
    assert resolved_amount is not None

    balance_delta = _compute_balance_delta(et, resolved_amount, resolved_p)
    current_balance = to_money(debt.balance)
    new_balance = max(ZERO, quantize_money(current_balance + balance_delta))
    applied_delta = quantize_money(new_balance - current_balance)

    debt.balance = new_balance
    if balance_delta > ZERO and new_balance > ZERO:
        debt.is_active = True
    debt.updated_at = utcnow()

    payment = DebtPayment(
        debt_account_id=debt.id,
        user_id=user_id,
        source_asset_id=source_asset_id,
        entry_type=et,
        amount=resolved_amount,
        principal_amount=resolved_p,
        interest_amount=resolved_i,
        escrow_amount=resolved_e,
        applied_balance_delta=applied_delta,
        payment_date=payment_date,
        note=note,
    )
    db.add(debt)
    db.add(payment)
    return payment


def update_debt_payment(
    db: Session,
    debt: DebtAccount,
    payment: DebtPayment,
    *,
    new_entry_type: DebtEntryType | str | None = None,
    new_amount: Decimal | None = None,
    update_principal: bool = False,
    new_principal_amount: Decimal | None = None,
    update_interest: bool = False,
    new_interest_amount: Decimal | None = None,
    update_escrow: bool = False,
    new_escrow_amount: Decimal | None = None,
    new_payment_date: date | None = None,
    update_note: bool = False,
    new_note: str | None = None,
) -> DebtPayment:
    """Stage an atomic debt entry update and accurately recalculate debt balance without auto-deactivating."""
    old_delta = effective_balance_delta(payment)
    old_has_breakdown = payment_has_breakdown(
        payment.principal_amount,
        payment.interest_amount,
        payment.escrow_amount,
    )
    target_entry_type = (
        new_entry_type.value
        if isinstance(new_entry_type, DebtEntryType)
        else (str(new_entry_type) if new_entry_type is not None else payment.entry_type)
    )
    any_breakdown_updated = update_principal or update_interest or update_escrow
    target_amount = to_money(new_amount) if new_amount is not None else to_money(payment.amount)

    if target_entry_type != DebtEntryType.payment.value:
        cand_p = (
            to_money(new_principal_amount)
            if (update_principal and new_principal_amount is not None)
            else None
        )
        cand_i = (
            to_money(new_interest_amount)
            if (update_interest and new_interest_amount is not None)
            else None
        )
        cand_e = (
            to_money(new_escrow_amount)
            if (update_escrow and new_escrow_amount is not None)
            else None
        )
    elif any_breakdown_updated:
        cand_p = (
            to_money(new_principal_amount)
            if (update_principal and new_principal_amount is not None)
            else (None if update_principal else payment.principal_amount)
        )
        cand_i = (
            to_money(new_interest_amount)
            if (update_interest and new_interest_amount is not None)
            else (None if update_interest else payment.interest_amount)
        )
        cand_e = (
            to_money(new_escrow_amount)
            if (update_escrow and new_escrow_amount is not None)
            else (None if update_escrow else payment.escrow_amount)
        )
    elif old_has_breakdown:
        cand_p = payment.principal_amount
        cand_i = payment.interest_amount
        cand_e = payment.escrow_amount
    else:
        cand_p = None
        cand_i = None
        cand_e = None

    resolved_amount, resolved_p, resolved_i, resolved_e = validate_debt_entry_amount_and_breakdown(
        target_entry_type,
        target_amount,
        to_money(cand_p) if cand_p is not None else None,
        to_money(cand_i) if cand_i is not None else None,
        to_money(cand_e) if cand_e is not None else None,
        require_amount_if_no_breakdown=True,
    )
    assert resolved_amount is not None

    new_delta = _compute_balance_delta(target_entry_type, resolved_amount, resolved_p)
    current_balance = to_money(debt.balance)
    pre_entry_balance = max(ZERO, quantize_money(current_balance - old_delta))
    new_balance = max(ZERO, quantize_money(pre_entry_balance + new_delta))
    applied_delta = quantize_money(new_balance - pre_entry_balance)

    if new_balance != current_balance:
        debt.balance = new_balance
        if current_balance == ZERO and new_balance > ZERO:
            debt.is_active = True
        debt.updated_at = utcnow()
        db.add(debt)

    payment.entry_type = target_entry_type
    if target_entry_type != DebtEntryType.payment.value:
        payment.source_asset_id = None
    payment.amount = resolved_amount
    payment.principal_amount = resolved_p
    payment.interest_amount = resolved_i
    payment.escrow_amount = resolved_e
    payment.applied_balance_delta = applied_delta

    if new_payment_date is not None:
        payment.payment_date = new_payment_date

    if update_note:
        payment.note = new_note

    db.add(payment)
    return payment


def get_last_transaction_dates_by_debt(
    db: Session,
    user_id: int,
    debt_ids: Sequence[int],
) -> dict[int, date]:
    """Return ``{debt_account_id: max(payment_date)}`` across all DebtPayment entries.

    Aggregates every debt transaction type (``payment``, ``interest_charge``, ``fee``,
    and ``adjustment``) in a single grouped query without N+1 queries. Debts with no
    recorded entries are omitted from the returned mapping.
    """
    if not debt_ids:
        return {}
    rows = db.execute(
        select(
            DebtPayment.debt_account_id,
            func.max(DebtPayment.payment_date),
        )
        .where(
            DebtPayment.user_id == user_id,
            DebtPayment.debt_account_id.in_(debt_ids),
        )
        .group_by(DebtPayment.debt_account_id)
    ).all()
    return {
        debt_id: last_date
        for debt_id, last_date in rows
        if debt_id is not None and last_date is not None
    }


def delete_debt_payment(
    db: Session,
    debt: DebtAccount,
    payment: DebtPayment,
) -> None:
    """Stage an atomic debt entry deletion and reverse its balance impact without auto-deactivating."""
    current_balance = to_money(debt.balance)
    old_delta = effective_balance_delta(payment)
    new_balance = max(ZERO, quantize_money(current_balance - old_delta))

    debt.balance = new_balance
    if current_balance == ZERO and new_balance > ZERO:
        debt.is_active = True
    debt.updated_at = utcnow()

    db.add(debt)
    db.delete(payment)


def monthly_equivalent_amount(
    amount: Decimal | int | float | str,
    frequency: CashflowFrequency | str,
) -> Decimal:
    """Return the normalized monthly run-rate for a recurring schedule (0.00 for one_time)."""
    amt = to_money(amount)
    freq = frequency.value if isinstance(frequency, CashflowFrequency) else str(frequency)
    if freq == CashflowFrequency.one_time.value:
        return ZERO
    if freq == CashflowFrequency.weekly.value:
        return quantize_money((amt * _FIFTY_TWO) / _TWELVE)
    if freq == CashflowFrequency.bi_weekly.value:
        return quantize_money((amt * _TWENTY_SIX) / _TWELVE)
    if freq == CashflowFrequency.semi_monthly.value:
        return quantize_money(amt * _TWO)
    if freq == CashflowFrequency.monthly.value:
        return amt
    if freq == CashflowFrequency.quarterly.value:
        return quantize_money(amt / _THREE)
    if freq == CashflowFrequency.annually.value:
        return quantize_money(amt / _TWELVE)
    raise ValueError(f"Unsupported schedule frequency: {freq}")


def summarize_scheduled_charges_by_debt(
    db: Session,
    user_id: int,
    debt_ids: Sequence[int],
) -> tuple[set[int], dict[int, Decimal]]:
    """Bulk-query active scheduled debt charges for `debt_ids` without N+1 queries.

    Returns ``(debt_ids_with_active_charge, estimated_monthly_by_debt)``.
    """
    if not debt_ids:
        return set(), {}
    rows = list(
        db.scalars(
            select(ScheduledDebtCharge).where(
                ScheduledDebtCharge.user_id == user_id,
                ScheduledDebtCharge.is_active.is_(True),
                ScheduledDebtCharge.debt_account_id.in_(debt_ids),
            )
        )
    )
    with_charges: set[int] = set()
    monthly_totals: dict[int, Decimal] = {}
    for row in rows:
        with_charges.add(row.debt_account_id)
        monthly_amt = monthly_equivalent_amount(row.estimated_amount, row.frequency)
        monthly_totals[row.debt_account_id] = quantize_money(
            monthly_totals.get(row.debt_account_id, ZERO) + monthly_amt
        )
    return with_charges, monthly_totals


def advance_scheduled_debt_charge_in_place(
    charge: ScheduledDebtCharge,
    *,
    reconciled_date: date,
) -> None:
    """Advance a reconciled estimated charge to its next future cycle without double-counting."""
    from app.services.forecast_engine import advance_cashflow_date

    charge.last_reconciled_date = reconciled_date
    charge.updated_at = utcnow()

    if charge.frequency == CashflowFrequency.one_time.value:
        charge.is_active = False
        return

    next_dt = advance_cashflow_date(charge.next_date, charge.frequency)
    # If the schedule was overdue by multiple cycles, advance past reconciled_date
    # so reconciled periods are never double-counted in forward projections.
    guard = 0
    while next_dt is not None and next_dt <= reconciled_date and guard < 1000:
        if charge.end_date is not None and next_dt > charge.end_date:
            break
        advanced = advance_cashflow_date(next_dt, charge.frequency)
        if advanced is None or advanced <= next_dt:
            break
        next_dt = advanced
        guard += 1

    if next_dt is None:
        charge.is_active = False
        return

    charge.next_date = next_dt
    if charge.end_date is not None and next_dt > charge.end_date:
        charge.is_active = False


def reconcile_debt_account(
    db: Session,
    debt: DebtAccount,
    *,
    user_id: int,
    statement_balance: Decimal,
    reconcile_date: date,
    new_spend_amount: Decimal = ZERO,
    interest_amount: Decimal = ZERO,
    fee_amount: Decimal = ZERO,
    adjustment_amount: Decimal = ZERO,
    payment_amount: Decimal = ZERO,
    note: str | None = None,
    reconciled_charges: Sequence[ScheduledDebtCharge] = (),
    updated_estimates_by_id: Mapping[int, tuple[ScheduledDebtCharge, Decimal]] = {},
) -> tuple[list[DebtPayment], list[ScheduledDebtCharge], Decimal, Decimal, Decimal]:
    """Atomically reconcile a debt account's statement balance with exact spend/interest entries.

    Validates that the sum of recorded balance-affecting entries equals
    ``statement_balance - previous_balance``, creates the corresponding ``DebtPayment`` rows
    (``charge``, ``interest_charge``, ``fee``, ``adjustment``, ``payment``), advances any
    reconciled ``ScheduledDebtCharge`` rows, and applies optional recurring estimate updates.
    Caller commits the session so all mutations remain atomic.
    """
    prev_balance = to_money(debt.balance)
    target_balance = to_money(statement_balance)
    expected_delta = quantize_money(target_balance - prev_balance)

    spend = to_money(new_spend_amount)
    interest = to_money(interest_amount)
    fee = to_money(fee_amount)
    adj = to_money(adjustment_amount)
    pmt = to_money(payment_amount)

    entries_delta = quantize_money(spend + interest + fee + adj - pmt)
    if entries_delta != expected_delta:
        raise ValueError(
            f"Reconcile breakdown ({entries_delta:+.2f}) does not match statement difference "
            f"({expected_delta:+.2f} = {target_balance:.2f} - {prev_balance:.2f})"
        )

    has_entries = (
        spend > ZERO or interest > ZERO or fee > ZERO or adj != ZERO or pmt > ZERO
    )
    if not has_entries and not reconciled_charges and not updated_estimates_by_id:
        raise ValueError(
            "Statement balance already matches tracked balance ($0.00 difference) with no scheduled estimates to update"
        )

    base_note = note.strip() if note and note.strip() else "Statement balance reconciliation"

    def _entry_note(suffix: str) -> str:
        if note and note.strip():
            return base_note
        return f"{base_note} ({suffix})"

    created_entries: list[DebtPayment] = []

    # Apply positive entries first so intermediate steps never falsely clamp at $0.00.
    if spend > ZERO:
        created_entries.append(
            apply_debt_payment(
                db,
                debt,
                user_id=user_id,
                entry_type=DebtEntryType.charge,
                amount=spend,
                payment_date=reconcile_date,
                note=_entry_note("new spend"),
            )
        )
    if interest > ZERO:
        created_entries.append(
            apply_debt_payment(
                db,
                debt,
                user_id=user_id,
                entry_type=DebtEntryType.interest_charge,
                amount=interest,
                payment_date=reconcile_date,
                note=_entry_note("interest"),
            )
        )
    if fee > ZERO:
        created_entries.append(
            apply_debt_payment(
                db,
                debt,
                user_id=user_id,
                entry_type=DebtEntryType.fee,
                amount=fee,
                payment_date=reconcile_date,
                note=_entry_note("fee"),
            )
        )
    if adj > ZERO:
        created_entries.append(
            apply_debt_payment(
                db,
                debt,
                user_id=user_id,
                entry_type=DebtEntryType.adjustment,
                amount=adj,
                payment_date=reconcile_date,
                note=_entry_note("adjustment"),
            )
        )
    if pmt > ZERO:
        created_entries.append(
            apply_debt_payment(
                db,
                debt,
                user_id=user_id,
                entry_type=DebtEntryType.payment,
                amount=pmt,
                payment_date=reconcile_date,
                note=_entry_note("payment"),
            )
        )
    if adj < ZERO:
        created_entries.append(
            apply_debt_payment(
                db,
                debt,
                user_id=user_id,
                entry_type=DebtEntryType.adjustment,
                amount=adj,
                payment_date=reconcile_date,
                note=_entry_note("credit adjustment"),
            )
        )

    touched_charges_by_id: dict[int, ScheduledDebtCharge] = {}
    for charge in reconciled_charges:
        advance_scheduled_debt_charge_in_place(charge, reconciled_date=reconcile_date)
        db.add(charge)
        touched_charges_by_id[charge.id] = charge

    # Apply explicit per-schedule estimate updates first.
    explicit_ids: set[int] = set()
    for charge_id, (charge, new_estimate) in updated_estimates_by_id.items():
        charge.estimated_amount = to_money(new_estimate)
        charge.updated_at = utcnow()
        db.add(charge)
        touched_charges_by_id[charge_id] = charge
        explicit_ids.add(charge_id)

    # Automatically overwrite recurring estimated_amount for reconciled schedules not explicitly
    # overridden when new_spend_amount > 0. When new_spend_amount == 0, keep existing estimates
    # intact so the estimated_amount > 0 invariant is preserved.
    auto_update_charges = [
        charge for charge in reconciled_charges if charge.id not in explicit_ids
    ]
    if spend > ZERO and auto_update_charges:
        if len(auto_update_charges) == 1:
            target = auto_update_charges[0]
            target.estimated_amount = spend
            target.updated_at = utcnow()
            db.add(target)
            touched_charges_by_id[target.id] = target
        else:
            # Distribute reconciled new_spend_amount proportionally across multiple selected
            # schedules using integer-cent math so the shares sum cleanly to `spend`.
            spend_cents = int((spend * Decimal("100")).to_integral_value())
            if spend_cents >= len(auto_update_charges):
                weights = [
                    max(1, int((to_money(c.estimated_amount) * Decimal("100")).to_integral_value()))
                    for c in auto_update_charges
                ]
                total_weight = sum(weights)
                allocated: list[int] = []
                for idx, w in enumerate(weights):
                    if idx == len(weights) - 1:
                        share_cents = spend_cents - sum(allocated)
                    else:
                        raw_share = round(spend_cents * (w / total_weight))
                        # Reserve at least 1 cent for each remaining schedule.
                        remaining_slots = len(weights) - idx - 1
                        max_allowed = spend_cents - sum(allocated) - remaining_slots
                        share_cents = max(1, min(raw_share, max_allowed))
                    allocated.append(share_cents)

                for charge, share_cents in zip(auto_update_charges, allocated, strict=True):
                    if share_cents > 0:
                        charge.estimated_amount = quantize_money(
                            Decimal(share_cents) / Decimal("100")
                        )
                        charge.updated_at = utcnow()
                        db.add(charge)
                        touched_charges_by_id[charge.id] = charge

    touched_charges = [touched_charges_by_id[cid] for cid in sorted(touched_charges_by_id)]
    return created_entries, touched_charges, prev_balance, to_money(debt.balance), expected_delta
