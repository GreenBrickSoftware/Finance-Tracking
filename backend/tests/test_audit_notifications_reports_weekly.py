import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.database import _table_needs_migration
from app.models import (
    AssetAccount,
    AuditLog,
    DebtAccount,
    DebtPayment,
    EmailNotificationLog,
    InAppNotification,
    ScheduledCashflow,
    User,
)
from app.services.notification_service import (
    compute_weekly_summary_dedupe_key,
    render_weekly_summary_email,
    run_scheduled_notifications_pass,
    sync_in_app_notifications_for_workspace,
)
from app.services.report_service import compute_historical_report


def _register(
    client: TestClient,
    username: str,
    email: str,
    password: str = "StrongPass123!",
) -> dict[str, Any]:
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _login(
    client: TestClient,
    username: str,
    password: str = "StrongPass123!",
) -> dict[str, Any]:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _smtp_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "enabled": True,
        "smtp_host": "smtp.example.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "smtp_username": "mailer@example.com",
        "smtp_password": "UltraSecretSmtpPassword!99",
        "from_email": "alerts@example.com",
        "from_name": "Finance Alerts",
        "to_email": "",
        "upcoming_enabled": True,
        "upcoming_days": [1, 3, 7],
        "low_balance_enabled": True,
        "low_balance_days": [7, 14, 21, 30],
        "low_balance_threshold": 200.00,
        "missed_items_enabled": True,
        "digest_hour_utc": 13,
        "weekly_summary_enabled": False,
        "weekly_summary_day": 0,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Feature 1: Household Audit Trail (#4)
# ---------------------------------------------------------------------------


def test_audit_trail_recording_filters_redaction_and_owner_only_access(
    client: TestClient,
    db_session: Session,
) -> None:
    owner_pw = "OwnerSecretPass!2026"
    member_pw = "MemberSecretPass!2026"
    smtp_pw = "SuperSecretSmtpPass!2026"

    _register(client, "audit_owner", "audit_owner@example.com", password=owner_pw)

    # Create a Full member and a Read Only member
    full_member = client.post(
        "/api/users/members",
        json={
            "username": "audit_full",
            "email": "audit_full@example.com",
            "password": member_pw,
            "role": "full",
        },
    )
    assert full_member.status_code == 201, full_member.text
    full_id = full_member.json()["id"]

    ro_member = client.post(
        "/api/users/members",
        json={
            "username": "audit_ro",
            "email": "audit_ro@example.com",
            "password": member_pw,
            "role": "read_only",
        },
    )
    assert ro_member.status_code == 201, ro_member.text

    # Create an invite (must NEVER log raw token)
    invite_resp = client.post(
        "/api/users/invites",
        json={"email": "invited@example.com", "role": "read_only", "send_email": False},
    )
    assert invite_resp.status_code == 201, invite_resp.text
    raw_invite_token = invite_resp.json()["invite_token"]

    # Save SMTP notification settings (must NEVER log SMTP password)
    notif_resp = client.put(
        "/api/notifications/settings",
        json=_smtp_payload(smtp_password=smtp_pw, weekly_summary_enabled=True, weekly_summary_day=2),
    )
    assert notif_resp.status_code == 200, notif_resp.text

    # Log in as Full member and create a debt
    client.post("/api/auth/logout")
    _login(client, "audit_full", password=member_pw)
    debt_resp = client.post(
        "/api/debts",
        json={
            "name": "Household Visa",
            "category": "credit_card",
            "balance": 1200.00,
            "apr": 19.99,
            "min_payment": 45.00,
            "due_day": 15,
        },
    )
    assert debt_resp.status_code == 201, debt_resp.text
    # Full member cannot read audit logs
    assert client.get("/api/audit-logs").status_code == 403

    # Read Only member cannot read audit logs
    client.post("/api/auth/logout")
    _login(client, "audit_ro", password=member_pw)
    assert client.get("/api/audit-logs").status_code == 403

    # Owner removes Full member -> audit log retains actor_username snapshot with actor_user_id=None
    client.post("/api/auth/logout")
    _login(client, "audit_owner", password=owner_pw)
    del_member = client.delete(f"/api/users/members/{full_id}")
    assert del_member.status_code == 200, del_member.text

    logs_resp = client.get("/api/audit-logs?limit=100")
    assert logs_resp.status_code == 200, logs_resp.text
    body = logs_resp.json()
    assert body["total"] == len(body["items"])
    assert body["total"] >= 8

    # Ensure NO secrets ever leaked into audit logs
    raw_text = logs_resp.text
    assert owner_pw not in raw_text
    assert member_pw not in raw_text
    assert smtp_pw not in raw_text
    assert raw_invite_token not in raw_text

    actions = [item["action"] for item in body["items"]]
    assert "auth.register" in actions
    assert "member.created" in actions
    assert "member.removed" in actions
    assert "invite.created" in actions
    assert "notifications.updated" in actions
    assert "debt.created" in actions

    # Deleted member's debt.created entry preserves actor_username snapshot
    debt_log = next(item for item in body["items"] if item["action"] == "debt.created")
    assert debt_log["actor_username"] == "audit_full"
    assert debt_log["actor_user_id"] is None

    # Prefix filter on action, entity_type filter, search filter, pagination
    debt_prefix = client.get("/api/audit-logs?action=debt.").json()
    assert debt_prefix["total"] == 1
    assert debt_prefix["items"][0]["action"] == "debt.created"

    by_entity = client.get("/api/audit-logs?entity_type=invite").json()
    assert by_entity["total"] == 1
    assert by_entity["items"][0]["action"] == "invite.created"

    by_search = client.get("/api/audit-logs?search=Household%20Visa").json()
    assert by_search["total"] == 1
    assert by_search["items"][0]["action"] == "debt.created"

    page = client.get("/api/audit-logs?limit=2&offset=1").json()
    assert len(page["items"]) == 2
    assert page["limit"] == 2
    assert page["offset"] == 1
    assert page["total"] == body["total"]

    # Tenant isolation: another owner sees zero audit logs from audit_owner
    client.post("/api/auth/logout")
    _register(client, "other_owner", "other_owner@example.com")
    other_logs = client.get("/api/audit-logs").json()
    assert all(item["actor_username"] == "other_owner" for item in other_logs["items"])


# ---------------------------------------------------------------------------
# Feature 2: In-App Notification Center (#5)
# ---------------------------------------------------------------------------


def test_in_app_notifications_without_smtp_and_member_access(
    client: TestClient,
    db_session: Session,
    test_db_engine: Any,
    test_settings: Settings,
) -> None:
    owner = _register(client, "inapp_owner", "inapp_owner@example.com")
    uid = owner["id"]

    # Create a Read Only member who MUST be able to view/refresh/read/dismiss in-app notifications
    ro_resp = client.post(
        "/api/users/members",
        json={
            "username": "inapp_ro",
            "email": "inapp_ro@example.com",
            "password": "StrongPass123!",
            "role": "read_only",
        },
    )
    assert ro_resp.status_code == 201, ro_resp.text

    # Seed checking account + upcoming debit + overdue debit (NO SMTP settings configured!)
    today = date.today()
    checking = AssetAccount(
        user_id=uid,
        name="Checking",
        account_type="checking",
        balance=Decimal("100.00"),
    )
    db_session.add(checking)
    db_session.flush()
    db_session.add_all(
        [
            ScheduledCashflow(
                user_id=uid,
                asset_account_id=checking.id,
                title="Upcoming Rent",
                flow_type="debit",
                amount=Decimal("250.00"),
                frequency="monthly",
                next_date=today.fromordinal(today.toordinal() + 1),
                is_active=True,
            ),
            ScheduledCashflow(
                user_id=uid,
                asset_account_id=checking.id,
                title="Overdue Utility",
                flow_type="debit",
                amount=Decimal("80.00"),
                frequency="monthly",
                next_date=today.fromordinal(today.toordinal() - 2),
                is_active=True,
            ),
        ]
    )
    db_session.commit()

    # Log in as Read Only member and refresh in-app notifications
    client.post("/api/auth/logout")
    _login(client, "inapp_ro")

    refreshed = client.post("/api/notifications/in-app/refresh")
    assert refreshed.status_code == 200, refreshed.text
    data = refreshed.json()
    assert data["total"] >= 3  # upcoming + missed + low_balance
    assert data["unread_count"] == data["total"]
    types_seen = {item["notification_type"] for item in data["items"]}
    assert {"upcoming", "missed", "low_balance"}.issubset(types_seen)

    # Mark first notification as read
    first_id = data["items"][0]["id"]
    mark_one = client.post(f"/api/notifications/in-app/{first_id}/read")
    assert mark_one.status_code == 200
    assert mark_one.json()["is_read"] is True
    assert mark_one.json()["read_at"] is not None

    # Refreshing again must NOT duplicate or reset is_read
    refreshed_again = client.post("/api/notifications/in-app/refresh").json()
    assert refreshed_again["total"] == data["total"]
    assert refreshed_again["unread_count"] == data["total"] - 1

    # Unread-only filter
    unread_only = client.get("/api/notifications/in-app?unread_only=true").json()
    assert len(unread_only["items"]) == data["total"] - 1
    assert all(not item["is_read"] for item in unread_only["items"])

    # Mark all as read
    read_all = client.post("/api/notifications/in-app/read-all")
    assert read_all.status_code == 200
    after_all = client.get("/api/notifications/in-app").json()
    assert after_all["unread_count"] == 0

    # Soft-dismiss one notification: hidden from list, marked dismissed+read, and NOT resurrected on refresh
    del_resp = client.delete(f"/api/notifications/in-app/{first_id}")
    assert del_resp.status_code == 200
    after_del = client.get("/api/notifications/in-app").json()
    assert after_del["total"] == data["total"] - 1
    assert after_del["unread_count"] == 0
    assert all(item["id"] != first_id for item in after_del["items"])

    db_session.expire_all()
    dismissed_row = db_session.get(InAppNotification, first_id)
    assert dismissed_row is not None
    assert dismissed_row.is_dismissed is True
    assert dismissed_row.is_read is True

    after_refresh_dismissed = client.post("/api/notifications/in-app/refresh").json()
    assert after_refresh_dismissed["total"] == data["total"] - 1
    assert after_refresh_dismissed["unread_count"] == 0
    assert all(item["id"] != first_id for item in after_refresh_dismissed["items"])

    # Scheduled background pass also syncs in-app notifications without SMTP
    db_session.query(InAppNotification).delete()
    db_session.commit()
    session_factory = sessionmaker(
        bind=test_db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    sent = asyncio.run(
        run_scheduled_notifications_pass(
            test_settings,
            now_utc=datetime(today.year, today.month, today.day, 15, 0, tzinfo=timezone.utc),
            session_factory=session_factory,
        )
    )
    assert sent == 0
    synced = client.get("/api/notifications/in-app").json()
    assert synced["total"] >= 3


# ---------------------------------------------------------------------------
# Feature 3: Historical Reports & Charts API (#8)
# ---------------------------------------------------------------------------


def test_historical_reports_walkback_accuracy_and_validation(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "hist_owner", "hist_owner@example.com")
    uid = owner["id"]

    # Create a Read Only member to confirm read-only access
    assert (
        client.post(
            "/api/users/members",
            json={
                "username": "hist_ro",
                "email": "hist_ro@example.com",
                "password": "StrongPass123!",
                "role": "read_only",
            },
        ).status_code
        == 201
    )

    # Seed assets covering checking, savings, investment, annuity, property
    db_session.add_all(
        [
            AssetAccount(user_id=uid, name="Checking", account_type="checking", balance=Decimal("3000.00")),
            AssetAccount(user_id=uid, name="Savings", account_type="savings", balance=Decimal("7000.00")),
            AssetAccount(user_id=uid, name="401k", account_type="investment", subtype="401k", balance=Decimal("40000.00")),
            AssetAccount(user_id=uid, name="Fixed Annuity", account_type="annuity", balance=Decimal("10000.00")),
            AssetAccount(user_id=uid, name="Home", account_type="property", subtype="primary_home", balance=Decimal("250000.00")),
        ]
    )

    # Active Credit Card: current balance = $1,000
    # - 2026-10: charge +$300, interest_charge +$50, fee +$25, payment -$200 (net +$175)
    # - 2026-11: payment -$400, adjustment -$50 (net -$450)
    # - 2026-12: payment -$250 (net -$250)
    # Walking backwards from $1,000:
    #   end 2026-12 = $1,000
    #   end 2026-11 = $1,000 - (-250) = $1,250
    #   end 2026-10 = $1,250 - (-450) = $1,700
    #   end 2026-09 = $1,700 - (+175) = $1,525
    card = DebtAccount(
        user_id=uid,
        name="Everyday Card",
        category="credit_card",
        balance=Decimal("1000.00"),
        apr=Decimal("18.000"),
        min_payment=Decimal("50.00"),
        due_day=15,
        is_active=True,
    )
    # Inactive paid-off Auto Loan: current balance = $0
    # - 2026-11: payment -$500 (paid off & deactivated)
    # Walking backwards: end 2026-12 = $0, end 2026-11 = $0, end 2026-10 = $500, end 2026-09 = $500
    paid_loan = DebtAccount(
        user_id=uid,
        name="Old Auto Loan",
        category="auto_loan",
        balance=Decimal("0.00"),
        apr=Decimal("5.000"),
        min_payment=Decimal("250.00"),
        due_day=10,
        is_active=False,
    )
    db_session.add_all([card, paid_loan])
    db_session.flush()

    db_session.add_all(
        [
            DebtPayment(
                debt_account_id=card.id,
                user_id=uid,
                entry_type="charge",
                amount=Decimal("300.00"),
                applied_balance_delta=Decimal("300.00"),
                payment_date=date(2026, 10, 5),
            ),
            DebtPayment(
                debt_account_id=card.id,
                user_id=uid,
                entry_type="interest_charge",
                amount=Decimal("50.00"),
                applied_balance_delta=Decimal("50.00"),
                payment_date=date(2026, 10, 12),
            ),
            DebtPayment(
                debt_account_id=card.id,
                user_id=uid,
                entry_type="fee",
                amount=Decimal("25.00"),
                applied_balance_delta=Decimal("25.00"),
                payment_date=date(2026, 10, 14),
            ),
            DebtPayment(
                debt_account_id=card.id,
                user_id=uid,
                entry_type="payment",
                amount=Decimal("200.00"),
                applied_balance_delta=Decimal("-200.00"),
                payment_date=date(2026, 10, 20),
            ),
            DebtPayment(
                debt_account_id=card.id,
                user_id=uid,
                entry_type="payment",
                amount=Decimal("400.00"),
                applied_balance_delta=Decimal("-400.00"),
                payment_date=date(2026, 11, 15),
            ),
            DebtPayment(
                debt_account_id=card.id,
                user_id=uid,
                entry_type="adjustment",
                amount=Decimal("-50.00"),
                applied_balance_delta=Decimal("-50.00"),
                payment_date=date(2026, 11, 18),
            ),
            DebtPayment(
                debt_account_id=card.id,
                user_id=uid,
                entry_type="payment",
                amount=Decimal("250.00"),
                applied_balance_delta=Decimal("-250.00"),
                payment_date=date(2026, 12, 10),
            ),
            DebtPayment(
                debt_account_id=paid_loan.id,
                user_id=uid,
                entry_type="payment",
                amount=Decimal("500.00"),
                applied_balance_delta=Decimal("-500.00"),
                payment_date=date(2026, 11, 20),
            ),
        ]
    )
    db_session.commit()

    # Read Only member can access historical reports
    client.post("/api/auth/logout")
    _login(client, "hist_ro")

    # Default range returns 6 calendar months
    default_resp = client.get("/api/analytics/reports/history")
    assert default_resp.status_code == 200, default_resp.text
    assert len(default_resp.json()["months"]) == 6

    # Exact range 2026-09 through 2026-12
    resp = client.get("/api/analytics/reports/history?from_month=2026-09&to_month=2026-12")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["from_month"] == "2026-09"
    assert data["to_month"] == "2026-12"

    by_month = {m["month"]: m for m in data["months"]}
    assert by_month["2026-09"]["ending_debt_balance"] == 2025.00  # 1525 + 500
    assert by_month["2026-10"]["ending_debt_balance"] == 2200.00  # 1700 + 500
    assert by_month["2026-10"]["payments"] == 200.00
    assert by_month["2026-10"]["charges"] == 300.00
    assert by_month["2026-10"]["interest"] == 50.00
    assert by_month["2026-10"]["fees"] == 25.00
    assert by_month["2026-10"]["net_balance_change"] == 175.00

    assert by_month["2026-11"]["ending_debt_balance"] == 1250.00  # 1250 + 0
    assert by_month["2026-11"]["payments"] == 900.00  # 400 + 500
    assert by_month["2026-11"]["adjustments"] == -50.00
    assert by_month["2026-11"]["net_balance_change"] == -950.00

    assert by_month["2026-12"]["ending_debt_balance"] == 1000.00  # 1000 + 0
    assert by_month["2026-12"]["payments"] == 250.00
    assert by_month["2026-12"]["net_balance_change"] == -250.00

    # Range totals
    assert data["total_payments"] == 1350.00
    assert data["total_charges"] == 300.00
    assert data["total_interest"] == 50.00
    assert data["total_fees"] == 25.00
    assert data["total_adjustments"] == -50.00

    # Current snapshot totals (investments include annuity!)
    assert data["current_liquid_assets"] == 10000.00
    assert data["current_investment_assets"] == 50000.00
    assert data["current_property_total"] == 250000.00
    assert data["current_total_assets"] == 310000.00
    assert data["current_total_debt"] == 1000.00
    assert data["current_net_worth"] == 309000.00

    # Historical window ending BEFORE latest payment (2026-10 to 2026-11 unwinds Dec payment!)
    earlier = client.get("/api/analytics/reports/history?from_month=2026-10&to_month=2026-11").json()
    earlier_by_month = {m["month"]: m for m in earlier["months"]}
    assert earlier_by_month["2026-11"]["ending_debt_balance"] == 1250.00
    assert earlier_by_month["2026-10"]["ending_debt_balance"] == 2200.00
    card_summary = next(d for d in earlier["debts"] if d["name"] == "Everyday Card")
    assert card_summary["starting_balance"] == 1525.00
    assert card_summary["ending_balance"] == 1250.00
    assert card_summary["current_balance"] == 1000.00

    # Validation checks -> 400
    assert client.get("/api/analytics/reports/history?from_month=bad").status_code == 400
    assert client.get("/api/analytics/reports/history?from_month=2026-12&to_month=2026-01").status_code == 400
    assert client.get("/api/analytics/reports/history?from_month=2020-01&to_month=2026-12").status_code == 400


# ---------------------------------------------------------------------------
# Feature 4: Weekly Summary Email (#7 partial)
# ---------------------------------------------------------------------------


def test_weekly_summary_settings_rendering_scheduler_and_dedupe(
    client: TestClient,
    db_session: Session,
    test_db_engine: Any,
    test_settings: Settings,
) -> None:
    user = _register(client, "weekly_owner", "weekly_owner@example.com")
    uid = user["id"]

    # Reject invalid weekly_summary_day
    bad = client.put("/api/notifications/settings", json=_smtp_payload(weekly_summary_day=7))
    assert bad.status_code == 422

    # Save valid weekly summary settings: enabled on Monday (day 0), digest_hour_utc=14
    saved = client.put(
        "/api/notifications/settings",
        json=_smtp_payload(
            enabled=True,
            digest_hour_utc=14,
            upcoming_enabled=False,
            low_balance_enabled=False,
            missed_items_enabled=False,
            weekly_summary_enabled=True,
            weekly_summary_day=0,
        ),
    )
    assert saved.status_code == 200, saved.text
    sdata = saved.json()
    assert sdata["weekly_summary_enabled"] is True
    assert sdata["weekly_summary_day"] == 0

    # Seed balances + upcoming item for summary content
    checking = AssetAccount(user_id=uid, name="Checking", account_type="checking", balance=Decimal("2500.00"))
    debt = DebtAccount(
        user_id=uid,
        name="Visa",
        category="credit_card",
        balance=Decimal("800.00"),
        apr=Decimal("19.990"),
        min_payment=Decimal("40.00"),
        due_day=20,
        is_active=True,
    )
    db_session.add_all([checking, debt])
    db_session.flush()
    db_session.add(
        ScheduledCashflow(
            user_id=uid,
            asset_account_id=checking.id,
            title="Internet Bill",
            flow_type="debit",
            amount=Decimal("75.00"),
            frequency="monthly",
            next_date=date(2026, 12, 16),
            is_active=True,
        )
    )
    db_session.commit()

    # Unit check on render_weekly_summary_email + ISO week dedupe key
    ref_monday = date(2026, 12, 14)  # Monday, ISO 2026-W51
    assert ref_monday.weekday() == 0
    assert compute_weekly_summary_dedupe_key(ref_monday) == "weekly_summary:2026-W51"

    subject, text_body, html_body = render_weekly_summary_email(
        username="weekly_owner",
        as_of_date=ref_monday,
        net_worth=Decimal("1700.00"),
        total_debt=Decimal("800.00"),
        liquid_assets=Decimal("2500.00"),
        total_assets=Decimal("2500.00"),
        upcoming_items=[],
        missed_items=[],
    )
    assert "Weekly Financial Summary" in subject
    assert "$1,700.00" in text_body
    assert "$2,500.00" in html_body
    assert "$800.00" in html_body

    session_factory = sessionmaker(
        bind=test_db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
        server = MagicMock()
        mock_smtp.return_value.__enter__.return_value = server

        # Wrong day (Sunday 2026-12-13, weekday=6) -> 0 sent
        sent_wrong_day = asyncio.run(
            run_scheduled_notifications_pass(
                test_settings,
                now_utc=datetime(2026, 12, 13, 15, 0, tzinfo=timezone.utc),
                session_factory=session_factory,
            )
        )
        assert sent_wrong_day == 0

        # Right day (Monday 2026-12-14) before digest_hour_utc (13:00 < 14:00) -> 0 sent
        sent_too_early = asyncio.run(
            run_scheduled_notifications_pass(
                test_settings,
                now_utc=datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc),
                session_factory=session_factory,
            )
        )
        assert sent_too_early == 0

        # Right day & hour (Monday 2026-12-14 14:00 UTC) -> 1 weekly summary sent!
        sent_now = asyncio.run(
            run_scheduled_notifications_pass(
                test_settings,
                now_utc=datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc),
                session_factory=session_factory,
            )
        )
        assert sent_now == 1
        assert server.send_message.call_count == 1

        # Second pass later same day/week -> deduplicated BEFORE loading/rendering weekly summary -> 0 sent!
        with patch(
            "app.services.notification_service.render_weekly_summary_email",
            side_effect=AssertionError("Should not render weekly summary when already sent"),
        ):
            sent_dup = asyncio.run(
                run_scheduled_notifications_pass(
                    test_settings,
                    now_utc=datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc),
                    session_factory=session_factory,
                )
            )
        assert sent_dup == 0
        assert server.send_message.call_count == 1

    # Verify DB log & weekly_summary in-app notification
    db_session.expire_all()
    log = db_session.scalar(
        select(EmailNotificationLog).where(
            EmailNotificationLog.user_id == uid,
            EmailNotificationLog.notification_type == "weekly_summary",
        )
    )
    assert log is not None
    assert log.dedupe_key == "weekly_summary:2026-W51"
    assert log.status == "sent"

    in_app_weekly = db_session.scalar(
        select(InAppNotification).where(
            InAppNotification.workspace_owner_id == uid,
            InAppNotification.notification_type == "weekly_summary",
        )
    )
    assert in_app_weekly is not None
    assert in_app_weekly.dedupe_key == "weekly_summary:2026-W51"

    # Backup export/restore preserves weekly_summary_enabled & weekly_summary_day
    exported = client.get("/api/users/export?format=json").json()
    assert exported["email_notification_settings"]["weekly_summary_enabled"] is True
    assert exported["email_notification_settings"]["weekly_summary_day"] == 0

    # Migration detector flags legacy notification tables missing weekly_summary support
    assert _table_needs_migration(
        "email_notification_settings",
        "digest_hour_utc >= 0 AND digest_hour_utc <= 23",
        {"enabled", "smtp_host", "digest_hour_utc"},
    ) is True
    assert _table_needs_migration(
        "email_notification_logs",
        "notification_type IN ('test', 'digest', 'upcoming', 'low_balance', 'missed')",
        {"user_id", "notification_type", "dedupe_key", "subject", "recipient", "status", "error_message", "sent_at"},
    ) is True
    assert _table_needs_migration(
        "in_app_notifications",
        "",
        {"workspace_owner_id", "notification_type", "dedupe_key", "title", "body", "severity", "is_read", "read_at", "created_at"},
    ) is True
