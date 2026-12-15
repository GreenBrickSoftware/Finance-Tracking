from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DebtAccount, DebtPayment, utcnow
from app.schemas.common import DebtEntryType, quantize_money
from app.schemas.debt import validate_debt_entry_amount_and_breakdown

ZERO = Decimal("0.00")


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
    """Return the signed balance delta applied to the parent debt account by this entry."""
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
    net_change = quantize_money(new_delta - old_delta)

    if net_change != ZERO:
        current_balance = to_money(debt.balance)
        new_balance = max(ZERO, quantize_money(current_balance + net_change))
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
