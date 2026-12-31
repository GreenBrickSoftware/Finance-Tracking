import asyncio
import calendar
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import html
import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import SessionLocal
from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    DebtPayment,
    EmailNotificationLog,
    EmailNotificationSettings,
    ScheduledCashflow,
    User,
    utcnow,
)
from app.schemas.common import CashflowType, quantize_money
from app.schemas.notification import (
    ALLOWED_LOW_BALANCE_DAYS,
    ALLOWED_UPCOMING_DAYS,
    EmailNotificationLogResponse,
    EmailNotificationRunResponse,
    EmailNotificationSettingsResponse,
    EmailNotificationSettingsSummary,
    LowBalanceAlertItem,
    MissedAlertItem,
    NotificationDeliveryStatus,
    NotificationType,
    SmtpSecurity,
    UpcomingAlertItem,
)
from app.services.crypto_service import CredentialDecryptionError, decrypt_secret
from app.services.email_service import (
    EmailDeliveryError,
    SmtpRelayConfig,
    send_email,
)
from app.services.forecast_engine import (
    ZERO,
    compute_cashflow_forecast,
    iter_cashflow_occurrences,
)

logger = logging.getLogger(__name__)

DEFAULT_UPCOMING_DAYS: list[int] = [1, 3, 7]
DEFAULT_LOW_BALANCE_DAYS: list[int] = [7, 14, 21, 30]


def _to_money(value: Decimal | int | float | str) -> Decimal:
    if isinstance(value, Decimal):
        return quantize_money(value)
    return quantize_money(Decimal(str(value)))


def parse_day_list(raw: str | None, allowed: frozenset[int], fallback: list[int]) -> list[int]:
    if not raw:
        return list(fallback)
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return list(fallback)
        return sorted({int(item) for item in parsed if int(item) in allowed})
    except (ValueError, TypeError):
        return list(fallback)


def dump_day_list(days: Sequence[int]) -> str:
    return json.dumps(sorted(set(int(d) for d in days)))


def resolve_effective_recipient(user: User, setting: EmailNotificationSettings | None) -> str:
    if setting is not None and setting.to_email.strip():
        return setting.to_email.strip()
    return user.email


def settings_model_to_summary(
    user: User,
    setting: EmailNotificationSettings,
) -> EmailNotificationSettingsSummary:
    return EmailNotificationSettingsSummary(
        enabled=bool(setting.enabled),
        smtp_host=setting.smtp_host or "",
        smtp_port=int(setting.smtp_port),
        smtp_security=SmtpSecurity(setting.smtp_security),
        smtp_username=setting.smtp_username or "",
        has_smtp_password=bool(setting.smtp_password_encrypted),
        from_email=setting.from_email or "",
        from_name=setting.from_name or "Debt & Cashflow Tracker",
        to_email=setting.to_email or "",
        effective_to_email=resolve_effective_recipient(user, setting),
        upcoming_enabled=bool(setting.upcoming_enabled),
        upcoming_days=parse_day_list(
            setting.upcoming_days, ALLOWED_UPCOMING_DAYS, DEFAULT_UPCOMING_DAYS
        ),
        low_balance_enabled=bool(setting.low_balance_enabled),
        low_balance_days=parse_day_list(
            setting.low_balance_days, ALLOWED_LOW_BALANCE_DAYS, DEFAULT_LOW_BALANCE_DAYS
        ),
        low_balance_threshold=_to_money(setting.low_balance_threshold),
        missed_items_enabled=bool(setting.missed_items_enabled),
        digest_hour_utc=int(setting.digest_hour_utc),
        last_evaluated_at=setting.last_evaluated_at,
        last_sent_at=setting.last_sent_at,
        last_error=setting.last_error,
    )


def settings_model_to_response(
    user: User,
    setting: EmailNotificationSettings | None,
    recent_logs: Sequence[EmailNotificationLog],
) -> EmailNotificationSettingsResponse:
    log_items = [EmailNotificationLogResponse.model_validate(log) for log in recent_logs]
    if setting is None:
        return EmailNotificationSettingsResponse(
            configured=False,
            enabled=False,
            smtp_host="",
            smtp_port=587,
            smtp_security=SmtpSecurity.starttls,
            smtp_username="",
            has_smtp_password=False,
            from_email="",
            from_name="Debt & Cashflow Tracker",
            to_email="",
            effective_to_email=user.email,
            upcoming_enabled=True,
            upcoming_days=list(DEFAULT_UPCOMING_DAYS),
            low_balance_enabled=True,
            low_balance_days=list(DEFAULT_LOW_BALANCE_DAYS),
            low_balance_threshold=Decimal("0.00"),
            missed_items_enabled=True,
            digest_hour_utc=13,
            last_evaluated_at=None,
            last_sent_at=None,
            last_error=None,
            created_at=None,
            updated_at=None,
            recent_logs=log_items,
        )

    summary = settings_model_to_summary(user, setting)
    return EmailNotificationSettingsResponse(
        **summary.model_dump(),
        configured=True,
        created_at=setting.created_at,
        updated_at=setting.updated_at,
        recent_logs=log_items,
    )


def _iter_year_months(start_date: date, end_date: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = start_date.year, start_date.month
    while (year, month) <= (end_date.year, end_date.month):
        months.append((year, month))
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
    return months


def _smallest_matching_horizon(days_until: int, sorted_horizons: list[int]) -> int | None:
    for horizon in sorted_horizons:
        if days_until <= horizon:
            return horizon
    return None


def evaluate_user_alerts(
    *,
    assets: Sequence[AssetAccount],
    debts: Sequence[DebtAccount],
    debt_payments: Sequence[DebtPayment],
    scheduled_cashflows: Sequence[ScheduledCashflow],
    cashflow_ledger: Sequence[CashflowLedger],
    upcoming_enabled: bool = True,
    upcoming_days: Sequence[int] = DEFAULT_UPCOMING_DAYS,
    low_balance_enabled: bool = True,
    low_balance_days: Sequence[int] = DEFAULT_LOW_BALANCE_DAYS,
    low_balance_threshold: Decimal = ZERO,
    missed_items_enabled: bool = True,
    today: date | None = None,
) -> tuple[list[UpcomingAlertItem], list[LowBalanceAlertItem], list[MissedAlertItem]]:
    """Deterministically evaluate upcoming, low-balance, and missed/overdue alerts."""
    ref_date = today or date.today()
    active_cashflows = [cf for cf in scheduled_cashflows if cf.is_active]
    linked_debt_ids = {
        cf.linked_debt_id for cf in active_cashflows if cf.linked_debt_id is not None
    }

    upcoming_items: list[UpcomingAlertItem] = []
    sorted_upcoming_horizons = sorted(
        {int(d) for d in upcoming_days if int(d) in ALLOWED_UPCOMING_DAYS}
    )
    if upcoming_enabled and sorted_upcoming_horizons:
        max_upcoming = sorted_upcoming_horizons[-1]
        window_end = ref_date + timedelta(days=max_upcoming)

        for cf in sorted(active_cashflows, key=lambda c: c.id):
            occurrences = iter_cashflow_occurrences(
                cf.next_date,
                cf.frequency,
                cf.end_date,
                ref_date,
                window_end,
            )
            for occ_date in occurrences:
                days_until = (occ_date - ref_date).days
                horizon = _smallest_matching_horizon(days_until, sorted_upcoming_horizons)
                if horizon is None:
                    continue
                upcoming_items.append(
                    UpcomingAlertItem(
                        source="scheduled_cashflow",
                        item_id=cf.id,
                        title=cf.title,
                        due_date=occ_date,
                        days_until=days_until,
                        horizon_days=horizon,
                        amount=_to_money(cf.amount),
                        flow_type=CashflowType(cf.flow_type),
                        dedupe_key=f"upcoming:cf:{cf.id}:{occ_date.isoformat()}:h{horizon}",
                    )
                )

        year_months = _iter_year_months(ref_date, window_end)
        for debt in sorted(debts, key=lambda d: d.id):
            if not debt.is_active or debt.id in linked_debt_ids:
                continue
            balance = _to_money(debt.balance)
            min_payment = _to_money(debt.min_payment)
            if balance <= ZERO or min_payment <= ZERO:
                continue
            for year, month in year_months:
                due_day = min(debt.due_day, calendar.monthrange(year, month)[1])
                due_date = date(year, month, due_day)
                if ref_date <= due_date <= window_end:
                    days_until = (due_date - ref_date).days
                    horizon = _smallest_matching_horizon(days_until, sorted_upcoming_horizons)
                    if horizon is None:
                        continue
                    amount_due = min(min_payment, balance)
                    upcoming_items.append(
                        UpcomingAlertItem(
                            source="debt_due_date",
                            item_id=debt.id,
                            title=f"{debt.name} (Min Payment)",
                            due_date=due_date,
                            days_until=days_until,
                            horizon_days=horizon,
                            amount=amount_due,
                            flow_type=CashflowType.debit,
                            dedupe_key=f"upcoming:debt:{debt.id}:{due_date.isoformat()}:h{horizon}",
                        )
                    )

        upcoming_items.sort(key=lambda item: (item.due_date, item.source, item.item_id))

    low_balance_alerts: list[LowBalanceAlertItem] = []
    sorted_low_horizons = sorted(
        {int(d) for d in low_balance_days if int(d) in ALLOWED_LOW_BALANCE_DAYS}
    )
    threshold = _to_money(low_balance_threshold)
    if low_balance_enabled and sorted_low_horizons:
        max_low_horizon = sorted_low_horizons[-1]
        forecast = compute_cashflow_forecast(
            assets,
            scheduled_cashflows,
            debts,
            days=max_low_horizon,
            start_date=ref_date,
            low_balance_threshold=threshold,
        )

        last_signature: tuple[date, date, Decimal] | None = None
        for horizon in sorted_low_horizons:
            horizon_end = ref_date + timedelta(days=horizon)
            breach_points = [
                pt
                for pt in forecast.points
                if pt.projection_date <= horizon_end and pt.is_low_balance
            ]
            if not breach_points:
                continue

            first_pt = breach_points[0]
            lowest_pt = min(breach_points, key=lambda p: (p.projected_balance, p.projection_date))
            signature = (
                first_pt.projection_date,
                lowest_pt.projection_date,
                lowest_pt.projected_balance,
            )
            if signature == last_signature:
                continue
            last_signature = signature

            events = list(first_pt.events) if first_pt.events else list(lowest_pt.events)
            low_balance_alerts.append(
                LowBalanceAlertItem(
                    horizon_days=horizon,
                    first_breach_date=first_pt.projection_date,
                    lowest_balance=lowest_pt.projected_balance,
                    lowest_balance_date=lowest_pt.projection_date,
                    threshold=threshold,
                    trigger_events=events,
                    dedupe_key=(
                        f"low_balance:h{horizon}:{first_pt.projection_date.isoformat()}:"
                        f"{lowest_pt.projected_balance:.2f}:{threshold:.2f}"
                    ),
                )
            )

    missed_items: list[MissedAlertItem] = []
    if missed_items_enabled:
        active_ledger = [entry for entry in cashflow_ledger if not entry.is_reversed]
        ledger_by_scheduled: dict[int, list[CashflowLedger]] = {}
        for entry in active_ledger:
            if entry.scheduled_id is not None:
                ledger_by_scheduled.setdefault(entry.scheduled_id, []).append(entry)

        for cf in sorted(active_cashflows, key=lambda c: c.id):
            if cf.next_date >= ref_date:
                continue
            # Treat the occurrence as recorded if a non-reversed ledger entry exists
            # for this schedule on/after (next_date - 3 days).
            grace_start = cf.next_date - timedelta(days=3)
            recorded = any(
                entry.posted_date >= grace_start for entry in ledger_by_scheduled.get(cf.id, [])
            )
            if not recorded:
                missed_items.append(
                    MissedAlertItem(
                        source="scheduled_cashflow",
                        item_id=cf.id,
                        title=cf.title,
                        due_date=cf.next_date,
                        days_overdue=(ref_date - cf.next_date).days,
                        amount=_to_money(cf.amount),
                        flow_type=CashflowType(cf.flow_type),
                        dedupe_key=f"missed:cf:{cf.id}:{cf.next_date.isoformat()}",
                    )
                )

        payments_by_debt: dict[int, list[DebtPayment]] = {}
        for pmt in debt_payments:
            payments_by_debt.setdefault(pmt.debt_account_id, []).append(pmt)

        last_day_of_month = calendar.monthrange(ref_date.year, ref_date.month)[1]
        month_start = date(ref_date.year, ref_date.month, 1)
        for debt in sorted(debts, key=lambda d: d.id):
            if not debt.is_active or debt.id in linked_debt_ids:
                continue
            balance = _to_money(debt.balance)
            min_payment = _to_money(debt.min_payment)
            if balance <= ZERO or min_payment <= ZERO:
                continue
            due_day = min(debt.due_day, last_day_of_month)
            current_cycle_due = date(ref_date.year, ref_date.month, due_day)
            if current_cycle_due >= ref_date:
                continue
            cycle_window_start = min(month_start, current_cycle_due - timedelta(days=7))
            paid_in_cycle = any(
                cycle_window_start <= pmt.payment_date <= ref_date
                for pmt in payments_by_debt.get(debt.id, [])
            )
            if not paid_in_cycle:
                missed_items.append(
                    MissedAlertItem(
                        source="debt_due_date",
                        item_id=debt.id,
                        title=f"{debt.name} (Min Payment)",
                        due_date=current_cycle_due,
                        days_overdue=(ref_date - current_cycle_due).days,
                        amount=min(min_payment, balance),
                        flow_type=CashflowType.debit,
                        dedupe_key=f"missed:debt:{debt.id}:{current_cycle_due.isoformat()}",
                    )
                )

        missed_items.sort(key=lambda item: (item.due_date, item.source, item.item_id))

    return upcoming_items, low_balance_alerts, missed_items


def _determine_notification_type(
    upcoming_items: Sequence[UpcomingAlertItem],
    low_balance_alerts: Sequence[LowBalanceAlertItem],
    missed_items: Sequence[MissedAlertItem],
) -> NotificationType | None:
    active_categories: list[NotificationType] = []
    if upcoming_items:
        active_categories.append(NotificationType.upcoming)
    if low_balance_alerts:
        active_categories.append(NotificationType.low_balance)
    if missed_items:
        active_categories.append(NotificationType.missed)

    if not active_categories:
        return None
    if len(active_categories) == 1:
        return active_categories[0]
    return NotificationType.digest


def compute_alert_dedupe_key(
    notification_type: NotificationType,
    upcoming_items: Sequence[UpcomingAlertItem],
    low_balance_alerts: Sequence[LowBalanceAlertItem],
    missed_items: Sequence[MissedAlertItem],
) -> str:
    keys = sorted(
        [item.dedupe_key for item in upcoming_items]
        + [item.dedupe_key for item in low_balance_alerts]
        + [item.dedupe_key for item in missed_items]
    )
    digest = hashlib.sha256("|".join(keys).encode("utf-8")).hexdigest()[:32]
    return f"{notification_type.value}:{digest}"


def _format_currency(amount: Decimal) -> str:
    if amount < ZERO:
        return f"-${abs(amount):,.2f}"
    return f"${amount:,.2f}"


def render_alert_email(
    *,
    username: str,
    as_of_date: date,
    notification_type: NotificationType,
    upcoming_items: Sequence[UpcomingAlertItem],
    low_balance_alerts: Sequence[LowBalanceAlertItem],
    missed_items: Sequence[MissedAlertItem],
) -> tuple[str, str, str]:
    """Render subject, plain text, and HTML bodies for a financial alert digest."""
    total_count = len(upcoming_items) + len(low_balance_alerts) + len(missed_items)
    if notification_type == NotificationType.upcoming:
        subject = f"Debt & Cashflow Tracker: {len(upcoming_items)} Upcoming Item(s)"
    elif notification_type == NotificationType.low_balance:
        subject = "Debt & Cashflow Tracker: Projected Low Balance Alert"
    elif notification_type == NotificationType.missed:
        subject = f"Debt & Cashflow Tracker: {len(missed_items)} Missed / Overdue Item(s)"
    else:
        subject = f"Debt & Cashflow Tracker: Financial Alert Digest ({total_count} item(s))"

    text_lines = [
        f"Hello {username},",
        "",
        f"Here is your financial alert summary as of {as_of_date.isoformat()}:",
        "",
    ]

    html_sections: list[str] = []

    if missed_items:
        text_lines.append(f"MISSED / OVERDUE ITEMS ({len(missed_items)}):")
        rows = []
        for item in missed_items:
            day_label = "day" if item.days_overdue == 1 else "days"
            text_lines.append(
                f"  - {item.title}: {_format_currency(item.amount)} "
                f"(due {item.due_date.isoformat()}, {item.days_overdue} {day_label} overdue)"
            )
            rows.append(
                "<tr>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;'>{html.escape(item.title)}</td>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;'>{item.due_date.isoformat()} ({item.days_overdue}d overdue)</td>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;text-align:right;font-weight:600;'>{_format_currency(item.amount)}</td>"
                "</tr>"
            )
        text_lines.append("")
        html_sections.append(
            "<div style='margin-bottom:20px;'>"
            "<h3 style='margin:0 0 8px;color:#be123c;font-size:15px;'>Missed / Overdue Items</h3>"
            "<table style='width:100%;border-collapse:collapse;font-size:13px;'>"
            "<thead><tr style='background:#fff1f2;text-align:left;'>"
            "<th style='padding:8px;'>Item</th><th style='padding:8px;'>Due Date</th>"
            "<th style='padding:8px;text-align:right;'>Amount</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )

    if low_balance_alerts:
        text_lines.append(f"LOW BALANCE FORECAST WARNINGS ({len(low_balance_alerts)}):")
        rows = []
        for alert in low_balance_alerts:
            text_lines.append(
                f"  - Within {alert.horizon_days} days: drops below {_format_currency(alert.threshold)} "
                f"starting {alert.first_breach_date.isoformat()} "
                f"(lowest {_format_currency(alert.lowest_balance)} on {alert.lowest_balance_date.isoformat()})"
            )
            rows.append(
                "<tr>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;'>{alert.horizon_days}-day window</td>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;'>{alert.first_breach_date.isoformat()}</td>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;text-align:right;font-weight:600;color:#b45309;'>"
                f"{_format_currency(alert.lowest_balance)} (on {alert.lowest_balance_date.isoformat()})</td>"
                "</tr>"
            )
        text_lines.append("")
        html_sections.append(
            "<div style='margin-bottom:20px;'>"
            "<h3 style='margin:0 0 8px;color:#b45309;font-size:15px;'>Low Balance Forecast Warnings</h3>"
            "<table style='width:100%;border-collapse:collapse;font-size:13px;'>"
            "<thead><tr style='background:#fffbeb;text-align:left;'>"
            "<th style='padding:8px;'>Horizon</th><th style='padding:8px;'>First Breach</th>"
            "<th style='padding:8px;text-align:right;'>Lowest Projected</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )

    if upcoming_items:
        text_lines.append(f"UPCOMING ITEMS ({len(upcoming_items)}):")
        rows = []
        for item in upcoming_items:
            when = "today" if item.days_until == 0 else f"in {item.days_until}d"
            text_lines.append(
                f"  - {item.title} ({item.flow_type.value}): {_format_currency(item.amount)} "
                f"on {item.due_date.isoformat()} ({when}, {item.horizon_days}d window)"
            )
            rows.append(
                "<tr>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;'>{html.escape(item.title)}</td>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;'>{item.due_date.isoformat()} ({when})</td>"
                f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;text-align:right;font-weight:600;'>{_format_currency(item.amount)}</td>"
                "</tr>"
            )
        text_lines.append("")
        html_sections.append(
            "<div style='margin-bottom:20px;'>"
            "<h3 style='margin:0 0 8px;color:#047857;font-size:15px;'>Upcoming Items</h3>"
            "<table style='width:100%;border-collapse:collapse;font-size:13px;'>"
            "<thead><tr style='background:#ecfdf5;text-align:left;'>"
            "<th style='padding:8px;'>Item</th><th style='padding:8px;'>Due Date</th>"
            "<th style='padding:8px;text-align:right;'>Amount</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )

    text_lines.append("Manage your notification rules anytime in Settings.")
    text_body = "\n".join(text_lines)

    html_body = f"""<!doctype html>
<html>
  <body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;background:#f8fafc;padding:24px;">
    <div style="max-width:620px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:24px;">
      <h2 style="margin:0 0 6px;color:#0f172a;font-size:18px;">Debt &amp; Cashflow Tracker Alert Digest</h2>
      <p style="margin:0 0 20px;font-size:13px;color:#64748b;">
        Summary for <strong>{html.escape(username)}</strong> as of {as_of_date.isoformat()}
      </p>
      {''.join(html_sections)}
      <p style="margin:16px 0 0;font-size:12px;color:#64748b;">
        You can configure alert horizons, low-balance threshold, or SMTP relay settings in Account Settings.
      </p>
    </div>
  </body>
</html>"""
    return subject, text_body, html_body


def _load_user_financial_data(
    db: Session,
    user_id: int,
) -> tuple[
    list[AssetAccount],
    list[DebtAccount],
    list[DebtPayment],
    list[ScheduledCashflow],
    list[CashflowLedger],
]:
    assets = list(
        db.scalars(
            select(AssetAccount).where(AssetAccount.user_id == user_id).order_by(AssetAccount.id)
        )
    )
    debts = list(
        db.scalars(
            select(DebtAccount).where(DebtAccount.user_id == user_id).order_by(DebtAccount.id)
        )
    )
    payments = list(
        db.scalars(
            select(DebtPayment)
            .where(DebtPayment.user_id == user_id)
            .order_by(DebtPayment.payment_date.asc(), DebtPayment.id.asc())
        )
    )
    cashflows = list(
        db.scalars(
            select(ScheduledCashflow)
            .where(ScheduledCashflow.user_id == user_id)
            .order_by(ScheduledCashflow.id)
        )
    )
    ledger = list(
        db.scalars(
            select(CashflowLedger)
            .where(CashflowLedger.user_id == user_id)
            .order_by(CashflowLedger.posted_date.asc(), CashflowLedger.id.asc())
        )
    )
    return assets, debts, payments, cashflows, ledger


def _has_sent_dedupe_key(db: Session, user_id: int, dedupe_key: str) -> bool:
    existing_id = db.scalar(
        select(EmailNotificationLog.id)
        .where(
            EmailNotificationLog.user_id == user_id,
            EmailNotificationLog.dedupe_key == dedupe_key,
            EmailNotificationLog.status == NotificationDeliveryStatus.sent.value,
        )
        .limit(1)
    )
    return existing_id is not None


async def run_notifications_for_user(
    db: Session,
    user: User,
    setting: EmailNotificationSettings | None,
    app_settings: Settings,
    *,
    dry_run: bool = False,
    as_of_date: date | None = None,
) -> EmailNotificationRunResponse:
    """Evaluate alerts for a user and optionally send via their configured SMTP relay."""
    ref_date = as_of_date or date.today()
    recipient = resolve_effective_recipient(user, setting)

    if setting is not None:
        upcoming_enabled = bool(setting.upcoming_enabled)
        upcoming_days = parse_day_list(
            setting.upcoming_days, ALLOWED_UPCOMING_DAYS, DEFAULT_UPCOMING_DAYS
        )
        low_balance_enabled = bool(setting.low_balance_enabled)
        low_balance_days = parse_day_list(
            setting.low_balance_days, ALLOWED_LOW_BALANCE_DAYS, DEFAULT_LOW_BALANCE_DAYS
        )
        low_balance_threshold = _to_money(setting.low_balance_threshold)
        missed_items_enabled = bool(setting.missed_items_enabled)
    else:
        upcoming_enabled = True
        upcoming_days = list(DEFAULT_UPCOMING_DAYS)
        low_balance_enabled = True
        low_balance_days = list(DEFAULT_LOW_BALANCE_DAYS)
        low_balance_threshold = ZERO
        missed_items_enabled = True

    assets, debts, payments, cashflows, ledger = _load_user_financial_data(db, user.id)
    upcoming_items, low_balance_alerts, missed_items = evaluate_user_alerts(
        assets=assets,
        debts=debts,
        debt_payments=payments,
        scheduled_cashflows=cashflows,
        cashflow_ledger=ledger,
        upcoming_enabled=upcoming_enabled,
        upcoming_days=upcoming_days,
        low_balance_enabled=low_balance_enabled,
        low_balance_days=low_balance_days,
        low_balance_threshold=low_balance_threshold,
        missed_items_enabled=missed_items_enabled,
        today=ref_date,
    )

    total_alerts = len(upcoming_items) + len(low_balance_alerts) + len(missed_items)
    notif_type = _determine_notification_type(upcoming_items, low_balance_alerts, missed_items)

    if total_alerts == 0 or notif_type is None:
        if not dry_run and setting is not None:
            setting.last_evaluated_at = utcnow()
            db.add(setting)
            db.commit()
        return EmailNotificationRunResponse(
            as_of_date=ref_date,
            dry_run=dry_run,
            recipient=recipient,
            subject=None,
            notification_type=None,
            upcoming_items=[],
            low_balance_alerts=[],
            missed_items=[],
            total_alerts=0,
            would_send=False,
            sent=False,
            skipped_as_duplicate=False,
            detail="No alerts triggered for your current notification rules.",
            log=None,
        )

    dedupe_key = compute_alert_dedupe_key(
        notif_type, upcoming_items, low_balance_alerts, missed_items
    )
    already_sent = _has_sent_dedupe_key(db, user.id, dedupe_key)
    subject, text_body, html_body = render_alert_email(
        username=user.username,
        as_of_date=ref_date,
        notification_type=notif_type,
        upcoming_items=upcoming_items,
        low_balance_alerts=low_balance_alerts,
        missed_items=missed_items,
    )

    if dry_run:
        detail = (
            f"Preview found {total_alerts} alert(s), already sent previously."
            if already_sent
            else f"Preview found {total_alerts} alert(s) ready to send."
        )
        return EmailNotificationRunResponse(
            as_of_date=ref_date,
            dry_run=True,
            recipient=recipient,
            subject=subject,
            notification_type=notif_type,
            upcoming_items=upcoming_items,
            low_balance_alerts=low_balance_alerts,
            missed_items=missed_items,
            total_alerts=total_alerts,
            would_send=not already_sent,
            sent=False,
            skipped_as_duplicate=already_sent,
            detail=detail,
            log=None,
        )

    now = utcnow()
    if already_sent:
        if setting is not None:
            setting.last_evaluated_at = now
            db.add(setting)
            db.commit()
        return EmailNotificationRunResponse(
            as_of_date=ref_date,
            dry_run=False,
            recipient=recipient,
            subject=subject,
            notification_type=notif_type,
            upcoming_items=upcoming_items,
            low_balance_alerts=low_balance_alerts,
            missed_items=missed_items,
            total_alerts=total_alerts,
            would_send=False,
            sent=False,
            skipped_as_duplicate=True,
            detail="Identical alerts were already sent; skipped duplicate email.",
            log=None,
        )

    if setting is None or not setting.smtp_host.strip() or not setting.from_email.strip():
        raise EmailDeliveryError(
            "SMTP relay host and From email must be configured before sending notifications."
        )

    password: str | None = None
    if setting.smtp_password_encrypted:
        try:
            enc_keys = app_settings.smtp_encryption_keys
            password = decrypt_secret(
                setting.smtp_password_encrypted,
                enc_keys[0] if enc_keys else "",
                fallback_keys=enc_keys[1:],
                user_id=setting.user_id,
            )
        except CredentialDecryptionError as exc:
            err_msg = str(exc)
            log_entry = EmailNotificationLog(
                user_id=user.id,
                notification_type=notif_type.value,
                dedupe_key=dedupe_key,
                subject=subject,
                recipient=recipient,
                status=NotificationDeliveryStatus.failed.value,
                error_message=err_msg,
                sent_at=now,
            )
            setting.last_evaluated_at = now
            setting.last_error = err_msg
            db.add_all([log_entry, setting])
            db.commit()
            db.refresh(log_entry)
            return EmailNotificationRunResponse(
                as_of_date=ref_date,
                dry_run=False,
                recipient=recipient,
                subject=subject,
                notification_type=notif_type,
                upcoming_items=upcoming_items,
                low_balance_alerts=low_balance_alerts,
                missed_items=missed_items,
                total_alerts=total_alerts,
                would_send=True,
                sent=False,
                skipped_as_duplicate=False,
                detail=err_msg,
                log=EmailNotificationLogResponse.model_validate(log_entry),
            )

    relay = SmtpRelayConfig(
        host=setting.smtp_host,
        port=int(setting.smtp_port),
        security=setting.smtp_security,
        username=setting.smtp_username or "",
        password=password,
        from_email=setting.from_email,
        from_name=setting.from_name or "Debt & Cashflow Tracker",
        timeout_seconds=app_settings.SMTP_TIMEOUT_SECONDS,
        allow_private_hosts=app_settings.SMTP_ALLOW_PRIVATE_HOSTS,
        allowed_ports=app_settings.smtp_allowed_ports_set,
    )

    user_id = user.id
    setting_id = setting.id
    # Release any open SQLite read transaction before awaiting outbound SMTP I/O.
    db.rollback()

    try:
        await send_email(
            relay,
            to_email=recipient,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )
        log_entry = EmailNotificationLog(
            user_id=user_id,
            notification_type=notif_type.value,
            dedupe_key=dedupe_key,
            subject=subject,
            recipient=recipient,
            status=NotificationDeliveryStatus.sent.value,
            error_message=None,
            sent_at=now,
        )
        db.add(log_entry)
        active_setting = db.get(EmailNotificationSettings, setting_id)
        if active_setting is not None:
            active_setting.last_evaluated_at = now
            active_setting.last_sent_at = now
            active_setting.last_error = None
            db.add(active_setting)
        db.commit()
        db.refresh(log_entry)
        return EmailNotificationRunResponse(
            as_of_date=ref_date,
            dry_run=False,
            recipient=recipient,
            subject=subject,
            notification_type=notif_type,
            upcoming_items=upcoming_items,
            low_balance_alerts=low_balance_alerts,
            missed_items=missed_items,
            total_alerts=total_alerts,
            would_send=True,
            sent=True,
            skipped_as_duplicate=False,
            detail=f"Sent alert email with {total_alerts} item(s) to {recipient}.",
            log=EmailNotificationLogResponse.model_validate(log_entry),
        )
    except EmailDeliveryError as exc:
        err_msg = str(exc)
        log_entry = EmailNotificationLog(
            user_id=user_id,
            notification_type=notif_type.value,
            dedupe_key=dedupe_key,
            subject=subject,
            recipient=recipient,
            status=NotificationDeliveryStatus.failed.value,
            error_message=err_msg,
            sent_at=now,
        )
        db.add(log_entry)
        active_setting = db.get(EmailNotificationSettings, setting_id)
        if active_setting is not None:
            active_setting.last_evaluated_at = now
            active_setting.last_error = err_msg
            db.add(active_setting)
        db.commit()
        db.refresh(log_entry)
        return EmailNotificationRunResponse(
            as_of_date=ref_date,
            dry_run=False,
            recipient=recipient,
            subject=subject,
            notification_type=notif_type,
            upcoming_items=upcoming_items,
            low_balance_alerts=low_balance_alerts,
            missed_items=missed_items,
            total_alerts=total_alerts,
            would_send=True,
            sent=False,
            skipped_as_duplicate=False,
            detail=err_msg,
            log=EmailNotificationLogResponse.model_validate(log_entry),
        )


def _is_due_for_scheduled_evaluation(
    setting: EmailNotificationSettings,
    now_utc: datetime,
) -> bool:
    if not setting.enabled or not setting.smtp_host.strip() or not setting.from_email.strip():
        return False
    if now_utc.hour < int(setting.digest_hour_utc):
        return False
    if setting.last_evaluated_at is not None:
        last_eval = setting.last_evaluated_at
        if last_eval.tzinfo is None:
            last_eval = last_eval.replace(tzinfo=timezone.utc)
        if last_eval.astimezone(timezone.utc).date() >= now_utc.date():
            return False
    return True


async def run_scheduled_notifications_pass(
    app_settings: Settings,
    *,
    now_utc: datetime | None = None,
    session_factory: type[Session] | object = SessionLocal,
) -> int:
    """Evaluate and send scheduled email notifications for all eligible users."""
    current_utc = now_utc or datetime.now(timezone.utc)
    sent_count = 0
    db: Session = session_factory()  # type: ignore[operator]
    try:
        rows = list(
            db.execute(
                select(EmailNotificationSettings, User)
                .join(User, User.id == EmailNotificationSettings.user_id)
                .where(EmailNotificationSettings.enabled.is_(True))
                .order_by(EmailNotificationSettings.user_id.asc())
            ).all()
        )
        for setting, user in rows:
            if not _is_due_for_scheduled_evaluation(setting, current_utc):
                continue
            try:
                result = await run_notifications_for_user(
                    db,
                    user,
                    setting,
                    app_settings,
                    dry_run=False,
                    as_of_date=current_utc.date(),
                )
                if result.sent:
                    sent_count += 1
            except Exception:
                logger.exception(
                    "Unexpected error evaluating scheduled email notifications for user_id=%s",
                    user.id,
                )
                db.rollback()
    finally:
        db.close()
    return sent_count


async def email_notification_scheduler_loop(app_settings: Settings) -> None:
    """Lightweight periodic asyncio task for per-user scheduled email notifications."""
    interval_seconds = max(60, int(app_settings.EMAIL_SCHEDULER_INTERVAL_MINUTES) * 60)
    logger.info(
        "Email notification scheduler started (interval=%ss)",
        interval_seconds,
    )
    try:
        await asyncio.sleep(5)
        while True:
            try:
                await run_scheduled_notifications_pass(app_settings)
            except Exception:
                logger.exception("Email notification scheduler tick failed")
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        logger.info("Email notification scheduler stopped")
        raise
