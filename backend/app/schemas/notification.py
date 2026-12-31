from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)

from app.schemas.common import CashflowType, MoneyDecimal

ALLOWED_UPCOMING_DAYS: frozenset[int] = frozenset({1, 3, 7})
ALLOWED_LOW_BALANCE_DAYS: frozenset[int] = frozenset({7, 14, 21, 30})

_EMAIL_ADAPTER = TypeAdapter(EmailStr)


def _validate_optional_email(value: str | None, field_label: str) -> str:
    if value is None:
        return ""
    cleaned = value.strip()
    if not cleaned:
        return ""
    try:
        return str(_EMAIL_ADAPTER.validate_python(cleaned))
    except Exception as exc:
        raise ValueError(f"{field_label} must be a valid email address") from exc


def _validate_host(value: str | None) -> str:
    if value is None:
        return ""
    cleaned = value.strip()
    if not cleaned:
        return ""
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("SMTP host cannot contain whitespace")
    return cleaned


def _validate_header_text(value: str | None, default: str = "") -> str:
    if value is None:
        return default
    cleaned = value.replace("\r", " ").replace("\n", " ").strip()
    return cleaned


class SmtpSecurity(StrEnum):
    starttls = "starttls"
    ssl = "ssl"
    none = "none"


class NotificationType(StrEnum):
    test = "test"
    digest = "digest"
    upcoming = "upcoming"
    low_balance = "low_balance"
    missed = "missed"
    weekly_summary = "weekly_summary"


class InAppNotificationType(StrEnum):
    upcoming = "upcoming"
    low_balance = "low_balance"
    missed = "missed"
    weekly_summary = "weekly_summary"


class InAppNotificationSeverity(StrEnum):
    info = "info"
    warning = "warning"
    danger = "danger"


class NotificationDeliveryStatus(StrEnum):
    sent = "sent"
    failed = "failed"


class EmailNotificationLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    notification_type: NotificationType
    dedupe_key: str | None = None
    subject: str
    recipient: str
    status: NotificationDeliveryStatus
    error_message: str | None = None
    sent_at: datetime


class EmailNotificationSettingsSummary(BaseModel):
    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: SmtpSecurity = SmtpSecurity.starttls
    smtp_username: str = ""
    has_smtp_password: bool = False
    from_email: str = ""
    from_name: str = "Debt & Cashflow Tracker"
    to_email: str = ""
    effective_to_email: str = ""
    upcoming_enabled: bool = True
    upcoming_days: list[int] = Field(default_factory=lambda: [1, 3, 7])
    low_balance_enabled: bool = True
    low_balance_days: list[int] = Field(default_factory=lambda: [7, 14, 21, 30])
    low_balance_threshold: MoneyDecimal = Decimal("0.00")
    missed_items_enabled: bool = True
    digest_hour_utc: int = 13
    weekly_summary_enabled: bool = False
    weekly_summary_day: int = Field(default=0, ge=0, le=6)
    last_evaluated_at: datetime | None = None
    last_sent_at: datetime | None = None
    last_error: str | None = None


class EmailNotificationSettingsResponse(EmailNotificationSettingsSummary):
    configured: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None
    recent_logs: list[EmailNotificationLogResponse] = Field(default_factory=list)


class EmailNotificationSettingsUpdate(BaseModel):
    enabled: bool = False
    smtp_host: str = Field(default="", max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: SmtpSecurity = SmtpSecurity.starttls
    smtp_username: str = Field(default="", max_length=255)
    smtp_password: str | None = Field(default=None, max_length=512)
    clear_smtp_password: bool = False
    from_email: str = Field(default="", max_length=255)
    from_name: str = Field(default="Debt & Cashflow Tracker", max_length=150)
    to_email: str = Field(default="", max_length=255)
    upcoming_enabled: bool = True
    upcoming_days: list[int] = Field(default_factory=lambda: [1, 3, 7])
    low_balance_enabled: bool = True
    low_balance_days: list[int] = Field(default_factory=lambda: [7, 14, 21, 30])
    low_balance_threshold: MoneyDecimal = Field(
        default=Decimal("0.00"),
        ge=Decimal("0.00"),
        le=Decimal("999999999.99"),
    )
    missed_items_enabled: bool = True
    digest_hour_utc: int = Field(default=13, ge=0, le=23)
    weekly_summary_enabled: bool = False
    weekly_summary_day: int = Field(default=0, ge=0, le=6)

    @field_validator("smtp_host")
    @classmethod
    def validate_smtp_host(cls, v: str) -> str:
        return _validate_host(v)

    @field_validator("smtp_username")
    @classmethod
    def validate_smtp_username(cls, v: str) -> str:
        return _validate_header_text(v)

    @field_validator("from_email")
    @classmethod
    def validate_from_email(cls, v: str) -> str:
        return _validate_optional_email(v, "from_email")

    @field_validator("to_email")
    @classmethod
    def validate_to_email(cls, v: str) -> str:
        return _validate_optional_email(v, "to_email")

    @field_validator("from_name")
    @classmethod
    def validate_from_name(cls, v: str) -> str:
        cleaned = _validate_header_text(v)
        return cleaned or "Debt & Cashflow Tracker"

    @field_validator("upcoming_days")
    @classmethod
    def validate_upcoming_days(cls, v: list[int]) -> list[int]:
        invalid = [d for d in v if d not in ALLOWED_UPCOMING_DAYS]
        if invalid:
            raise ValueError(
                f"upcoming_days may only contain values from {sorted(ALLOWED_UPCOMING_DAYS)}"
            )
        return sorted(set(v))

    @field_validator("low_balance_days")
    @classmethod
    def validate_low_balance_days(cls, v: list[int]) -> list[int]:
        invalid = [d for d in v if d not in ALLOWED_LOW_BALANCE_DAYS]
        if invalid:
            raise ValueError(
                f"low_balance_days may only contain values from {sorted(ALLOWED_LOW_BALANCE_DAYS)}"
            )
        return sorted(set(v))

    @model_validator(mode="after")
    def validate_enabled_requires_relay(self) -> "EmailNotificationSettingsUpdate":
        if self.enabled:
            if not self.smtp_host:
                raise ValueError("smtp_host is required when email notifications are enabled")
            if not self.from_email:
                raise ValueError("from_email is required when email notifications are enabled")
        return self


class EmailNotificationTestRequest(BaseModel):
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_security: SmtpSecurity | None = None
    smtp_username: str | None = Field(default=None, max_length=255)
    smtp_password: str | None = Field(default=None, max_length=512)
    from_email: str | None = Field(default=None, max_length=255)
    from_name: str | None = Field(default=None, max_length=150)
    to_email: str | None = Field(default=None, max_length=255)

    @field_validator("smtp_host")
    @classmethod
    def validate_optional_host(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _validate_host(v)

    @field_validator("smtp_username")
    @classmethod
    def validate_optional_username(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _validate_header_text(v)

    @field_validator("from_email")
    @classmethod
    def validate_optional_from_email(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _validate_optional_email(v, "from_email")

    @field_validator("to_email")
    @classmethod
    def validate_optional_to_email(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _validate_optional_email(v, "to_email")

    @field_validator("from_name")
    @classmethod
    def validate_optional_from_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _validate_header_text(v)


class EmailNotificationTestResponse(BaseModel):
    success: bool
    recipient: str
    subject: str
    detail: str
    log: EmailNotificationLogResponse


class UpcomingAlertItem(BaseModel):
    source: Literal["scheduled_cashflow", "debt_due_date"]
    item_id: int
    title: str
    due_date: date
    days_until: int
    horizon_days: int
    amount: MoneyDecimal
    flow_type: CashflowType
    dedupe_key: str


class LowBalanceAlertItem(BaseModel):
    horizon_days: int
    first_breach_date: date
    lowest_balance: MoneyDecimal
    lowest_balance_date: date
    threshold: MoneyDecimal
    trigger_events: list[str] = Field(default_factory=list)
    dedupe_key: str


class MissedAlertItem(BaseModel):
    source: Literal["scheduled_cashflow", "debt_due_date"]
    item_id: int
    title: str
    due_date: date
    days_overdue: int
    amount: MoneyDecimal
    flow_type: CashflowType
    dedupe_key: str


class EmailNotificationRunRequest(BaseModel):
    dry_run: bool = False
    as_of_date: date | None = None
    include_weekly_summary: bool = False


class EmailNotificationRunResponse(BaseModel):
    as_of_date: date
    dry_run: bool
    recipient: str
    subject: str | None = None
    notification_type: NotificationType | None = None
    upcoming_items: list[UpcomingAlertItem] = Field(default_factory=list)
    low_balance_alerts: list[LowBalanceAlertItem] = Field(default_factory=list)
    missed_items: list[MissedAlertItem] = Field(default_factory=list)
    total_alerts: int = 0
    would_send: bool = False
    sent: bool = False
    skipped_as_duplicate: bool = False
    detail: str
    log: EmailNotificationLogResponse | None = None


class InAppNotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_owner_id: int
    notification_type: InAppNotificationType
    dedupe_key: str
    title: str
    body: str
    severity: InAppNotificationSeverity
    is_read: bool
    read_at: datetime | None = None
    created_at: datetime


class InAppNotificationListResponse(BaseModel):
    items: list[InAppNotificationResponse] = Field(default_factory=list)
    unread_count: int
    total: int
