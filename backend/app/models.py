from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    debt_accounts: Mapped[list["DebtAccount"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    debt_payments: Mapped[list["DebtPayment"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    asset_accounts: Mapped[list["AssetAccount"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    scheduled_cashflows: Mapped[list["ScheduledCashflow"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    cashflow_ledger_entries: Mapped[list["CashflowLedger"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    payoff_plans: Mapped[list["PayoffPlan"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DebtAccount(Base):
    __tablename__ = "debt_accounts"
    __table_args__ = (
        CheckConstraint(
            "category IN ('credit_card', 'personal_loan', 'auto_loan', 'student_loan', 'line_of_credit', 'mortgage')",
            name="ck_debt_accounts_category",
        ),
        CheckConstraint("due_day >= 1 AND due_day <= 31", name="ck_debt_accounts_due_day"),
        CheckConstraint("balance >= 0", name="ck_debt_accounts_balance_non_negative"),
        CheckConstraint("apr >= 0", name="ck_debt_accounts_apr_non_negative"),
        CheckConstraint("min_payment >= 0", name="ck_debt_accounts_min_payment_non_negative"),
        CheckConstraint(
            "credit_limit IS NULL OR credit_limit >= 0",
            name="ck_debt_accounts_credit_limit_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    balance: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    apr: Mapped[Decimal] = mapped_column(
        Numeric(6, 3), nullable=False, default=Decimal("0.000")
    )
    min_payment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    due_day: Mapped[int] = mapped_column(Integer, nullable=False)
    credit_limit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    user: Mapped["User"] = relationship(back_populates="debt_accounts")
    payments: Mapped[list["DebtPayment"]] = relationship(
        back_populates="debt_account",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    linked_scheduled_cashflows: Mapped[list["ScheduledCashflow"]] = relationship(
        back_populates="linked_debt",
        foreign_keys="ScheduledCashflow.linked_debt_id",
    )
    linked_ledger_entries: Mapped[list["CashflowLedger"]] = relationship(
        back_populates="linked_debt",
        foreign_keys="CashflowLedger.linked_debt_id",
    )


class DebtPayment(Base):
    __tablename__ = "debt_payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_debt_payments_amount_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    debt_account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("debt_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    debt_account: Mapped["DebtAccount"] = relationship(back_populates="payments")
    user: Mapped["User"] = relationship(back_populates="debt_payments")


class AssetAccount(Base):
    __tablename__ = "asset_accounts"
    __table_args__ = (
        CheckConstraint(
            "account_type IN ('checking', 'savings', 'investment', 'property')",
            name="ck_asset_accounts_account_type",
        ),
        CheckConstraint(
            "subtype IS NULL OR subtype IN ('401k', 'ira', 'roth_ira', 'brokerage', 'primary_home', 'rental_property', 'real_estate')",
            name="ck_asset_accounts_subtype",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    account_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subtype: Mapped[str | None] = mapped_column(String(32), nullable=True)
    balance: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    user: Mapped["User"] = relationship(back_populates="asset_accounts")
    scheduled_cashflows: Mapped[list["ScheduledCashflow"]] = relationship(
        back_populates="asset_account",
        foreign_keys="ScheduledCashflow.asset_account_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    incoming_scheduled_transfers: Mapped[list["ScheduledCashflow"]] = relationship(
        back_populates="to_asset_account",
        foreign_keys="ScheduledCashflow.to_asset_account_id",
        passive_deletes=True,
    )
    cashflow_ledger_entries: Mapped[list["CashflowLedger"]] = relationship(
        back_populates="asset_account",
        foreign_keys="CashflowLedger.asset_account_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    incoming_ledger_transfers: Mapped[list["CashflowLedger"]] = relationship(
        back_populates="to_asset_account",
        foreign_keys="CashflowLedger.to_asset_account_id",
        passive_deletes=True,
    )


class ScheduledCashflow(Base):
    __tablename__ = "scheduled_cashflows"
    __table_args__ = (
        CheckConstraint(
            "flow_type IN ('deposit', 'debit', 'transfer')",
            name="ck_scheduled_cashflows_flow_type",
        ),
        CheckConstraint("amount > 0", name="ck_scheduled_cashflows_amount_positive"),
        CheckConstraint(
            "frequency IN ('one_time', 'weekly', 'bi_weekly', 'semi_monthly', 'monthly', 'quarterly', 'annually')",
            name="ck_scheduled_cashflows_frequency",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    asset_account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("asset_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    to_asset_account_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("asset_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    linked_debt_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("debt_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    flow_type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    frequency: Mapped[str] = mapped_column(String(32), nullable=False)
    next_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    user: Mapped["User"] = relationship(back_populates="scheduled_cashflows")
    asset_account: Mapped["AssetAccount"] = relationship(
        back_populates="scheduled_cashflows",
        foreign_keys=[asset_account_id],
    )
    to_asset_account: Mapped["AssetAccount | None"] = relationship(
        back_populates="incoming_scheduled_transfers",
        foreign_keys=[to_asset_account_id],
    )
    linked_debt: Mapped["DebtAccount | None"] = relationship(
        back_populates="linked_scheduled_cashflows",
        foreign_keys=[linked_debt_id],
    )
    ledger_entries: Mapped[list["CashflowLedger"]] = relationship(back_populates="scheduled")


class CashflowLedger(Base):
    __tablename__ = "cashflow_ledger"
    __table_args__ = (
        CheckConstraint(
            "flow_type IN ('deposit', 'debit', 'transfer')",
            name="ck_cashflow_ledger_flow_type",
        ),
        CheckConstraint("amount > 0", name="ck_cashflow_ledger_amount_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    asset_account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("asset_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    to_asset_account_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("asset_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    linked_debt_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("debt_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    linked_payment_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("debt_payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    scheduled_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("scheduled_cashflows.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    flow_type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    posted_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    is_reversed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )
    reversed_entry_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    user: Mapped["User"] = relationship(back_populates="cashflow_ledger_entries")
    asset_account: Mapped["AssetAccount"] = relationship(
        back_populates="cashflow_ledger_entries",
        foreign_keys=[asset_account_id],
    )
    to_asset_account: Mapped["AssetAccount | None"] = relationship(
        back_populates="incoming_ledger_transfers",
        foreign_keys=[to_asset_account_id],
    )
    linked_debt: Mapped["DebtAccount | None"] = relationship(
        back_populates="linked_ledger_entries",
        foreign_keys=[linked_debt_id],
    )
    linked_payment: Mapped["DebtPayment | None"] = relationship(
        foreign_keys=[linked_payment_id],
    )
    scheduled: Mapped["ScheduledCashflow | None"] = relationship(back_populates="ledger_entries")


class PayoffPlan(Base):
    __tablename__ = "payoff_plans"
    __table_args__ = (
        CheckConstraint(
            "strategy IN ('avalanche', 'snowball')",
            name="ck_payoff_plans_strategy",
        ),
        CheckConstraint(
            "extra_monthly_payment >= 0",
            name="ck_payoff_plans_extra_non_negative",
        ),
        CheckConstraint(
            "target_monthly_payment >= 0",
            name="ck_payoff_plans_target_non_negative",
        ),
        CheckConstraint(
            "baseline_total_debt >= 0",
            name="ck_payoff_plans_baseline_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    strategy: Mapped[str] = mapped_column(String(32), nullable=False)
    goal_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    extra_monthly_payment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    target_monthly_payment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    baseline_total_debt: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    plan_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    plan_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    user: Mapped["User"] = relationship(back_populates="payoff_plans")
