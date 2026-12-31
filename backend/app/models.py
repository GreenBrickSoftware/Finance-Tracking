from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


_ACCOUNT_LAST4_CHECK_SQL = (
    "account_last4 IS NULL OR ("
    "length(account_last4) = 4 "
    "AND substr(account_last4, 1, 1) IN ('0', '1', '2', '3', '4', '5', '6', '7', '8', '9') "
    "AND substr(account_last4, 2, 1) IN ('0', '1', '2', '3', '4', '5', '6', '7', '8', '9') "
    "AND substr(account_last4, 3, 1) IN ('0', '1', '2', '3', '4', '5', '6', '7', '8', '9') "
    "AND substr(account_last4, 4, 1) IN ('0', '1', '2', '3', '4', '5', '6', '7', '8', '9')"
    ")"
)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('owner', 'full', 'read_only')",
            name="ck_users_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="owner",
        server_default=text("'owner'"),
    )
    workspace_owner_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    default_forecast_asset_ids_json: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    workspace_owner: Mapped["User | None"] = relationship(
        remote_side=[id],
        back_populates="workspace_members",
        foreign_keys=[workspace_owner_id],
    )
    workspace_members: Mapped[list["User"]] = relationship(
        back_populates="workspace_owner",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys=[workspace_owner_id],
    )
    workspace_invites: Mapped[list["WorkspaceInvite"]] = relationship(
        back_populates="workspace_owner",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="WorkspaceInvite.workspace_owner_id",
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
    scheduled_debt_charges: Mapped[list["ScheduledDebtCharge"]] = relationship(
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
    email_notification_settings: Mapped["EmailNotificationSettings | None"] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    email_notification_logs: Mapped[list["EmailNotificationLog"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    audit_logs: Mapped[list["AuditLog"]] = relationship(
        back_populates="workspace_owner",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="AuditLog.workspace_owner_id",
    )
    in_app_notifications: Mapped[list["InAppNotification"]] = relationship(
        back_populates="workspace_owner",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="InAppNotification.workspace_owner_id",
    )
    api_tokens: Mapped[list["ApiToken"]] = relationship(
        back_populates="workspace_owner",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="ApiToken.workspace_owner_id",
    )
    ai_assistant_settings: Mapped["AiAssistantSettings | None"] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


# Case-insensitive uniqueness enforced at the database layer across SQLite and PostgreSQL.
Index("uq_users_username_lower", func.lower(User.username), unique=True)
Index("uq_users_email_lower", func.lower(User.email), unique=True)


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
        CheckConstraint(
            "original_balance IS NULL OR original_balance >= 0",
            name="ck_debt_accounts_original_balance_non_negative",
        ),
        CheckConstraint(
            _ACCOUNT_LAST4_CHECK_SQL,
            name="ck_debt_accounts_account_last4",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    account_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    balance: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    original_balance: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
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
    scheduled_charges: Mapped[list["ScheduledDebtCharge"]] = relationship(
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
        CheckConstraint(
            "entry_type IN ('payment', 'charge', 'interest_charge', 'fee', 'adjustment')",
            name="ck_debt_payments_entry_type",
        ),
        CheckConstraint(
            "(entry_type = 'adjustment' AND amount != 0) OR (entry_type != 'adjustment' AND amount > 0)",
            name="ck_debt_payments_amount_valid",
        ),
        CheckConstraint(
            "principal_amount IS NULL OR principal_amount >= 0",
            name="ck_debt_payments_principal_non_negative",
        ),
        CheckConstraint(
            "interest_amount IS NULL OR interest_amount >= 0",
            name="ck_debt_payments_interest_non_negative",
        ),
        CheckConstraint(
            "escrow_amount IS NULL OR escrow_amount >= 0",
            name="ck_debt_payments_escrow_non_negative",
        ),
        CheckConstraint(
            "entry_type = 'payment' OR (principal_amount IS NULL AND interest_amount IS NULL AND escrow_amount IS NULL)",
            name="ck_debt_payments_breakdown_payment_only",
        ),
        CheckConstraint(
            "entry_type = 'payment' OR source_asset_id IS NULL",
            name="ck_debt_payments_source_asset_payment_only",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    debt_account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("debt_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_asset_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("asset_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    entry_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="payment",
        server_default=text("'payment'"),
        index=True,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    principal_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    interest_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    escrow_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    applied_balance_delta: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    debt_account: Mapped["DebtAccount"] = relationship(back_populates="payments")
    user: Mapped["User"] = relationship(back_populates="debt_payments")
    source_asset: Mapped["AssetAccount | None"] = relationship(
        foreign_keys=[source_asset_id],
    )


class ScheduledDebtCharge(Base):
    __tablename__ = "scheduled_debt_charges"
    __table_args__ = (
        CheckConstraint(
            "estimated_amount > 0",
            name="ck_scheduled_debt_charges_amount_positive",
        ),
        CheckConstraint(
            "frequency IN ('one_time', 'weekly', 'bi_weekly', 'semi_monthly', 'monthly', 'quarterly', 'annually')",
            name="ck_scheduled_debt_charges_frequency",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    debt_account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("debt_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    estimated_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    frequency: Mapped[str] = mapped_column(String(32), nullable=False)
    next_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_reconciled_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    user: Mapped["User"] = relationship(back_populates="scheduled_debt_charges")
    debt_account: Mapped["DebtAccount"] = relationship(back_populates="scheduled_charges")


class AssetAccount(Base):
    __tablename__ = "asset_accounts"
    __table_args__ = (
        CheckConstraint(
            "account_type IN ('checking', 'savings', 'investment', 'annuity', 'property')",
            name="ck_asset_accounts_account_type",
        ),
        CheckConstraint(
            "subtype IS NULL OR subtype IN ('401k', 'ira', 'roth_ira', 'brokerage', 'primary_home', 'rental_property', 'real_estate')",
            name="ck_asset_accounts_subtype",
        ),
        CheckConstraint(
            _ACCOUNT_LAST4_CHECK_SQL,
            name="ck_asset_accounts_account_last4",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    account_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subtype: Mapped[str | None] = mapped_column(String(32), nullable=True)
    account_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    is_recurring: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    is_reversed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    reversed_entry_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, unique=True, index=True
    )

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


class EmailNotificationSettings(Base):
    __tablename__ = "email_notification_settings"
    __table_args__ = (
        CheckConstraint(
            "smtp_port >= 1 AND smtp_port <= 65535",
            name="ck_email_notification_settings_smtp_port",
        ),
        CheckConstraint(
            "smtp_security IN ('starttls', 'ssl', 'none')",
            name="ck_email_notification_settings_smtp_security",
        ),
        CheckConstraint(
            "low_balance_threshold >= 0",
            name="ck_email_notification_settings_low_balance_threshold",
        ),
        CheckConstraint(
            "digest_hour_utc >= 0 AND digest_hour_utc <= 23",
            name="ck_email_notification_settings_digest_hour_utc",
        ),
        CheckConstraint(
            "weekly_summary_day >= 0 AND weekly_summary_day <= 6",
            name="ck_email_notification_settings_weekly_summary_day",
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
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    smtp_host: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False, default=587)
    smtp_security: Mapped[str] = mapped_column(String(16), nullable=False, default="starttls")
    smtp_username: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    smtp_password_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    from_email: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    from_name: Mapped[str] = mapped_column(
        String(150), nullable=False, default="Debt & Cashflow Tracker"
    )
    to_email: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    upcoming_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    upcoming_days: Mapped[str] = mapped_column(String(64), nullable=False, default="[1, 3, 7]")
    low_balance_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    low_balance_days: Mapped[str] = mapped_column(
        String(64), nullable=False, default="[7, 14, 21, 30]"
    )
    low_balance_threshold: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    missed_items_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    digest_hour_utc: Mapped[int] = mapped_column(Integer, nullable=False, default=13)
    weekly_summary_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    weekly_summary_day: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_evaluated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    user: Mapped["User"] = relationship(back_populates="email_notification_settings")


class EmailNotificationLog(Base):
    __tablename__ = "email_notification_logs"
    __table_args__ = (
        CheckConstraint(
            "notification_type IN ('test', 'digest', 'upcoming', 'low_balance', 'missed', 'weekly_summary')",
            name="ck_email_notification_logs_type",
        ),
        CheckConstraint(
            "status IN ('sent', 'failed')",
            name="ck_email_notification_logs_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    notification_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    user: Mapped["User"] = relationship(back_populates="email_notification_logs")


class WorkspaceInvite(Base):
    __tablename__ = "workspace_invites"
    __table_args__ = (
        CheckConstraint(
            "role IN ('full', 'read_only')",
            name="ck_workspace_invites_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_owner_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    workspace_owner: Mapped["User"] = relationship(
        back_populates="workspace_invites",
        foreign_keys=[workspace_owner_id],
    )
    created_by_user: Mapped["User | None"] = relationship(foreign_keys=[created_by_user_id])
    accepted_by_user: Mapped["User | None"] = relationship(foreign_keys=[accepted_by_user_id])


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_owner_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    actor_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_username: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    workspace_owner: Mapped["User"] = relationship(
        back_populates="audit_logs",
        foreign_keys=[workspace_owner_id],
    )
    actor_user: Mapped["User | None"] = relationship(foreign_keys=[actor_user_id])


class InAppNotification(Base):
    __tablename__ = "in_app_notifications"
    __table_args__ = (
        CheckConstraint(
            "notification_type IN ('upcoming', 'low_balance', 'missed', 'weekly_summary')",
            name="ck_in_app_notifications_type",
        ),
        CheckConstraint(
            "severity IN ('info', 'warning', 'danger')",
            name="ck_in_app_notifications_severity",
        ),
        UniqueConstraint(
            "workspace_owner_id",
            "dedupe_key",
            name="uq_in_app_notifications_owner_dedupe",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_owner_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    notification_type: Mapped[str] = mapped_column(String(32), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="info",
        server_default=text("'info'"),
    )
    is_read: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    is_dismissed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    workspace_owner: Mapped["User"] = relationship(
        back_populates="in_app_notifications",
        foreign_keys=[workspace_owner_id],
    )


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_owner_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    scopes_json: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    workspace_owner: Mapped["User"] = relationship(
        back_populates="api_tokens",
        foreign_keys=[workspace_owner_id],
    )
    created_by_user: Mapped["User | None"] = relationship(foreign_keys=[created_by_user_id])


class AiAssistantSettings(Base):
    __tablename__ = "ai_assistant_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    provider_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="OpenClaw", server_default=text("'OpenClaw'")
    )
    base_url: Mapped[str] = mapped_column(
        String(500), nullable=False, default="", server_default=text("''")
    )
    model: Mapped[str] = mapped_column(
        String(150), nullable=False, default="", server_default=text("''")
    )
    api_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    allow_member_access: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    system_instructions: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    user: Mapped["User"] = relationship(back_populates="ai_assistant_settings")
