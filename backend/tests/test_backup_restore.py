import csv
from datetime import date
from decimal import Decimal
import io
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    DebtPayment,
    EmailNotificationSettings,
    PayoffPlan,
    ScheduledCashflow,
    User,
)
from app.services import backup_service


def _register_and_login(
    client: TestClient,
    username: str,
    email: str,
    password: str = "StrongPassword123!",
) -> dict[str, Any]:
    reg = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    assert reg.status_code == 201, reg.text
    return reg.json()


def _login(client: TestClient, username: str, password: str = "StrongPassword123!") -> None:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text


def _seed_rich_account_via_api(client: TestClient, prefix: str) -> dict[str, Any]:
    """Populate all user-owned financial tables through the public API."""
    checking = client.post(
        "/api/assets",
        json={"name": f"{prefix} Checking", "account_type": "checking", "balance": 5000.00},
    ).json()
    savings = client.post(
        "/api/assets",
        json={"name": f"{prefix} Savings", "account_type": "savings", "balance": 2000.00},
    ).json()
    ira = client.post(
        "/api/assets",
        json={
            "name": f"{prefix} Roth IRA",
            "account_type": "investment",
            "subtype": "roth_ira",
            "balance": 15000.00,
        },
    ).json()
    home = client.post(
        "/api/assets",
        json={
            "name": f"{prefix} Home",
            "account_type": "property",
            "subtype": "primary_home",
            "balance": 420000.00,
        },
    ).json()

    card = client.post(
        "/api/debts",
        json={
            "name": f"{prefix} Sapphire Visa",
            "category": "credit_card",
            "balance": 3200.50,
            "apr": 22.99,
            "min_payment": 95.00,
            "due_day": 15,
            "credit_limit": 10000.00,
        },
    ).json()
    mortgage = client.post(
        "/api/debts",
        json={
            "name": f"{prefix} Primary Mortgage",
            "category": "mortgage",
            "balance": 295000.00,
            "apr": 6.125,
            "min_payment": 1850.00,
            "due_day": 1,
        },
    ).json()

    # Manual debt payment
    manual_payment = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 200.50,
            "payment_date": "2026-11-10",
            "note": f"{prefix} manual extra payment",
        },
    ).json()

    # Save active payoff plan
    payoff_plan = client.put(
        "/api/analytics/payoff-plan",
        json={
            "strategy": "avalanche",
            "extra_monthly_payment": 250.00,
            "plan_start_date": "2026-11-01",
        },
    ).json()

    # Scheduled cashflows: deposit, debit linked to debt, asset->asset transfer, asset->debt transfer
    sched_paycheck = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": f"{prefix} Paycheck",
            "flow_type": "deposit",
            "amount": 3500.00,
            "frequency": "bi_weekly",
            "next_date": "2026-12-01",
        },
    ).json()
    sched_savings_xfer = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": f"{prefix} Savings Transfer",
            "flow_type": "transfer",
            "amount": 500.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    ).json()
    sched_mortgage_xfer = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": mortgage["id"],
            "title": f"{prefix} Mortgage Autopay",
            "flow_type": "transfer",
            "amount": 1850.00,
            "frequency": "monthly",
            "next_date": "2026-12-01",
        },
    ).json()

    # Execute scheduled cashflows to create ledger entries & linked payment
    exec_paycheck = client.post(
        f"/api/cashflows/{sched_paycheck['id']}/execute",
        json={"posted_date": "2026-11-15"},
    ).json()
    exec_savings = client.post(
        f"/api/cashflows/{sched_savings_xfer['id']}/execute",
        json={"posted_date": "2026-11-16"},
    ).json()
    exec_mortgage = client.post(
        f"/api/cashflows/{sched_mortgage_xfer['id']}/execute",
        json={"posted_date": "2026-11-17"},
    ).json()

    # Post an extra debit and reverse it to produce is_reversed + reversed_entry_id pair
    extra_debit = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "title": f"{prefix} Duplicate Utility Bill",
            "flow_type": "debit",
            "amount": 125.00,
            "posted_date": "2026-11-18",
        },
    ).json()
    reversed_pair = client.post(
        f"/api/cashflows/ledger/{extra_debit['id']}/reverse",
        json={"posted_date": "2026-11-19"},
    ).json()

    # Configure email notification settings with encrypted SMTP password
    email_settings = client.put(
        "/api/notifications/settings",
        json={
            "enabled": True,
            "smtp_host": f"smtp.{prefix.lower()}.example.com",
            "smtp_port": 587,
            "smtp_security": "starttls",
            "smtp_username": f"{prefix.lower()}_relay",
            "smtp_password": f"{prefix}-SuperSecretSmtpPass!",
            "from_email": f"alerts@{prefix.lower()}.example.com",
            "from_name": f"{prefix} Finance Alerts",
            "to_email": f"dest@{prefix.lower()}.example.com",
            "upcoming_enabled": True,
            "upcoming_days": [1, 7],
            "low_balance_enabled": True,
            "low_balance_days": [7, 30],
            "low_balance_threshold": 500.00,
            "missed_items_enabled": False,
            "digest_hour_utc": 14,
        },
    ).json()

    return {
        "assets": [checking, savings, ira, home],
        "debts": [card, mortgage],
        "manual_payment": manual_payment,
        "payoff_plan": payoff_plan,
        "schedules": [sched_paycheck, sched_savings_xfer, sched_mortgage_xfer],
        "executed": [exec_paycheck, exec_savings, exec_mortgage],
        "reversed_pair": reversed_pair,
        "email_settings": email_settings,
    }


def test_full_export_mutate_restore_roundtrip(client: TestClient, db_session: Session) -> None:
    user = _register_and_login(client, "roundtrip_user", "roundtrip@example.com")
    _seed_rich_account_via_api(client, "Alpha")

    pre_dashboard = client.get("/api/analytics/dashboard").json()
    pre_plan = client.get("/api/analytics/payoff-plan").json()
    assert pre_plan is not None

    # Capture original encrypted SMTP password & user password hash
    db_session.expire_all()
    orig_user_row = db_session.get(User, user["id"])
    assert orig_user_row is not None
    orig_password_hash = orig_user_row.password_hash

    orig_email_row = db_session.scalar(
        select(EmailNotificationSettings).where(EmailNotificationSettings.user_id == user["id"])
    )
    assert orig_email_row is not None
    assert orig_email_row.smtp_password_encrypted is not None
    orig_smtp_encrypted = orig_email_row.smtp_password_encrypted

    # 1. Export full JSON backup and inspect lossless metadata & redaction
    export_resp = client.get("/api/users/export?format=json")
    assert export_resp.status_code == 200
    backup = export_resp.json()

    assert backup["schema_version"] == 1
    assert backup["exported_at"]
    assert backup["user"]["username"] == "roundtrip_user"
    assert len(backup["asset_accounts"]) == 4
    assert len(backup["debt_accounts"]) == 2
    assert len(backup["debt_payments"]) == 2  # manual payment + mortgage autopay linked payment
    assert len(backup["payoff_plans"]) == 1
    assert len(backup["scheduled_cashflows"]) == 3
    assert len(backup["cashflow_ledger"]) == 5  # 3 executed + 1 reversed + 1 reversal
    assert backup["email_notification_settings"] is not None
    assert backup["email_notification_settings"]["has_smtp_password"] is True
    assert "smtp_password_encrypted" not in backup["email_notification_settings"]

    # 2. Wipe & mutate the account heavily (keep matching SMTP host/username so password preservation is tested)
    client.delete("/api/analytics/payoff-plan")
    for debt in client.get("/api/debts?include_inactive=true").json():
        client.delete(f"/api/debts/{debt['id']}")
    for asset in client.get("/api/assets").json():
        client.delete(f"/api/assets/{asset['id']}")

    bogus_asset = client.post(
        "/api/assets",
        json={"name": "Temporary Bogus Checking", "account_type": "checking", "balance": 99.00},
    ).json()
    assert len(client.get("/api/assets").json()) == 1
    assert len(client.get("/api/debts?include_inactive=true").json()) == 0
    assert client.get("/api/analytics/payoff-plan").json() is None

    # 3. Dry-run preview must validate cleanly and make ZERO DB mutations
    preview_resp = client.post(
        "/api/users/me/restore",
        json={"backup": backup, "dry_run": True, "confirm": False},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["dry_run"] is True
    assert preview["restored"] is False
    assert preview["valid"] is True
    assert preview["errors"] == []
    assert preview["schema_version"] == 1
    assert preview["source_username"] == "roundtrip_user"
    assert preview["counts"] == {
        "asset_accounts": 4,
        "debt_accounts": 2,
        "debt_payments": 2,
        "scheduled_debt_charges": 0,
        "scheduled_cashflows": 3,
        "cashflow_ledger": 5,
        "payoff_plans": 1,
        "email_notification_settings": 1,
    }
    assert preview["existing_counts"]["asset_accounts"] == 1
    assert preview["existing_counts"]["debt_accounts"] == 0
    # Verify DB untouched after dry_run
    assets_after_preview = client.get("/api/assets").json()
    assert len(assets_after_preview) == 1
    assert assets_after_preview[0]["id"] == bogus_asset["id"]

    # 4. Refusal when dry_run=False and confirm=False (400 with zero side effects)
    unconfirmed = client.post(
        "/api/users/me/restore",
        json={"backup": backup, "dry_run": False, "confirm": False},
    )
    assert unconfirmed.status_code == 400
    assert len(client.get("/api/assets").json()) == 1
    assert client.get("/api/assets").json()[0]["name"] == "Temporary Bogus Checking"

    # 5. Execute actual restore (dry_run=False, confirm=True)
    restore_resp = client.post(
        "/api/users/me/restore",
        json={"backup": backup, "dry_run": False, "confirm": True},
    )
    assert restore_resp.status_code == 200, restore_resp.text
    restored = restore_resp.json()
    assert restored["dry_run"] is False
    assert restored["restored"] is True
    assert restored["valid"] is True
    assert restored["counts"] == preview["counts"]

    # 6. Verify exact data & FK fidelity across EVERY table
    post_dashboard = client.get("/api/analytics/dashboard").json()
    assert post_dashboard == pre_dashboard

    restored_assets = {a["name"]: a for a in client.get("/api/assets").json()}
    assert set(restored_assets.keys()) == {
        "Alpha Checking",
        "Alpha Savings",
        "Alpha Roth IRA",
        "Alpha Home",
    }
    assert restored_assets["Alpha Roth IRA"]["subtype"] == "roth_ira"
    assert restored_assets["Alpha Home"]["account_type"] == "property"
    assert restored_assets["Alpha Home"]["subtype"] == "primary_home"

    restored_debts = {d["name"]: d for d in client.get("/api/debts?include_inactive=true").json()}
    assert set(restored_debts.keys()) == {"Alpha Sapphire Visa", "Alpha Primary Mortgage"}
    assert restored_debts["Alpha Primary Mortgage"]["category"] == "mortgage"
    assert restored_debts["Alpha Sapphire Visa"]["credit_limit"] == 10000.00

    # Verify debt payments remapped to new debt IDs
    card_payments = client.get(f"/api/debts/{restored_debts['Alpha Sapphire Visa']['id']}/payments").json()
    assert len(card_payments) == 1
    assert card_payments[0]["amount"] == 200.50
    assert card_payments[0]["note"] == "Alpha manual extra payment"

    mortgage_payments = client.get(
        f"/api/debts/{restored_debts['Alpha Primary Mortgage']['id']}/payments"
    ).json()
    assert len(mortgage_payments) == 1
    assert mortgage_payments[0]["amount"] == 1850.00

    # Verify scheduled cashflows remapped FKs accurately
    restored_schedules = {s["title"]: s for s in client.get("/api/cashflows?include_inactive=true").json()}
    assert (
        restored_schedules["Alpha Savings Transfer"]["asset_account_id"]
        == restored_assets["Alpha Checking"]["id"]
    )
    assert (
        restored_schedules["Alpha Savings Transfer"]["to_asset_account_id"]
        == restored_assets["Alpha Savings"]["id"]
    )
    assert (
        restored_schedules["Alpha Mortgage Autopay"]["linked_debt_id"]
        == restored_debts["Alpha Primary Mortgage"]["id"]
    )

    # Verify ledger entries remapped ALL FKs (asset, to_asset, debt, payment, schedule, reversed_entry_id)
    restored_ledger = client.get("/api/cashflows/ledger?limit=50").json()
    assert len(restored_ledger) == 5
    ledger_by_title = {e["title"]: e for e in restored_ledger}

    mort_ledger = ledger_by_title["Alpha Mortgage Autopay"]
    assert mort_ledger["asset_account_id"] == restored_assets["Alpha Checking"]["id"]
    assert mort_ledger["linked_debt_id"] == restored_debts["Alpha Primary Mortgage"]["id"]
    assert mort_ledger["linked_payment_id"] == mortgage_payments[0]["id"]
    assert mort_ledger["scheduled_id"] == restored_schedules["Alpha Mortgage Autopay"]["id"]

    orig_rev = ledger_by_title["Alpha Duplicate Utility Bill"]
    comp_rev = next(e for e in restored_ledger if e["reversed_entry_id"] is not None)
    assert orig_rev["is_reversed"] is True
    assert orig_rev["reversed_entry_id"] is None
    assert comp_rev["is_reversed"] is False
    assert comp_rev["reversed_entry_id"] == orig_rev["id"]

    # Verify payoff plan restored with remapped debt_account_id in payoff_order
    post_plan = client.get("/api/analytics/payoff-plan").json()
    assert post_plan is not None
    assert post_plan["strategy"] == pre_plan["strategy"]
    assert post_plan["extra_monthly_payment"] == pre_plan["extra_monthly_payment"]
    assert post_plan["baseline_total_debt"] == pre_plan["baseline_total_debt"]
    assert len(post_plan["monthly_schedule"]) == len(pre_plan["monthly_schedule"])
    plan_debt_ids = {step["debt_account_id"] for step in post_plan["payoff_order"]}
    assert plan_debt_ids == {d["id"] for d in restored_debts.values()}
    assert client.get("/api/analytics/payoff-plan/comparison").status_code == 200

    # Verify email settings restored AND encrypted SMTP password preserved
    restored_email_api = client.get("/api/notifications/settings").json()
    assert restored_email_api["enabled"] is True
    assert restored_email_api["smtp_host"] == "smtp.alpha.example.com"
    assert restored_email_api["has_smtp_password"] is True
    assert restored_email_api["upcoming_days"] == [1, 7]
    assert restored_email_api["low_balance_days"] == [7, 30]
    assert restored_email_api["low_balance_threshold"] == 500.00
    assert restored_email_api["digest_hour_utc"] == 14

    db_session.expire_all()
    restored_email_row = db_session.scalar(
        select(EmailNotificationSettings).where(EmailNotificationSettings.user_id == user["id"])
    )
    assert restored_email_row is not None
    assert restored_email_row.smtp_password_encrypted == orig_smtp_encrypted

    # Verify user password hash untouched and login still works
    post_user_row = db_session.get(User, user["id"])
    assert post_user_row is not None
    assert post_user_row.password_hash == orig_password_hash
    assert db_session.execute(text("PRAGMA foreign_key_check;")).fetchall() == []

    client.post("/api/auth/logout")
    _login(client, "roundtrip_user")


def test_backwards_compatibility_with_legacy_and_partial_json_backups(
    client: TestClient,
) -> None:
    _register_and_login(client, "legacy_restore_user", "legacy_restore@example.com")

    # Pre-configure email notification settings so we verify omission preserves them
    client.put(
        "/api/notifications/settings",
        json={
            "enabled": False,
            "smtp_host": "smtp.existing.example.com",
            "smtp_port": 587,
            "smtp_security": "starttls",
            "smtp_username": "existing_user",
            "from_email": "existing@example.com",
            "from_name": "Existing",
            "to_email": "",
            "upcoming_enabled": True,
            "upcoming_days": [1, 3, 7],
            "low_balance_enabled": True,
            "low_balance_days": [7, 14, 21, 30],
            "low_balance_threshold": 250.00,
            "missed_items_enabled": True,
            "digest_hour_utc": 13,
        },
    )

    # Legacy JSON export omitting schema_version, user, exported_at, payoff_plans,
    # email_notification_settings, to_asset_account_id, linked_payment_id,
    # is_reversed, reversed_entry_id, updated_at, created_at
    legacy_backup = {
        "asset_accounts": [
            {
                "id": 100,
                "name": "Legacy Checking",
                "account_type": "checking",
                "balance": 1850.25,
            }
        ],
        "debt_accounts": [
            {
                "id": 200,
                "name": "Legacy Auto Loan",
                "category": "auto_loan",
                "balance": 9500.00,
                "apr": 5.49,
                "min_payment": 280.00,
                "due_day": 12,
            }
        ],
        "debt_payments": [
            {
                "id": 300,
                "debt_account_id": 200,
                "amount": 280.00,
                "payment_date": "2026-01-12",
            }
        ],
        "scheduled_cashflows": [
            {
                "id": 400,
                "asset_account_id": 100,
                "linked_debt_id": 200,
                "title": "Auto Loan Bill",
                "flow_type": "debit",
                "amount": 280.00,
                "frequency": "monthly",
                "next_date": "2026-02-12",
            }
        ],
        "cashflow_ledger": [
            {
                "id": 500,
                "asset_account_id": 100,
                "scheduled_id": 400,
                "title": "January Paycheck",
                "flow_type": "deposit",
                "amount": 2400.00,
                "posted_date": "2026-01-01",
            }
        ],
    }

    preview_resp = client.post(
        "/api/users/me/restore",
        json={"backup": legacy_backup, "dry_run": True},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["valid"] is True
    assert preview["schema_version"] is None
    assert any("schema_version" in w for w in preview["warnings"])
    assert any("email_notification_settings" in w for w in preview["warnings"])

    restore_resp = client.post(
        "/api/users/me/restore",
        json={"backup": legacy_backup, "dry_run": False, "confirm": True},
    )
    assert restore_resp.status_code == 200, restore_resp.text

    assets = client.get("/api/assets").json()
    assert len(assets) == 1
    assert assets[0]["name"] == "Legacy Checking"
    assert assets[0]["subtype"] is None

    ledger = client.get("/api/cashflows/ledger").json()
    assert len(ledger) == 1
    assert ledger[0]["is_reversed"] is False
    assert ledger[0]["reversed_entry_id"] is None
    assert ledger[0]["linked_payment_id"] is None

    # Existing email settings preserved because key was absent from legacy backup
    email_after = client.get("/api/notifications/settings").json()
    assert email_after["configured"] is True
    assert email_after["smtp_host"] == "smtp.existing.example.com"

    # Explicit null email_notification_settings clears configured email settings
    explicit_null_backup = {**legacy_backup, "schema_version": 1, "email_notification_settings": None}
    clear_resp = client.post(
        "/api/users/me/restore",
        json={"backup": explicit_null_backup, "dry_run": False, "confirm": True},
    )
    assert clear_resp.status_code == 200
    assert client.get("/api/notifications/settings").json()["configured"] is False


def test_cross_tenant_restore_remaps_ids_and_isolates_users(
    client: TestClient,
    db_session: Session,
) -> None:
    user_a = _register_and_login(client, "tenant_a", "a@example.com", "PasswordA123!")
    _seed_rich_account_via_api(client, "TenantA")
    export_a = client.get("/api/users/export?format=json").json()
    a_dashboard_before = client.get("/api/analytics/dashboard").json()
    client.post("/api/auth/logout")

    user_b = _register_and_login(client, "tenant_b", "b@example.com", "PasswordB456!")
    _seed_rich_account_via_api(client, "TenantB")
    db_session.expire_all()
    user_b_row = db_session.get(User, user_b["id"])
    assert user_b_row is not None
    user_b_password_hash = user_b_row.password_hash

    # Restore User A's export into User B's account
    restore_b = client.post(
        "/api/users/me/restore",
        json={"backup": export_a, "dry_run": False, "confirm": True},
    )
    assert restore_b.status_code == 200, restore_b.text
    restore_body = restore_b.json()
    assert restore_body["restored"] is True
    # Different SMTP host -> warning emitted and User B's SMTP password NOT copied to User A's host
    assert any("SMTP password is redacted" in w for w in restore_body["warnings"])

    b_email_settings = client.get("/api/notifications/settings").json()
    assert b_email_settings["smtp_host"] == "smtp.tenanta.example.com"
    assert b_email_settings["has_smtp_password"] is False

    # User B now sees TenantA's data with brand-new IDs scoped to user_b
    b_assets = client.get("/api/assets").json()
    assert {a["name"] for a in b_assets} == {
        "TenantA Checking",
        "TenantA Savings",
        "TenantA Roth IRA",
        "TenantA Home",
    }
    assert all(a["user_id"] == user_b["id"] for a in b_assets)
    a_asset_ids = {a["id"] for a in export_a["asset_accounts"]}
    b_asset_ids = {a["id"] for a in b_assets}
    assert a_asset_ids.isdisjoint(b_asset_ids)

    # User B's profile & login password unchanged
    db_session.expire_all()
    user_b_after = db_session.get(User, user_b["id"])
    assert user_b_after is not None
    assert user_b_after.username == "tenant_b"
    assert user_b_after.email == "b@example.com"
    assert user_b_after.password_hash == user_b_password_hash
    assert db_session.execute(text("PRAGMA foreign_key_check;")).fetchall() == []

    # Log back into User A and verify User A's records are 100% untouched
    client.post("/api/auth/logout")
    _login(client, "tenant_a", "PasswordA123!")
    assert client.get("/api/analytics/dashboard").json() == a_dashboard_before
    assert client.get("/api/notifications/settings").json()["has_smtp_password"] is True
    assert db_session.scalar(select(func.count(AssetAccount.id)).where(AssetAccount.user_id == user_a["id"])) == 4
    assert db_session.scalar(select(func.count(DebtAccount.id)).where(DebtAccount.user_id == user_a["id"])) == 2


def test_validation_failures_and_atomic_rollback_preserve_existing_data(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Unauthenticated restore rejected with 401
    assert (
        client.post(
            "/api/users/me/restore",
            json={"backup": {"schema_version": 1}, "dry_run": True},
        ).status_code
        == 401
    )

    user = _register_and_login(client, "atomic_user", "atomic@example.com")
    _seed_rich_account_via_api(client, "KeepMe")
    valid_backup = client.get("/api/users/export?format=json").json()
    baseline_dashboard = client.get("/api/analytics/dashboard").json()

    # 1. Unrecognized JSON file (e.g., empty object or random config JSON)
    for unrelated in ({}, {"name": "package.json", "version": "1.0.0"}):
        dry = client.post("/api/users/me/restore", json={"backup": unrelated, "dry_run": True})
        assert dry.status_code == 200
        assert dry.json()["valid"] is False
        assert dry.json()["errors"]

        real = client.post(
            "/api/users/me/restore",
            json={"backup": unrelated, "dry_run": False, "confirm": True},
        )
        assert real.status_code == 422

    # 2. Unsupported schema_version (integer > 1 or bool)
    for bad_ver in (2, 0, True, "1"):
        bad = {**valid_backup, "schema_version": bad_ver}
        dry = client.post("/api/users/me/restore", json={"backup": bad, "dry_run": True})
        assert dry.status_code == 200
        assert dry.json()["valid"] is False
        assert any("schema_version" in err for err in dry.json()["errors"])

        real = client.post(
            "/api/users/me/restore",
            json={"backup": bad, "dry_run": False, "confirm": True},
        )
        assert real.status_code == 422

    # 3. Invalid enum, bad FK references, duplicate IDs, and multiple payoff plans
    broken_backup = {
        "schema_version": 1,
        "asset_accounts": [
            {"id": 1, "name": "Checking", "account_type": "checking", "balance": 1000.0},
            {"id": 1, "name": "Duplicate ID", "account_type": "savings", "balance": 500.0},
        ],
        "debt_accounts": [
            {
                "id": 10,
                "name": "Bad Category Debt",
                "category": "payday_loan",
                "balance": 500.0,
                "apr": 10.0,
                "min_payment": 25.0,
                "due_day": 10,
            }
        ],
        "debt_payments": [
            {"id": 20, "debt_account_id": 999, "amount": 50.0, "payment_date": "2026-11-01"}
        ],
        "scheduled_cashflows": [
            {
                "id": 30,
                "asset_account_id": 888,
                "to_asset_account_id": 777,
                "linked_debt_id": 666,
                "title": "Broken Schedule",
                "flow_type": "transfer",
                "amount": 100.0,
                "frequency": "monthly",
                "next_date": "2026-12-01",
            }
        ],
        "cashflow_ledger": [
            {
                "id": 40,
                "asset_account_id": 1,
                "linked_payment_id": 555,
                "scheduled_id": 444,
                "title": "Broken Ledger",
                "flow_type": "debit",
                "amount": 50.0,
                "posted_date": "2026-11-01",
                "is_reversed": False,
                "reversed_entry_id": 40,
            }
        ],
        "payoff_plans": [
            {
                "strategy": "avalanche",
                "plan_start_date": "2026-11-01",
            },
            {
                "strategy": "snowball",
                "plan_start_date": "2026-11-01",
            },
        ],
    }

    dry_broken = client.post(
        "/api/users/me/restore",
        json={"backup": broken_backup, "dry_run": True},
    )
    assert dry_broken.status_code == 200
    body = dry_broken.json()
    assert body["valid"] is False
    error_blob = "\n".join(body["errors"])
    assert "duplicate id 1" in error_blob
    assert "debt_accounts[0].category" in error_blob
    assert "debt_payments[0].debt_account_id" in error_blob
    assert "cashflow_ledger[0].linked_payment_id" in error_blob
    assert "cashflow_ledger[0].scheduled_id" in error_blob
    assert "reversed_entry_id: cannot reference itself" in error_blob
    assert "multiple payoff plans" in error_blob

    exec_broken = client.post(
        "/api/users/me/restore",
        json={"backup": broken_backup, "dry_run": False, "confirm": True},
    )
    assert exec_broken.status_code == 422

    # Verify existing user data is 100% untouched after all rejected attempts
    assert client.get("/api/analytics/dashboard").json() == baseline_dashboard

    # 4. Simulate a mid-transaction crash after deletes & partial inserts to prove atomic rollback
    def _boom(**kwargs: Any) -> str:
        raise RuntimeError("Simulated mid-restore failure")

    monkeypatch.setattr(backup_service, "serialize_plan_snapshot_fields", _boom)

    with pytest.raises(RuntimeError, match="Simulated mid-restore failure"):
        client.post(
            "/api/users/me/restore",
            json={"backup": valid_backup, "dry_run": False, "confirm": True},
        )

    # Every single pre-existing row must still exist untouched after rollback!
    assert client.get("/api/analytics/dashboard").json() == baseline_dashboard
    db_session.expire_all()
    assert db_session.scalar(select(func.count(AssetAccount.id)).where(AssetAccount.user_id == user["id"])) == 4
    assert db_session.scalar(select(func.count(DebtAccount.id)).where(DebtAccount.user_id == user["id"])) == 2
    assert db_session.scalar(select(func.count(DebtPayment.id)).where(DebtPayment.user_id == user["id"])) == 2
    assert db_session.scalar(select(func.count(ScheduledCashflow.id)).where(ScheduledCashflow.user_id == user["id"])) == 3
    assert db_session.scalar(select(func.count(CashflowLedger.id)).where(CashflowLedger.user_id == user["id"])) == 5
    assert db_session.scalar(select(func.count(PayoffPlan.id)).where(PayoffPlan.user_id == user["id"])) == 1
    assert db_session.scalar(select(func.count(EmailNotificationSettings.id)).where(EmailNotificationSettings.user_id == user["id"])) == 1


def test_reversal_entry_before_original_entry_remaps_cleanly(client: TestClient) -> None:
    _register_and_login(client, "rev_order_user", "rev_order@example.com")

    backup = {
        "schema_version": 1,
        "asset_accounts": [
            {"id": 10, "name": "Main Checking", "account_type": "checking", "balance": 1000.00}
        ],
        "debt_accounts": [],
        "debt_payments": [],
        "scheduled_cashflows": [],
        "cashflow_ledger": [
            {
                "id": 202,
                "asset_account_id": 10,
                "title": "Reversal: Coffee",
                "flow_type": "deposit",
                "amount": 15.00,
                "posted_date": "2026-11-20",
                "is_reversed": False,
                "reversed_entry_id": 201,
            },
            {
                "id": 201,
                "asset_account_id": 10,
                "title": "Coffee",
                "flow_type": "debit",
                "amount": 15.00,
                "posted_date": "2026-11-19",
                "is_reversed": True,
                "reversed_entry_id": None,
            },
        ],
        "payoff_plans": [],
        "email_notification_settings": None,
    }

    resp = client.post(
        "/api/users/me/restore",
        json={"backup": backup, "dry_run": False, "confirm": True},
    )
    assert resp.status_code == 200, resp.text

    ledger = {e["title"]: e for e in client.get("/api/cashflows/ledger").json()}
    assert ledger["Coffee"]["is_reversed"] is True
    assert ledger["Reversal: Coffee"]["reversed_entry_id"] == ledger["Coffee"]["id"]
    assert ledger["Reversal: Coffee"]["reversed_entry_id"] != 201


def test_account_last4_and_notes_json_csv_export_and_restore_round_trip(
    client: TestClient,
) -> None:
    _register_and_login(client, "info_backup_user", "info_backup@example.com")

    asset = client.post(
        "/api/assets",
        json={
            "name": "Chase Checking",
            "account_type": "checking",
            "account_last4": "0429",
            "notes": "Household operating account",
            "balance": 3250.00,
        },
    ).json()
    debt = client.post(
        "/api/debts",
        json={
            "name": "Chase Sapphire",
            "category": "credit_card",
            "account_last4": "8814",
            "notes": "Travel rewards card",
            "balance": 1450.00,
            "apr": 22.99,
            "min_payment": 45.00,
            "due_day": 12,
            "credit_limit": 10000.00,
        },
    ).json()

    # Verify JSON export includes account_last4 & notes
    exported_json = client.get("/api/users/export?format=json").json()
    assert exported_json["asset_accounts"][0]["account_last4"] == "0429"
    assert exported_json["asset_accounts"][0]["notes"] == "Household operating account"
    assert exported_json["debt_accounts"][0]["account_last4"] == "8814"
    assert exported_json["debt_accounts"][0]["notes"] == "Travel rewards card"

    # Verify CSV export includes account_last4 column and account notes
    csv_resp = client.get("/api/users/export?format=csv")
    assert csv_resp.status_code == 200
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    by_type = {r["record_type"]: r for r in rows}
    assert by_type["asset_account"]["account_last4"] == "0429"
    assert by_type["asset_account"]["note"] == "Household operating account"
    assert by_type["debt_account"]["account_last4"] == "8814"
    assert by_type["debt_account"]["note"] == "Travel rewards card"

    # Mutate live accounts, then restore from JSON export and verify lossless round-trip
    client.patch(f"/api/assets/{asset['id']}", json={"account_last4": None, "notes": None})
    client.patch(f"/api/debts/{debt['id']}", json={"account_last4": None, "notes": None})

    restore_resp = client.post(
        "/api/users/me/restore",
        json={"backup": exported_json, "dry_run": False, "confirm": True},
    )
    assert restore_resp.status_code == 200, restore_resp.text

    restored_assets = client.get("/api/assets").json()
    restored_debts = client.get("/api/debts").json()
    assert len(restored_assets) == 1
    assert restored_assets[0]["account_last4"] == "0429"
    assert restored_assets[0]["notes"] == "Household operating account"
    assert len(restored_debts) == 1
    assert restored_debts[0]["account_last4"] == "8814"
    assert restored_debts[0]["notes"] == "Travel rewards card"

    # Backwards-compatible restore when legacy JSON omits account_last4 & notes
    legacy_backup = {
        "schema_version": 1,
        "asset_accounts": [
            {"id": 1, "name": "Legacy Checking", "account_type": "checking", "balance": 1000.00}
        ],
        "debt_accounts": [
            {
                "id": 2,
                "name": "Legacy Card",
                "category": "credit_card",
                "balance": 500.00,
                "apr": 18.0,
                "min_payment": 25.00,
                "due_day": 5,
            }
        ],
        "debt_payments": [],
        "scheduled_cashflows": [],
        "cashflow_ledger": [],
        "payoff_plans": [],
        "email_notification_settings": None,
    }
    legacy_resp = client.post(
        "/api/users/me/restore",
        json={"backup": legacy_backup, "dry_run": False, "confirm": True},
    )
    assert legacy_resp.status_code == 200, legacy_resp.text
    assert client.get("/api/assets").json()[0]["account_last4"] is None
    assert client.get("/api/assets").json()[0]["notes"] is None
    assert client.get("/api/debts").json()[0]["account_last4"] is None
    assert client.get("/api/debts").json()[0]["notes"] is None

    # Invalid account_last4 in backup is rejected during dry-run & restore with zero DB side effects
    bad_backup = {
        **legacy_backup,
        "debt_accounts": [{**legacy_backup["debt_accounts"][0], "account_last4": "12ab"}],
    }
    dry_bad = client.post(
        "/api/users/me/restore",
        json={"backup": bad_backup, "dry_run": True},
    )
    assert dry_bad.status_code == 200
    assert dry_bad.json()["valid"] is False
    assert any("account_last4" in err for err in dry_bad.json()["errors"])

    exec_bad = client.post(
        "/api/users/me/restore",
        json={"backup": bad_backup, "dry_run": False, "confirm": True},
    )
    assert exec_bad.status_code == 422
    assert client.get("/api/debts").json()[0]["name"] == "Legacy Card"


def test_mortgage_original_balance_and_payment_breakdown_export_and_restore_round_trip(
    client: TestClient,
) -> None:
    _register_and_login(client, "mtg_backup_user", "mtg_backup@example.com")

    mortgage = client.post(
        "/api/debts",
        json={
            "name": "Primary Residence Mortgage",
            "category": "mortgage",
            "balance": 340000.00,
            "original_balance": 400000.00,
            "apr": 6.125,
            "min_payment": 2400.00,
            "due_day": 1,
        },
    ).json()
    payment = client.post(
        f"/api/debts/{mortgage['id']}/payments",
        json={
            "amount": 2400.00,
            "principal_amount": 750.00,
            "interest_amount": 1250.00,
            "escrow_amount": 400.00,
            "payment_date": "2026-11-01",
            "note": "Nov P+I+E payment",
        },
    ).json()
    assert payment["principal_amount"] == 750.00

    # Verify JSON export includes original_balance and P/I/E breakdown
    exported_json = client.get("/api/users/export?format=json").json()
    assert exported_json["debt_accounts"][0]["original_balance"] == 400000.00
    assert exported_json["debt_accounts"][0]["balance"] == 339250.00
    assert exported_json["debt_payments"][0]["amount"] == 2400.00
    assert exported_json["debt_payments"][0]["principal_amount"] == 750.00
    assert exported_json["debt_payments"][0]["interest_amount"] == 1250.00
    assert exported_json["debt_payments"][0]["escrow_amount"] == 400.00

    # Verify CSV export includes original_balance and P/I/E columns
    csv_resp = client.get("/api/users/export?format=csv")
    assert csv_resp.status_code == 200
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    by_type = {r["record_type"]: r for r in rows}
    assert by_type["debt_account"]["original_balance"] == "400000.00"
    assert by_type["debt_payment"]["amount_or_balance"] == "2400.00"
    assert by_type["debt_payment"]["principal_amount"] == "750.00"
    assert by_type["debt_payment"]["interest_amount"] == "1250.00"
    assert by_type["debt_payment"]["escrow_amount"] == "400.00"

    # Mutate live account and delete payment, then restore from JSON export
    client.patch(f"/api/debts/{mortgage['id']}", json={"original_balance": None})
    client.delete(f"/api/payments/{payment['id']}")

    restore_resp = client.post(
        "/api/users/me/restore",
        json={"backup": exported_json, "dry_run": False, "confirm": True},
    )
    assert restore_resp.status_code == 200, restore_resp.text

    restored_debts = client.get("/api/debts").json()
    assert len(restored_debts) == 1
    assert restored_debts[0]["original_balance"] == 400000.00
    assert restored_debts[0]["balance"] == 339250.00

    restored_payments = client.get(f"/api/debts/{restored_debts[0]['id']}/payments").json()
    assert len(restored_payments) == 1
    assert restored_payments[0]["amount"] == 2400.00
    assert restored_payments[0]["principal_amount"] == 750.00
    assert restored_payments[0]["interest_amount"] == 1250.00
    assert restored_payments[0]["escrow_amount"] == 400.00

    # Backwards-compatible restore when legacy JSON omits original_balance & P/I/E fields
    legacy_backup = {
        "schema_version": 1,
        "asset_accounts": [],
        "debt_accounts": [
            {
                "id": 10,
                "name": "Legacy Mortgage",
                "category": "mortgage",
                "balance": 250000.00,
                "apr": 5.5,
                "min_payment": 1800.00,
                "due_day": 1,
            }
        ],
        "debt_payments": [
            {
                "id": 20,
                "debt_account_id": 10,
                "amount": 1800.00,
                "payment_date": "2026-10-01",
                "note": "Legacy unsplit payment",
            }
        ],
        "scheduled_cashflows": [],
        "cashflow_ledger": [],
        "payoff_plans": [],
        "email_notification_settings": None,
    }
    legacy_resp = client.post(
        "/api/users/me/restore",
        json={"backup": legacy_backup, "dry_run": False, "confirm": True},
    )
    assert legacy_resp.status_code == 200, legacy_resp.text
    legacy_debt = client.get("/api/debts").json()[0]
    assert legacy_debt["original_balance"] is None
    legacy_pmt = client.get(f"/api/debts/{legacy_debt['id']}/payments").json()[0]
    assert legacy_pmt["principal_amount"] is None
    assert legacy_pmt["interest_amount"] is None
    assert legacy_pmt["escrow_amount"] is None

    # Corrupted backup with mismatched P+I+E != amount rejected in dry-run & execute with zero side effects
    bad_backup = {
        **legacy_backup,
        "debt_payments": [
            {
                **legacy_backup["debt_payments"][0],
                "principal_amount": 500.00,
                "interest_amount": 500.00,
                "escrow_amount": 500.00,
            }
        ],
    }
    dry_bad = client.post(
        "/api/users/me/restore",
        json={"backup": bad_backup, "dry_run": True},
    )
    assert dry_bad.status_code == 200
    assert dry_bad.json()["valid"] is False
    assert any("must equal amount" in err for err in dry_bad.json()["errors"])

    exec_bad = client.post(
        "/api/users/me/restore",
        json={"backup": bad_backup, "dry_run": False, "confirm": True},
    )
    assert exec_bad.status_code == 422
    assert client.get("/api/debts").json()[0]["name"] == "Legacy Mortgage"


def test_debt_entry_types_export_csv_json_and_restore_round_trip_and_legacy_compat(
    client: TestClient,
) -> None:
    """GRE-28: entry_type (payment, interest_charge, fee, adjustment) exports & restores cleanly."""
    _register_and_login(client, "gre28_backup", "gre28_backup@example.com")

    card = client.post(
        "/api/debts",
        json={
            "name": "Everyday Visa",
            "category": "credit_card",
            "balance": 2000.00,
            "apr": 22.5,
            "min_payment": 60.00,
            "due_day": 15,
            "credit_limit": 8000.00,
        },
    ).json()

    # Create all 4 entry types
    client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "entry_type": "payment",
            "amount": 300.00,
            "principal_amount": 262.50,
            "interest_amount": 37.50,
            "payment_date": "2026-10-15",
            "note": "Split card payment",
        },
    )
    client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "entry_type": "interest_charge",
            "amount": 32.58,
            "payment_date": "2026-11-01",
            "note": "Statement interest",
        },
    )
    client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "entry_type": "fee",
            "amount": 29.00,
            "payment_date": "2026-11-02",
            "note": "Late fee",
        },
    )
    client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "entry_type": "adjustment",
            "amount": -15.00,
            "payment_date": "2026-11-03",
            "note": "Statement credit",
        },
    )

    # 1. Verify JSON export preserves all entry_types and fields
    exported_json = client.get("/api/users/export?format=json").json()
    exported_types = [p["entry_type"] for p in exported_json["debt_payments"]]
    assert exported_types == ["payment", "interest_charge", "fee", "adjustment"]
    assert exported_json["debt_payments"][0]["principal_amount"] == 262.50
    assert exported_json["debt_payments"][3]["amount"] == -15.00

    # 2. Verify CSV export records entry_type in category_or_type
    csv_resp = client.get("/api/users/export?format=csv")
    assert csv_resp.status_code == 200
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    pmt_rows = [r for r in rows if r["record_type"] == "debt_payment"]
    assert [r["category_or_type"] for r in pmt_rows] == [
        "payment",
        "interest_charge",
        "fee",
        "adjustment",
    ]
    assert pmt_rows[0]["principal_amount"] == "262.50"
    assert pmt_rows[3]["amount_or_balance"] == "-15.00"

    # 3. Wipe live data & restore from JSON export
    client.delete(f"/api/debts/{card['id']}")
    assert client.get("/api/debts").json() == []

    restored = client.post(
        "/api/users/me/restore",
        json={"backup": exported_json, "dry_run": False, "confirm": True},
    )
    assert restored.status_code == 200, restored.text

    live_debts = client.get("/api/debts").json()
    assert len(live_debts) == 1
    live_entries = client.get(f"/api/debts/{live_debts[0]['id']}/payments").json()
    assert len(live_entries) == 4
    by_note = {e["note"]: e for e in live_entries}
    assert by_note["Split card payment"]["entry_type"] == "payment"
    assert by_note["Split card payment"]["principal_amount"] == 262.50
    assert by_note["Statement interest"]["entry_type"] == "interest_charge"
    assert by_note["Statement interest"]["amount"] == 32.58
    assert by_note["Late fee"]["entry_type"] == "fee"
    assert by_note["Statement credit"]["entry_type"] == "adjustment"
    assert by_note["Statement credit"]["amount"] == -15.00

    # 4. Legacy backup omitting entry_type restores cleanly with entry_type == 'payment'
    legacy_backup = {
        "schema_version": 1,
        "asset_accounts": [],
        "debt_accounts": [
            {
                "id": 1,
                "name": "Legacy Visa",
                "category": "credit_card",
                "balance": 500.00,
                "apr": 19.99,
                "min_payment": 25.00,
                "due_day": 10,
            }
        ],
        "debt_payments": [
            {
                "id": 2,
                "debt_account_id": 1,
                "amount": 100.00,
                "payment_date": "2026-09-10",
                "note": "Old format payment",
            }
        ],
        "scheduled_cashflows": [],
        "cashflow_ledger": [],
        "payoff_plans": [],
        "email_notification_settings": None,
    }
    leg_resp = client.post(
        "/api/users/me/restore",
        json={"backup": legacy_backup, "dry_run": False, "confirm": True},
    )
    assert leg_resp.status_code == 200, leg_resp.text
    restored_legacy_pmt = client.get("/api/payments").json()[0]
    assert restored_legacy_pmt["entry_type"] == "payment"

    # 5. Invalid backup (interest_charge with breakdown fields or negative amount) rejected with zero side effects
    bad_charge_backup = {
        **legacy_backup,
        "debt_payments": [
            {
                "id": 2,
                "debt_account_id": 1,
                "entry_type": "interest_charge",
                "amount": 25.00,
                "principal_amount": 0.00,
                "interest_amount": 25.00,
                "payment_date": "2026-09-10",
            }
        ],
    }
    bad_dry = client.post(
        "/api/users/me/restore",
        json={"backup": bad_charge_backup, "dry_run": True},
    )
    assert bad_dry.status_code == 200
    assert bad_dry.json()["valid"] is False
    assert (
        client.post(
            "/api/users/me/restore",
            json={"backup": bad_charge_backup, "dry_run": False, "confirm": True},
        ).status_code
        == 422
    )
    assert client.get("/api/debts").json()[0]["name"] == "Legacy Visa"
