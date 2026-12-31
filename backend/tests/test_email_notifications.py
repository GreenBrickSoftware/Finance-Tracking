import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
import smtplib
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    DebtPayment,
    EmailNotificationLog,
    EmailNotificationSettings,
    ScheduledCashflow,
    User,
)
from app.services.crypto_service import (
    CredentialDecryptionError,
    decrypt_secret,
    encrypt_secret,
)
from app.services.email_service import (
    EmailDeliveryError,
    SmtpRelayConfig,
    send_email_sync,
)
from app.services.notification_service import run_scheduled_notifications_pass


def _register_and_login(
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


def _login(client: TestClient, username: str, password: str = "StrongPass123!") -> None:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text


def _valid_smtp_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "enabled": True,
        "smtp_host": "smtp.example.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "smtp_username": "mailer@example.com",
        "smtp_password": "SuperSecretSmtpPassword!99",
        "from_email": "alerts@example.com",
        "from_name": "Finance Alerts",
        "to_email": "",
        "upcoming_enabled": True,
        "upcoming_days": [1, 3, 7],
        "low_balance_enabled": True,
        "low_balance_days": [7, 14, 21, 30],
        "low_balance_threshold": 250.00,
        "missed_items_enabled": True,
        "digest_hour_utc": 13,
    }
    base.update(overrides)
    return base


def test_fernet_encryption_roundtrip_and_wrong_key() -> None:
    secret = "my-top-secret-smtp-app-password"
    key_a = "primary-secret-key-32-bytes-minimum-aaa"
    key_b = "different-secret-key-32-bytes-minimum-bbb"

    ciphertext = encrypt_secret(secret, key_a)
    assert secret not in ciphertext
    assert decrypt_secret(ciphertext, key_a) == secret

    with pytest.raises(CredentialDecryptionError):
        decrypt_secret(ciphertext, key_b)


def test_settings_encryption_redaction_preserve_on_blank_and_export(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    user = _register_and_login(client, "alice_smtp", "alice@example.com")

    # Initial GET returns defaults without creating a DB row
    initial = client.get("/api/notifications/settings")
    assert initial.status_code == 200
    init_data = initial.json()
    assert init_data["configured"] is False
    assert init_data["enabled"] is False
    assert init_data["has_smtp_password"] is False
    assert init_data["effective_to_email"] == "alice@example.com"
    assert init_data["upcoming_days"] == [1, 3, 7]
    assert init_data["low_balance_days"] == [7, 14, 21, 30]
    assert init_data["recent_logs"] == []

    # Save SMTP settings with password
    raw_password = "SuperSecretSmtpPassword!99"
    saved = client.put("/api/notifications/settings", json=_valid_smtp_payload(smtp_password=raw_password))
    assert saved.status_code == 200, saved.text
    saved_data = saved.json()
    assert saved_data["configured"] is True
    assert saved_data["has_smtp_password"] is True
    assert "smtp_password" not in saved_data
    assert "smtp_password_encrypted" not in saved_data
    assert raw_password not in saved.text

    # Verify password is encrypted at rest in SQLite
    db_row = db_session.scalar(
        select(EmailNotificationSettings).where(EmailNotificationSettings.user_id == user["id"])
    )
    assert db_row is not None
    assert db_row.smtp_password_encrypted is not None
    assert raw_password not in db_row.smtp_password_encrypted
    assert (
        decrypt_secret(
            db_row.smtp_password_encrypted,
            test_settings.SECRET_KEY,
            user_id=user["id"],
        )
        == raw_password
    )
    original_ciphertext = db_row.smtp_password_encrypted

    # Update settings with blank/omitted password -> preserves encrypted password
    updated = client.put(
        "/api/notifications/settings",
        json=_valid_smtp_payload(smtp_password="", smtp_port=465, smtp_security="ssl"),
    )
    assert updated.status_code == 200
    assert updated.json()["has_smtp_password"] is True
    assert updated.json()["smtp_port"] == 465
    db_session.expire_all()
    db_row = db_session.scalar(
        select(EmailNotificationSettings).where(EmailNotificationSettings.user_id == user["id"])
    )
    assert db_row is not None
    assert db_row.smtp_password_encrypted == original_ciphertext

    # Export JSON and CSV must NEVER contain raw password or ciphertext
    export_json = client.get("/api/users/export?format=json")
    assert export_json.status_code == 200
    assert raw_password not in export_json.text
    assert original_ciphertext not in export_json.text
    export_body = export_json.json()
    assert export_body["email_notification_settings"]["has_smtp_password"] is True
    assert "smtp_password_encrypted" not in export_body["email_notification_settings"]

    export_csv = client.get("/api/users/export?format=csv")
    assert export_csv.status_code == 200
    assert raw_password not in export_csv.text
    assert original_ciphertext not in export_csv.text

    # Explicitly clear password
    cleared = client.put(
        "/api/notifications/settings",
        json=_valid_smtp_payload(smtp_password=None, clear_smtp_password=True),
    )
    assert cleared.status_code == 200
    assert cleared.json()["has_smtp_password"] is False

    # DELETE resets configuration cleanly
    reset_resp = client.delete("/api/notifications/settings")
    assert reset_resp.status_code == 200
    after_reset = client.get("/api/notifications/settings")
    assert after_reset.status_code == 200
    assert after_reset.json()["configured"] is False
    assert after_reset.json()["has_smtp_password"] is False


def test_settings_validation_rejects_invalid_inputs_without_db_side_effects(
    client: TestClient,
    db_session: Session,
) -> None:
    _register_and_login(client, "val_user", "val@example.com")

    invalid_cases = [
        _valid_smtp_payload(smtp_port=0),
        _valid_smtp_payload(smtp_port=70000),
        _valid_smtp_payload(upcoming_days=[1, 5]),
        _valid_smtp_payload(low_balance_days=[7, 60]),
        _valid_smtp_payload(from_email="not-an-email"),
        _valid_smtp_payload(to_email="bad-recipient"),
        _valid_smtp_payload(enabled=True, smtp_host=""),
        _valid_smtp_payload(enabled=True, from_email=""),
        _valid_smtp_payload(low_balance_threshold=-10.0),
        _valid_smtp_payload(digest_hour_utc=24),
    ]
    for bad_payload in invalid_cases:
        resp = client.put("/api/notifications/settings", json=bad_payload)
        assert resp.status_code == 422, f"Expected 422 for {bad_payload}, got {resp.status_code}"

    assert db_session.scalar(select(func.count(EmailNotificationSettings.id))) == 0


def test_tenant_isolation_and_cascading_deletion(
    client: TestClient,
    db_session: Session,
) -> None:
    user_a = _register_and_login(client, "tenant_a", "a@example.com")
    assert (
        client.put(
            "/api/notifications/settings",
            json=_valid_smtp_payload(smtp_host="smtp.alpha.internal", from_email="alpha@example.com"),
        ).status_code
        == 200
    )
    with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
        mock_smtp.return_value.__enter__.return_value = MagicMock()
        test_a = client.post("/api/notifications/test", json={})
        assert test_a.status_code == 200
        assert test_a.json()["success"] is True

    client.post("/api/auth/logout")

    # User B sees only their own empty defaults and zero logs from User A
    user_b = _register_and_login(client, "tenant_b", "b@example.com")
    b_settings = client.get("/api/notifications/settings")
    assert b_settings.status_code == 200
    b_data = b_settings.json()
    assert b_data["configured"] is False
    assert b_data["smtp_host"] == ""
    assert b_data["recent_logs"] == []
    assert "alpha" not in b_settings.text

    assert (
        client.put(
            "/api/notifications/settings",
            json=_valid_smtp_payload(smtp_host="smtp.beta.internal", from_email="beta@example.com"),
        ).status_code
        == 200
    )

    # Deleting User A cascades User A's settings & logs while preserving User B's
    client.post("/api/auth/logout")
    _login(client, "tenant_a")
    assert client.delete("/api/users/me").status_code == 200

    db_session.expire_all()
    assert (
        db_session.scalar(
            select(func.count(EmailNotificationSettings.id)).where(
                EmailNotificationSettings.user_id == user_a["id"]
            )
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count(EmailNotificationLog.id)).where(
                EmailNotificationLog.user_id == user_a["id"]
            )
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count(EmailNotificationSettings.id)).where(
                EmailNotificationSettings.user_id == user_b["id"]
            )
        )
        == 1
    )


def test_smtp_delivery_modes_and_error_sanitization() -> None:
    secret_pw = "UltraSecretPass!42"

    # STARTTLS mode
    with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
        server = MagicMock()
        mock_smtp.return_value.__enter__.return_value = server
        send_email_sync(
            SmtpRelayConfig(
                host="smtp.example.com",
                port=587,
                security="starttls",
                username="user@example.com",
                password=secret_pw,
                from_email="alerts@example.com",
                timeout_seconds=12,
            ),
            to_email="dest@example.com",
            subject="Hello",
            text_body="Plain body",
            html_body="<p>HTML body</p>",
        )
        mock_smtp.assert_called_once_with("smtp.example.com", 587, timeout=12)
        assert server.starttls.called
        server.login.assert_called_once_with("user@example.com", secret_pw)
        assert server.send_message.called

    # SSL mode
    with patch("app.services.email_service.smtplib.SMTP_SSL") as mock_smtp_ssl:
        server = MagicMock()
        mock_smtp_ssl.return_value.__enter__.return_value = server
        send_email_sync(
            SmtpRelayConfig(
                host="smtp.ssl.example.com",
                port=465,
                security="ssl",
                username="user@example.com",
                password=secret_pw,
                from_email="alerts@example.com",
                timeout_seconds=10,
            ),
            to_email="dest@example.com",
            subject="SSL Hello",
            text_body="Plain",
            html_body="<p>HTML</p>",
        )
        assert mock_smtp_ssl.called
        server.login.assert_called_once_with("user@example.com", secret_pw)
        assert server.send_message.called

    # Auth failure must sanitize credentials
    with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
        server = MagicMock()
        server.login.side_effect = smtplib.SMTPAuthenticationError(
            535, f"5.7.8 Auth failed for {secret_pw}".encode("utf-8")
        )
        mock_smtp.return_value.__enter__.return_value = server
        with pytest.raises(EmailDeliveryError) as exc_info:
            send_email_sync(
                SmtpRelayConfig(
                    host="smtp.example.com",
                    port=587,
                    security="starttls",
                    username="user@example.com",
                    password=secret_pw,
                    from_email="alerts@example.com",
                ),
                to_email="dest@example.com",
                subject="Auth Test",
                text_body="Plain",
                html_body="<p>HTML</p>",
            )
        assert secret_pw not in str(exc_info.value)
        assert "authentication failed" in str(exc_info.value).lower()


def test_alert_evaluation_upcoming_low_balance_and_missed_items(
    client: TestClient,
    db_session: Session,
) -> None:
    user = _register_and_login(client, "alerts_user", "alerts_user@example.com")
    uid = user["id"]

    checking = AssetAccount(
        user_id=uid,
        name="Primary Checking",
        account_type="checking",
        balance=Decimal("400.00"),
    )
    savings = AssetAccount(
        user_id=uid,
        name="Emergency Savings",
        account_type="savings",
        balance=Decimal("200.00"),
    )
    db_session.add_all([checking, savings])
    db_session.flush()

    # Debt 1: Linked to scheduled transfer (must NOT be double-counted in forecast or upcoming)
    linked_card = DebtAccount(
        user_id=uid,
        name="Linked Visa",
        category="credit_card",
        balance=Decimal("1000.00"),
        apr=Decimal("19.990"),
        min_payment=Decimal("100.00"),
        due_day=12,
        is_active=True,
    )
    # Debt 2: Unlinked active debt due in 3 days (Dec 13)
    unlinked_upcoming_debt = DebtAccount(
        user_id=uid,
        name="Auto Loan",
        category="auto_loan",
        balance=Decimal("5000.00"),
        apr=Decimal("5.500"),
        min_payment=Decimal("300.00"),
        due_day=13,
        is_active=True,
    )
    # Debt 3: Unlinked active debt whose due day (Dec 5) already passed without payment -> missed!
    missed_debt = DebtAccount(
        user_id=uid,
        name="Store Card",
        category="credit_card",
        balance=Decimal("400.00"),
        apr=Decimal("24.000"),
        min_payment=Decimal("40.00"),
        due_day=5,
        is_active=True,
    )
    # Debt 4: Unlinked active debt whose due day (Dec 4) passed, WITH a payment logged -> NOT missed
    paid_debt = DebtAccount(
        user_id=uid,
        name="Student Loan",
        category="student_loan",
        balance=Decimal("8000.00"),
        apr=Decimal("4.500"),
        min_payment=Decimal("150.00"),
        due_day=4,
        is_active=True,
    )
    db_session.add_all([linked_card, unlinked_upcoming_debt, missed_debt, paid_debt])
    db_session.flush()

    db_session.add(
        DebtPayment(
            debt_account_id=paid_debt.id,
            user_id=uid,
            amount=Decimal("150.00"),
            payment_date=date(2026, 12, 3),
            note="Paid on time",
        )
    )

    # Scheduled Cashflows as of reference date 2026-12-10:
    # 1. Upcoming in 1 day (Dec 11): Rent/Utility debit $200
    cf_1d = ScheduledCashflow(
        user_id=uid,
        asset_account_id=checking.id,
        title="Electric Bill",
        flow_type="debit",
        amount=Decimal("200.00"),
        frequency="monthly",
        next_date=date(2026, 12, 11),
        is_active=True,
    )
    # 2. Upcoming in 2 days (Dec 12): Linked Visa transfer $100
    cf_linked = ScheduledCashflow(
        user_id=uid,
        asset_account_id=checking.id,
        linked_debt_id=linked_card.id,
        title="Linked Visa Payment",
        flow_type="transfer",
        amount=Decimal("100.00"),
        frequency="monthly",
        next_date=date(2026, 12, 12),
        is_active=True,
    )
    # 3. Upcoming in 15 days (Dec 25): Large insurance debit $450 (triggers low balance in 21d horizon!)
    cf_15d = ScheduledCashflow(
        user_id=uid,
        asset_account_id=checking.id,
        title="Insurance Renewal",
        flow_type="debit",
        amount=Decimal("450.00"),
        frequency="one_time",
        next_date=date(2026, 12, 25),
        is_active=True,
    )
    # 4. Missed/overdue scheduled cashflow (Dec 8) with NO ledger entry
    cf_missed = ScheduledCashflow(
        user_id=uid,
        asset_account_id=checking.id,
        title="Internet Bill",
        flow_type="debit",
        amount=Decimal("75.00"),
        frequency="monthly",
        next_date=date(2026, 12, 8),
        is_active=True,
    )
    # 5. Past scheduled cashflow (Dec 7) WITH a non-reversed ledger entry -> NOT missed
    cf_recorded = ScheduledCashflow(
        user_id=uid,
        asset_account_id=checking.id,
        title="Gym Membership",
        flow_type="debit",
        amount=Decimal("35.00"),
        frequency="monthly",
        next_date=date(2026, 12, 7),
        is_active=True,
    )
    db_session.add_all([cf_1d, cf_linked, cf_15d, cf_missed, cf_recorded])
    db_session.flush()

    db_session.add(
        CashflowLedger(
            user_id=uid,
            asset_account_id=checking.id,
            scheduled_id=cf_recorded.id,
            title="Gym Membership",
            flow_type="debit",
            amount=Decimal("35.00"),
            posted_date=date(2026, 12, 7),
            is_reversed=False,
        )
    )
    db_session.commit()

    # Configure notification rules (threshold $150, upcoming [1, 3, 7], low_balance [7, 14, 21, 30])
    assert (
        client.put(
            "/api/notifications/settings",
            json=_valid_smtp_payload(
                enabled=False,
                smtp_host="",
                from_email="",
                upcoming_days=[1, 3, 7],
                low_balance_days=[7, 14, 21, 30],
                low_balance_threshold=150.00,
                missed_items_enabled=True,
            ),
        ).status_code
        == 200
    )

    # Dry-run preview works without SMTP configured and creates zero log rows
    preview = client.post(
        "/api/notifications/run-now",
        json={"dry_run": True, "as_of_date": "2026-12-10"},
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["dry_run"] is True
    assert data["sent"] is False
    assert data["would_send"] is True
    assert data["notification_type"] == "digest"

    # Upcoming items: Electric Bill (1d), Linked Visa Payment (2d -> h3), Auto Loan (3d -> h3)
    # Linked Visa is NOT double-counted as a debt_due_date!
    upcoming_titles = [item["title"] for item in data["upcoming_items"]]
    assert upcoming_titles == [
        "Electric Bill",
        "Linked Visa Payment",
        "Auto Loan (Min Payment)",
    ]
    assert data["upcoming_items"][0]["horizon_days"] == 1
    assert data["upcoming_items"][1]["horizon_days"] == 3
    assert data["upcoming_items"][2]["horizon_days"] == 3

    # Low balance check:
    # Start liquid = $600 ($400 + $200).
    # Dec 11: -$200 (Electric) -> $400
    # Dec 12: -$100 (Linked Visa transfer; NOT double-counted!) -> $300
    # Dec 13: -$300 (Auto Loan min payment) -> $0.00 (< $150 threshold -> breaches in 7d window!)
    # Dec 25: -$450 (Insurance) -> -$450.00 (deeper breach in 21d window!)
    # Jan 4-8 (within 30d window ending Jan 9): -$150 Student Loan, -$40 Store Card, -$35 Gym, -$75 Internet -> -$750.00!
    assert len(data["low_balance_alerts"]) == 3
    assert data["low_balance_alerts"][0]["horizon_days"] == 7
    assert data["low_balance_alerts"][0]["first_breach_date"] == "2026-12-13"
    assert data["low_balance_alerts"][0]["lowest_balance"] == 0.0
    assert data["low_balance_alerts"][1]["horizon_days"] == 21
    assert data["low_balance_alerts"][1]["lowest_balance"] == -450.0
    assert data["low_balance_alerts"][1]["lowest_balance_date"] == "2026-12-25"
    assert data["low_balance_alerts"][2]["horizon_days"] == 30
    assert data["low_balance_alerts"][2]["lowest_balance"] == -750.0
    assert data["low_balance_alerts"][2]["lowest_balance_date"] == "2027-01-08"

    # Missed items: Internet Bill (scheduled, Dec 8) + Store Card (unlinked debt, Dec 5).
    # Gym Membership (recorded in ledger) & Student Loan (paid Dec 3) are NOT missed.
    missed_titles = [item["title"] for item in data["missed_items"]]
    assert missed_titles == ["Store Card (Min Payment)", "Internet Bill"]
    assert db_session.scalar(select(func.count(EmailNotificationLog.id))) == 0

    # Reversing the Gym Membership ledger entry causes it to be detected as missed
    gym_ledger = db_session.scalar(
        select(CashflowLedger).where(CashflowLedger.scheduled_id == cf_recorded.id)
    )
    assert gym_ledger is not None
    gym_ledger.is_reversed = True
    db_session.commit()
    after_reversal = client.post(
        "/api/notifications/run-now",
        json={"dry_run": True, "as_of_date": "2026-12-10"},
    ).json()
    assert [item["title"] for item in after_reversal["missed_items"]] == [
        "Store Card (Min Payment)",
        "Gym Membership",
        "Internet Bill",
    ]

    # Restrict upcoming_days to [1] -> only Electric Bill appears in upcoming
    assert (
        client.put(
            "/api/notifications/settings",
            json=_valid_smtp_payload(
                enabled=False,
                smtp_host="",
                from_email="",
                upcoming_days=[1],
                low_balance_days=[7],
                low_balance_threshold=0.00,
                missed_items_enabled=False,
            ),
        ).status_code
        == 200
    )
    narrow = client.post(
        "/api/notifications/run-now",
        json={"dry_run": True, "as_of_date": "2026-12-10"},
    ).json()
    assert [i["title"] for i in narrow["upcoming_items"]] == ["Electric Bill"]
    # Threshold 0.00: balance hits $0.00 on Dec 13 (not negative) -> zero low balance alerts in 7d window
    assert narrow["low_balance_alerts"] == []
    assert narrow["missed_items"] == []


def test_run_now_delivery_deduplication_and_test_endpoint(
    client: TestClient,
    db_session: Session,
) -> None:
    user = _register_and_login(client, "send_user", "send@example.com")
    uid = user["id"]

    checking = AssetAccount(
        user_id=uid,
        name="Checking",
        account_type="checking",
        balance=Decimal("1000.00"),
    )
    db_session.add(checking)
    db_session.flush()
    db_session.add(
        ScheduledCashflow(
            user_id=uid,
            asset_account_id=checking.id,
            title="Rent",
            flow_type="debit",
            amount=Decimal("900.00"),
            frequency="monthly",
            next_date=date(2026, 12, 11),
            is_active=True,
        )
    )
    db_session.commit()

    # Save valid SMTP config
    assert (
        client.put(
            "/api/notifications/settings",
            json=_valid_smtp_payload(
                low_balance_threshold=200.00,
                to_email="custom-dest@example.com",
            ),
        ).status_code
        == 200
    )

    # Test endpoint with unsaved override & failure handling
    with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
        server = MagicMock()
        server.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Bad credentials")
        mock_smtp.return_value.__enter__.return_value = server
        failed_test = client.post(
            "/api/notifications/test",
            json={"to_email": "override@example.com"},
        )
        assert failed_test.status_code == 200
        ft_data = failed_test.json()
        assert ft_data["success"] is False
        assert ft_data["recipient"] == "override@example.com"
        assert ft_data["log"]["status"] == "failed"

    # First run-now sends email and logs 'sent'
    with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
        server = MagicMock()
        mock_smtp.return_value.__enter__.return_value = server
        first_run = client.post(
            "/api/notifications/run-now",
            json={"dry_run": False, "as_of_date": "2026-12-10"},
        )
        assert first_run.status_code == 200, first_run.text
        r1 = first_run.json()
        assert r1["sent"] is True
        assert r1["skipped_as_duplicate"] is False
        assert r1["recipient"] == "custom-dest@example.com"
        assert r1["log"]["status"] == "sent"
        assert server.send_message.call_count == 1

        # Second identical run-now is deduplicated -> zero additional SMTP calls!
        second_run = client.post(
            "/api/notifications/run-now",
            json={"dry_run": False, "as_of_date": "2026-12-10"},
        )
        assert second_run.status_code == 200
        r2 = second_run.json()
        assert r2["sent"] is False
        assert r2["skipped_as_duplicate"] is True
        assert server.send_message.call_count == 1

    # Recent delivery logs appear on GET /api/notifications/settings (latest first)
    settings_after = client.get("/api/notifications/settings").json()
    assert len(settings_after["recent_logs"]) == 2
    assert settings_after["recent_logs"][0]["status"] == "sent"
    assert settings_after["recent_logs"][1]["status"] == "failed"
    assert settings_after["last_error"] is None
    assert settings_after["last_sent_at"] is not None


def test_scheduled_background_pass_respects_digest_hour_and_daily_dedupe(
    client: TestClient,
    test_db_engine: Any,
    db_session: Session,
    test_settings: Settings,
) -> None:
    user = _register_and_login(client, "sched_user", "sched@example.com")
    uid = user["id"]

    checking = AssetAccount(
        user_id=uid,
        name="Checking",
        account_type="checking",
        balance=Decimal("500.00"),
    )
    db_session.add(checking)
    db_session.flush()
    db_session.add(
        ScheduledCashflow(
            user_id=uid,
            asset_account_id=checking.id,
            title="Phone Bill",
            flow_type="debit",
            amount=Decimal("60.00"),
            frequency="monthly",
            next_date=date(2026, 12, 11),
            is_active=True,
        )
    )
    db_session.commit()

    assert (
        client.put(
            "/api/notifications/settings",
            json=_valid_smtp_payload(enabled=True, digest_hour_utc=14),
        ).status_code
        == 200
    )

    session_factory = sessionmaker(
        bind=test_db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
        server = MagicMock()
        mock_smtp.return_value.__enter__.return_value = server

        # Before digest_hour_utc (13:00 < 14:00) -> 0 sent
        sent_before = asyncio.run(
            run_scheduled_notifications_pass(
                test_settings,
                now_utc=datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc),
                session_factory=session_factory,
            )
        )
        assert sent_before == 0

        # At digest_hour_utc (14:00) -> 1 sent
        sent_at_hour = asyncio.run(
            run_scheduled_notifications_pass(
                test_settings,
                now_utc=datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc),
                session_factory=session_factory,
            )
        )
        assert sent_at_hour == 1

        # Later same day (15:00) -> already evaluated today -> 0 sent
        sent_later = asyncio.run(
            run_scheduled_notifications_pass(
                test_settings,
                now_utc=datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc),
                session_factory=session_factory,
            )
        )
        assert sent_later == 0
        assert server.send_message.call_count == 1
