from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.database import lock_for_update
from app.models import AssetAccount, CashflowLedger, DebtAccount, DebtPayment, utcnow
from app.schemas.cashflow import BankAccountTransactionResponse
from app.schemas.common import BankTransactionType, CashflowType, DebtEntryType, quantize_money
from app.services.debt_service import (
    apply_debt_payment,
    delete_debt_payment,
    to_money,
    update_debt_payment,
)


def _format_debt_payment_note(
    flow_type: str,
    source_asset_name: str,
    title: str,
    note_prefix: str | None = None,
) -> str:
    if flow_type == CashflowType.transfer.value:
        prefix = f"Transfer from {source_asset_name}"
    else:
        prefix = note_prefix or "Posted from ledger"
    return f"{prefix}: {title}"


def _is_compatible_legacy_payment_note(
    payment_note: str | None,
    entry: CashflowLedger,
) -> bool:
    """Verify a legacy unlinked DebtPayment note matches a ledger-created payment for entry."""
    if not payment_note:
        return False
    expected_suffix = f": {entry.title}"
    if entry.flow_type == CashflowType.transfer.value:
        return payment_note.startswith("Transfer from ") and payment_note.endswith(expected_suffix)
    return payment_note in (
        f"Posted from ledger{expected_suffix}",
        f"Posted from scheduled cashflow{expected_suffix}",
    )


def format_manual_debt_payment_ledger_title(
    debt_name: str,
    note: str | None = None,
) -> str:
    """Build a clear, length-safe bank register title for a manual debt payment."""
    base = f"Debt Payment: {debt_name.strip()}"
    cleaned_note = note.strip() if note and note.strip() else ""
    combined = f"{base} — {cleaned_note}" if cleaned_note else base
    return combined[:150]


def find_linked_ledger_entries_for_payment(
    db: Session,
    payment_id: int,
    user_id: int,
) -> list[CashflowLedger]:
    """Return active (non-reversed, non-reversal) ledger rows linked to `payment_id`."""
    stmt = (
        select(CashflowLedger)
        .where(
            CashflowLedger.user_id == user_id,
            CashflowLedger.linked_payment_id == payment_id,
            CashflowLedger.is_reversed.is_(False),
            CashflowLedger.reversed_entry_id.is_(None),
        )
        .order_by(CashflowLedger.id.asc())
    )
    return list(db.scalars(stmt))


def create_ledger_entry_for_manual_debt_payment(
    db: Session,
    *,
    user_id: int,
    debt: DebtAccount,
    payment: DebtPayment,
    source_asset: AssetAccount,
) -> CashflowLedger:
    """Debit `source_asset` and stage a non-recurring bank register entry for a manual debt payment."""
    ledger_title = format_manual_debt_payment_ledger_title(debt.name, payment.note)
    amt = to_money(payment.amount)
    apply_ledger_effect(
        db,
        user_id=user_id,
        flow_type=CashflowType.debit.value,
        amount=amt,
        posted_date=payment.payment_date,
        title=ledger_title,
        source_asset=source_asset,
        linked_debt=None,
    )
    entry = CashflowLedger(
        user_id=user_id,
        asset_account_id=source_asset.id,
        to_asset_account_id=None,
        linked_debt_id=debt.id,
        linked_payment_id=payment.id,
        scheduled_id=None,
        title=ledger_title,
        flow_type=CashflowType.debit.value,
        amount=amt,
        posted_date=payment.payment_date,
        is_recurring=False,
        is_reversed=False,
        reversed_entry_id=None,
    )
    db.add(entry)
    return entry


def sync_linked_ledger_entries_on_payment_update(
    db: Session,
    *,
    user_id: int,
    debt: DebtAccount,
    payment: DebtPayment,
    old_amount: Decimal,
    note_updated: bool = False,
) -> None:
    """Reconcile any active bank register entry linked to an edited DebtPayment."""
    linked_entries = find_linked_ledger_entries_for_payment(db, payment.id, user_id)
    if not linked_entries:
        return

    if payment.entry_type != DebtEntryType.payment.value:
        for entry in linked_entries:
            rollback_ledger_effect(
                db,
                entry,
                user_id,
                rollback_debt_payment=False,
            )
            db.delete(entry)
        payment.source_asset_id = None
        db.add(payment)
        return

    new_amount = to_money(payment.amount)
    delta = quantize_money(new_amount - to_money(old_amount))
    for entry in linked_entries:
        if delta != Decimal("0.00"):
            src_asset = db.scalar(
                lock_for_update(
                    select(AssetAccount).where(
                        AssetAccount.id == entry.asset_account_id,
                        AssetAccount.user_id == user_id,
                    ),
                    db,
                )
            )
            if src_asset is not None:
                src_balance = to_money(src_asset.balance)
                if entry.flow_type == CashflowType.deposit.value:
                    src_asset.balance = quantize_money(src_balance + delta)
                else:
                    src_asset.balance = quantize_money(src_balance - delta)
                src_asset.updated_at = utcnow()
                db.add(src_asset)

        entry.amount = new_amount
        entry.posted_date = payment.payment_date
        if (
            note_updated
            and entry.scheduled_id is None
            and entry.title.startswith("Debt Payment: ")
        ):
            entry.title = format_manual_debt_payment_ledger_title(debt.name, payment.note)
        db.add(entry)


def rollback_and_delete_linked_ledger_entries_for_payment(
    db: Session,
    *,
    user_id: int,
    payment_id: int,
) -> None:
    """Reverse bank balance effects and delete any active ledger entry linked to `payment_id`."""
    linked_entries = find_linked_ledger_entries_for_payment(db, payment_id, user_id)
    for entry in linked_entries:
        rollback_ledger_effect(
            db,
            entry,
            user_id,
            rollback_debt_payment=False,
        )
        db.delete(entry)


def find_linked_debt_payment(
    db: Session,
    entry: CashflowLedger,
    user_id: int,
) -> tuple[DebtPayment | None, DebtAccount | None]:
    """Locate the DebtPayment and DebtAccount tied to a ledger entry, if still present."""
    if entry.linked_payment_id is not None:
        payment = db.scalar(
            lock_for_update(
                select(DebtPayment).where(
                    DebtPayment.id == entry.linked_payment_id,
                    DebtPayment.user_id == user_id,
                ),
                db,
            )
        )
        if payment is not None:
            debt = db.scalar(
                lock_for_update(
                    select(DebtAccount).where(
                        DebtAccount.id == payment.debt_account_id,
                        DebtAccount.user_id == user_id,
                    ),
                    db,
                )
            )
            return payment, debt
        return None, None

    # Guarded fallback for legacy ledger entries created before linked_payment_id existed.
    # Never match payments already referenced by another ledger row, funded from a different
    # asset account, whose note does not match a ledger-originated payment for this entry,
    # or when multiple candidate payments match ambiguously.
    if entry.linked_debt_id is not None and entry.flow_type in (
        CashflowType.debit.value,
        CashflowType.transfer.value,
    ):
        debt = db.scalar(
            lock_for_update(
                select(DebtAccount).where(
                    DebtAccount.id == entry.linked_debt_id,
                    DebtAccount.user_id == user_id,
                ),
                db,
            )
        )
        if debt is None:
            return None, None

        referenced_payment_ids = select(CashflowLedger.linked_payment_id).where(
            CashflowLedger.user_id == user_id,
            CashflowLedger.linked_payment_id.is_not(None),
        )
        candidates = list(
            db.scalars(
                lock_for_update(
                    select(DebtPayment)
                    .where(
                        DebtPayment.user_id == user_id,
                        DebtPayment.debt_account_id == debt.id,
                        DebtPayment.entry_type == DebtEntryType.payment.value,
                        DebtPayment.amount == to_money(entry.amount),
                        DebtPayment.payment_date == entry.posted_date,
                        DebtPayment.id.not_in(referenced_payment_ids),
                        or_(
                            DebtPayment.source_asset_id == entry.asset_account_id,
                            DebtPayment.source_asset_id.is_(None),
                        ),
                    )
                    .order_by(DebtPayment.id.desc()),
                    db,
                )
            )
        )
        compatible = [
            cand for cand in candidates if _is_compatible_legacy_payment_note(cand.note, entry)
        ]
        if len(compatible) == 1:
            return compatible[0], debt
    return None, None


def apply_ledger_effect(
    db: Session,
    *,
    user_id: int,
    flow_type: str,
    amount: Decimal,
    posted_date: date,
    title: str,
    source_asset: AssetAccount,
    dest_asset: AssetAccount | None = None,
    linked_debt: DebtAccount | None = None,
    note_prefix: str | None = None,
    principal_amount: Decimal | None = None,
    interest_amount: Decimal | None = None,
    escrow_amount: Decimal | None = None,
) -> DebtPayment | None:
    """Stage balance updates (and optional DebtPayment) for a ledger entry on the active session."""
    amt = to_money(amount)
    src_balance = to_money(source_asset.balance)
    if flow_type == CashflowType.deposit.value:
        source_asset.balance = quantize_money(src_balance + amt)
    else:
        source_asset.balance = quantize_money(src_balance - amt)
    source_asset.updated_at = utcnow()
    db.add(source_asset)

    if dest_asset is not None and flow_type == CashflowType.transfer.value:
        dest_balance = to_money(dest_asset.balance)
        dest_asset.balance = quantize_money(dest_balance + amt)
        dest_asset.updated_at = utcnow()
        db.add(dest_asset)

    debt_payment: DebtPayment | None = None
    if linked_debt is not None and flow_type in (
        CashflowType.debit.value,
        CashflowType.transfer.value,
    ):
        debt_payment = apply_debt_payment(
            db,
            linked_debt,
            user_id=user_id,
            amount=amt,
            payment_date=posted_date,
            note=_format_debt_payment_note(flow_type, source_asset.name, title, note_prefix),
            principal_amount=principal_amount,
            interest_amount=interest_amount,
            escrow_amount=escrow_amount,
            source_asset_id=source_asset.id,
        )
        db.flush()

    return debt_payment


def rollback_ledger_effect(
    db: Session,
    entry: CashflowLedger,
    user_id: int,
    *,
    rollback_debt_payment: bool = True,
) -> tuple[AssetAccount | None, AssetAccount | None, DebtAccount | None]:
    """Atomically reverse the balance and debt-payment effects of a non-reversed ledger entry."""
    amt = to_money(entry.amount)

    src_asset = db.scalar(
        lock_for_update(
            select(AssetAccount).where(
                AssetAccount.id == entry.asset_account_id,
                AssetAccount.user_id == user_id,
            ),
            db,
        )
    )
    if src_asset is not None:
        src_balance = to_money(src_asset.balance)
        if entry.flow_type == CashflowType.deposit.value:
            src_asset.balance = quantize_money(src_balance - amt)
        else:
            src_asset.balance = quantize_money(src_balance + amt)
        src_asset.updated_at = utcnow()
        db.add(src_asset)

    dest_asset: AssetAccount | None = None
    if (
        entry.flow_type == CashflowType.transfer.value
        and entry.to_asset_account_id is not None
    ):
        dest_asset = db.scalar(
            lock_for_update(
                select(AssetAccount).where(
                    AssetAccount.id == entry.to_asset_account_id,
                    AssetAccount.user_id == user_id,
                ),
                db,
            )
        )
        if dest_asset is not None:
            dest_balance = to_money(dest_asset.balance)
            dest_asset.balance = quantize_money(dest_balance - amt)
            dest_asset.updated_at = utcnow()
            db.add(dest_asset)

    affected_debt: DebtAccount | None = None
    if rollback_debt_payment and entry.flow_type in (
        CashflowType.debit.value,
        CashflowType.transfer.value,
    ):
        payment, debt = find_linked_debt_payment(db, entry, user_id)
        if payment is not None and debt is not None:
            delete_debt_payment(db, debt, payment)
            entry.linked_payment_id = None
            affected_debt = debt

    return src_asset, dest_asset, affected_debt


def update_ledger_entry_atomically(
    db: Session,
    entry: CashflowLedger,
    *,
    user_id: int,
    new_source_asset: AssetAccount,
    new_dest_asset: AssetAccount | None,
    new_linked_debt: DebtAccount | None,
    new_flow_type: str,
    new_title: str,
    new_amount: Decimal,
    new_posted_date: date,
    update_principal: bool = False,
    new_principal_amount: Decimal | None = None,
    update_interest: bool = False,
    new_interest_amount: Decimal | None = None,
    update_escrow: bool = False,
    new_escrow_amount: Decimal | None = None,
) -> None:
    """Atomically roll back old ledger effects, update entry fields, and apply new effects."""
    amt = to_money(new_amount)
    existing_payment, existing_debt = find_linked_debt_payment(db, entry, user_id)
    reuse_existing_payment = (
        existing_payment is not None
        and existing_debt is not None
        and new_linked_debt is not None
        and existing_debt.id == new_linked_debt.id
        and new_flow_type in (CashflowType.debit.value, CashflowType.transfer.value)
    )

    # 1. Roll back old asset balances (and old debt payment unless updating it in place).
    rollback_ledger_effect(
        db,
        entry,
        user_id,
        rollback_debt_payment=not reuse_existing_payment,
    )

    # 2. Update entry fields.
    entry.asset_account_id = new_source_asset.id
    entry.to_asset_account_id = new_dest_asset.id if new_dest_asset is not None else None
    entry.linked_debt_id = new_linked_debt.id if new_linked_debt is not None else None
    entry.flow_type = new_flow_type
    entry.title = new_title
    entry.amount = amt
    entry.posted_date = new_posted_date

    # 3. Apply new asset balances (and debt payment update or creation).
    if reuse_existing_payment and existing_payment is not None and existing_debt is not None:
        apply_ledger_effect(
            db,
            user_id=user_id,
            flow_type=new_flow_type,
            amount=amt,
            posted_date=new_posted_date,
            title=new_title,
            source_asset=new_source_asset,
            dest_asset=new_dest_asset,
            linked_debt=None,
        )
        update_debt_payment(
            db,
            existing_debt,
            existing_payment,
            new_amount=amt,
            update_principal=update_principal,
            new_principal_amount=new_principal_amount,
            update_interest=update_interest,
            new_interest_amount=new_interest_amount,
            update_escrow=update_escrow,
            new_escrow_amount=new_escrow_amount,
            new_payment_date=new_posted_date,
            update_note=True,
            new_note=_format_debt_payment_note(
                new_flow_type, new_source_asset.name, new_title
            ),
        )
        existing_payment.source_asset_id = new_source_asset.id
        db.add(existing_payment)
        entry.linked_payment_id = existing_payment.id
    else:
        new_payment = apply_ledger_effect(
            db,
            user_id=user_id,
            flow_type=new_flow_type,
            amount=amt,
            posted_date=new_posted_date,
            title=new_title,
            source_asset=new_source_asset,
            dest_asset=new_dest_asset,
            linked_debt=new_linked_debt,
            principal_amount=new_principal_amount if update_principal else None,
            interest_amount=new_interest_amount if update_interest else None,
            escrow_amount=new_escrow_amount if update_escrow else None,
        )
        entry.linked_payment_id = new_payment.id if new_payment is not None else None

    db.add(entry)


def build_compensating_reversal_entry(
    entry: CashflowLedger,
    *,
    user_id: int,
    posted_date: date,
) -> CashflowLedger:
    """Create the compensating CashflowLedger record that offsets `entry`."""
    reversal_title = f"Reversal: {entry.title}"[:150]
    amt = to_money(entry.amount)

    if entry.flow_type == CashflowType.deposit.value:
        rev_flow_type = CashflowType.debit.value
        rev_asset_id = entry.asset_account_id
        rev_to_asset_id = None
        rev_linked_debt_id = None
    elif entry.flow_type == CashflowType.debit.value:
        rev_flow_type = CashflowType.deposit.value
        rev_asset_id = entry.asset_account_id
        rev_to_asset_id = None
        rev_linked_debt_id = entry.linked_debt_id
    else:
        # Transfer
        if entry.to_asset_account_id is not None:
            rev_flow_type = CashflowType.transfer.value
            rev_asset_id = entry.to_asset_account_id
            rev_to_asset_id = entry.asset_account_id
            rev_linked_debt_id = None
        else:
            rev_flow_type = CashflowType.deposit.value
            rev_asset_id = entry.asset_account_id
            rev_to_asset_id = None
            rev_linked_debt_id = entry.linked_debt_id

    return CashflowLedger(
        user_id=user_id,
        asset_account_id=rev_asset_id,
        to_asset_account_id=rev_to_asset_id,
        linked_debt_id=rev_linked_debt_id,
        linked_payment_id=None,
        scheduled_id=None,
        title=reversal_title,
        flow_type=rev_flow_type,
        amount=amt,
        posted_date=posted_date,
        is_recurring=False,
        is_reversed=False,
        reversed_entry_id=entry.id,
    )


def derive_account_transaction_direction(
    entry: CashflowLedger,
    asset_account_id: int,
) -> tuple[BankTransactionType, Decimal]:
    """Return (debit|credit, signed_amount) from the perspective of `asset_account_id`."""
    amt = to_money(entry.amount)
    if entry.flow_type == CashflowType.deposit.value and entry.asset_account_id == asset_account_id:
        return BankTransactionType.credit, amt
    if (
        entry.flow_type == CashflowType.transfer.value
        and entry.to_asset_account_id == asset_account_id
    ):
        return BankTransactionType.credit, amt
    return BankTransactionType.debit, quantize_money(-amt)


def load_account_ledger_entries_desc(
    db: Session,
    user_id: int,
    asset_account_id: int,
) -> list[CashflowLedger]:
    """Load all CashflowLedger rows affecting `asset_account_id` in newest-first order."""
    stmt = (
        select(CashflowLedger)
        .where(
            CashflowLedger.user_id == user_id,
            or_(
                CashflowLedger.asset_account_id == asset_account_id,
                CashflowLedger.to_asset_account_id == asset_account_id,
            ),
        )
        .order_by(CashflowLedger.posted_date.desc(), CashflowLedger.id.desc())
    )
    return list(db.scalars(stmt))


def compute_account_balance_history(
    entries_desc: Sequence[CashflowLedger],
    asset_account_id: int,
    current_balance: Decimal,
) -> tuple[dict[int, Decimal], Decimal]:
    """Compute per-entry running balances and the chronological starting balance.

    `entries_desc` must contain all CashflowLedger rows affecting `asset_account_id`
    ordered newest-first (`posted_date DESC, id DESC`). Walking backwards from
    `current_balance` guarantees accurate ending balances across non-zero opening
    balances, manual reconciliations, transfers, reversals, and backdated entries.

    Returns `(running_by_id, starting_balance)` where `starting_balance` is the
    exact balance immediately prior to the oldest recorded transaction (equal to
    `current_balance` when the account has no transactions).
    """
    entry_ids = {entry.id for entry in entries_desc}
    reversal_targets = {
        entry.reversed_entry_id
        for entry in entries_desc
        if entry.reversed_entry_id is not None
    }

    running_by_id: dict[int, Decimal] = {}
    cursor = to_money(current_balance)

    for entry in entries_desc:
        running_by_id[entry.id] = cursor

        is_orphaned_reversed = bool(entry.is_reversed) and entry.id not in reversal_targets
        is_orphaned_reversal = (
            entry.reversed_entry_id is not None
            and entry.reversed_entry_id not in entry_ids
        )
        if is_orphaned_reversed or is_orphaned_reversal:
            effective_delta = Decimal("0.00")
        else:
            _, effective_delta = derive_account_transaction_direction(
                entry, asset_account_id
            )

        cursor = quantize_money(cursor - effective_delta)

    return running_by_id, cursor


def compute_account_running_balances(
    entries_desc: Sequence[CashflowLedger],
    asset_account_id: int,
    current_balance: Decimal,
) -> dict[int, Decimal]:
    """Compute the ending account balance after each transaction took effect."""
    running_by_id, _ = compute_account_balance_history(
        entries_desc,
        asset_account_id,
        current_balance,
    )
    return running_by_id


def ledger_entry_to_bank_transaction(
    entry: CashflowLedger,
    asset_account_id: int,
    *,
    running_balance: Decimal,
) -> BankAccountTransactionResponse:
    """Serialize a CashflowLedger row from the perspective of a specific asset account."""
    tx_type, signed_amt = derive_account_transaction_direction(entry, asset_account_id)
    return BankAccountTransactionResponse(
        id=entry.id,
        user_id=entry.user_id,
        asset_account_id=entry.asset_account_id,
        to_asset_account_id=entry.to_asset_account_id,
        linked_debt_id=entry.linked_debt_id,
        linked_payment_id=entry.linked_payment_id,
        scheduled_id=entry.scheduled_id,
        description=entry.title,
        title=entry.title,
        transaction_type=tx_type,
        flow_type=CashflowType(entry.flow_type),
        amount=to_money(entry.amount),
        signed_amount=signed_amt,
        running_balance=to_money(running_balance),
        posted_date=entry.posted_date,
        is_recurring=bool(entry.is_recurring),
        is_reversed=bool(entry.is_reversed),
        reversed_entry_id=entry.reversed_entry_id,
    )
