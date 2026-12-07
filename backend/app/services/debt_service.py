from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import DebtAccount, DebtPayment, utcnow
from app.schemas.common import quantize_money
from app.schemas.debt import normalize_payment_breakdown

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
    """Return the portion of a payment that reduces the parent debt account's balance."""
    if payment_has_breakdown(
        payment.principal_amount,
        payment.interest_amount,
        payment.escrow_amount,
    ):
        return to_money(payment.principal_amount or ZERO)
    return to_money(payment.amount)


def apply_debt_payment(
    db: Session,
    debt: DebtAccount,
    user_id: int,
    amount: Decimal | None,
    payment_date: date,
    note: str | None = None,
    *,
    principal_amount: Decimal | None = None,
    interest_amount: Decimal | None = None,
    escrow_amount: Decimal | None = None,
) -> DebtPayment:
    """Stage an atomic debt payment and balance deduction on the active session.

    When a Principal/Interest/Escrow breakdown is provided, only ``principal_amount``
    reduces ``debt.balance`` while the full ``amount`` is recorded on the payment.
    Caller commits the session so multi-table operations stay in a single transaction.
    """
    resolved_amount, resolved_p, resolved_i, resolved_e = normalize_payment_breakdown(
        to_money(amount) if amount is not None else None,
        to_money(principal_amount) if principal_amount is not None else None,
        to_money(interest_amount) if interest_amount is not None else None,
        to_money(escrow_amount) if escrow_amount is not None else None,
        require_amount_if_no_breakdown=True,
    )
    assert resolved_amount is not None

    balance_reduction = resolved_p if resolved_p is not None else resolved_amount
    current_balance = to_money(debt.balance)
    new_balance = max(ZERO, quantize_money(current_balance - balance_reduction))

    debt.balance = new_balance
    if new_balance == ZERO:
        debt.is_active = False
    debt.updated_at = utcnow()

    payment = DebtPayment(
        debt_account_id=debt.id,
        user_id=user_id,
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
    """Stage an atomic payment update and accurately recalculate debt balance & is_active."""
    old_reduction = effective_balance_reduction(payment)
    old_has_breakdown = payment_has_breakdown(
        payment.principal_amount,
        payment.interest_amount,
        payment.escrow_amount,
    )
    any_breakdown_updated = update_principal or update_interest or update_escrow
    target_amount = to_money(new_amount) if new_amount is not None else to_money(payment.amount)

    if any_breakdown_updated:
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

    resolved_amount, resolved_p, resolved_i, resolved_e = normalize_payment_breakdown(
        target_amount,
        to_money(cand_p) if cand_p is not None else None,
        to_money(cand_i) if cand_i is not None else None,
        to_money(cand_e) if cand_e is not None else None,
        require_amount_if_no_breakdown=True,
    )
    assert resolved_amount is not None

    new_reduction = resolved_p if resolved_p is not None else resolved_amount
    delta = quantize_money(new_reduction - old_reduction)

    if delta != ZERO:
        current_balance = to_money(debt.balance)
        new_balance = max(ZERO, quantize_money(current_balance - delta))
        debt.balance = new_balance
        if new_balance == ZERO:
            debt.is_active = False
        elif current_balance == ZERO and new_balance > ZERO:
            debt.is_active = True
        debt.updated_at = utcnow()
        db.add(debt)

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


def delete_debt_payment(
    db: Session,
    debt: DebtAccount,
    payment: DebtPayment,
) -> None:
    """Stage an atomic payment deletion and restore its balance reduction to the debt account."""
    current_balance = to_money(debt.balance)
    restored_amount = effective_balance_reduction(payment)
    new_balance = quantize_money(current_balance + restored_amount)

    debt.balance = new_balance
    if current_balance == ZERO and new_balance > ZERO:
        debt.is_active = True
    debt.updated_at = utcnow()

    db.add(debt)
    db.delete(payment)
