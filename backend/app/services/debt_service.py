from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import DebtAccount, DebtPayment, utcnow
from app.schemas.common import quantize_money

ZERO = Decimal("0.00")


def to_money(value: Decimal | int | float | str) -> Decimal:
    """Convert any numeric value to quantized 2-decimal-place Decimal."""
    if isinstance(value, Decimal):
        return quantize_money(value)
    return quantize_money(Decimal(str(value)))


def apply_debt_payment(
    db: Session,
    debt: DebtAccount,
    user_id: int,
    amount: Decimal,
    payment_date: date,
    note: str | None = None,
) -> DebtPayment:
    """Stage an atomic debt payment and balance deduction on the active session.

    Caller commits the session so multi-table operations stay in a single transaction.
    """
    payment_amount = to_money(amount)
    current_balance = to_money(debt.balance)
    new_balance = max(ZERO, quantize_money(current_balance - payment_amount))

    debt.balance = new_balance
    if new_balance == ZERO:
        debt.is_active = False
    debt.updated_at = utcnow()

    payment = DebtPayment(
        debt_account_id=debt.id,
        user_id=user_id,
        amount=payment_amount,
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
    new_payment_date: date | None = None,
    update_note: bool = False,
    new_note: str | None = None,
) -> DebtPayment:
    """Stage an atomic payment update and accurately recalculate debt balance & is_active."""
    if new_amount is not None:
        old_amount = to_money(payment.amount)
        quantized_new = to_money(new_amount)
        delta = quantize_money(quantized_new - old_amount)

        current_balance = to_money(debt.balance)
        new_balance = max(ZERO, quantize_money(current_balance - delta))
        debt.balance = new_balance
        if new_balance == ZERO:
            debt.is_active = False
        elif current_balance == ZERO and new_balance > ZERO:
            debt.is_active = True
        debt.updated_at = utcnow()
        payment.amount = quantized_new
        db.add(debt)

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
    """Stage an atomic payment deletion and restore the payment amount to debt balance."""
    current_balance = to_money(debt.balance)
    old_amount = to_money(payment.amount)
    new_balance = quantize_money(current_balance + old_amount)

    debt.balance = new_balance
    if current_balance == ZERO and new_balance > ZERO:
        debt.is_active = True
    debt.updated_at = utcnow()

    db.add(debt)
    db.delete(payment)
