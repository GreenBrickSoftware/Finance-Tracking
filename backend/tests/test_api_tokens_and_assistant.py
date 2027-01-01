from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.message import Message
import io
import json
import socket
from typing import Any
from unittest.mock import MagicMock, patch
import urllib.error
import urllib.request

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import hash_api_token
from app.models import (
    AiAssistantSettings,
    ApiToken,
    AssetAccount,
    AuditLog,
    CashflowLedger,
    DebtAccount,
    ScheduledCashflow,
    User,
)
from app.schemas import ApiTokenScope
from app.services.assistant_service import (
    AssistantServiceError,
    _NoRedirectHandler,
    _supports_openai_user_field,
    ask_assistant,
    build_financial_context_snapshot,
    sanitize_assistant_error,
    validate_assistant_target,
)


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


def _logout(client: TestClient) -> None:
    resp = client.post("/api/auth/logout")
    assert resp.status_code == 200, resp.text


def _mock_urlopen_json(payload: dict[str, Any]) -> MagicMock:
    encoded = json.dumps(payload).encode("utf-8")
    cm = MagicMock()
    cm.__enter__.return_value.read.return_value = encoded
    cm.__exit__.return_value = False
    return cm


def _fake_public_getaddrinfo(
    host: Any,
    port: Any,
    *args: Any,
    **kwargs: Any,
) -> list[tuple[Any, Any, int, str, tuple[str, int]]]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port or 443)))]


# ---------------------------------------------------------------------------
# Feature 1: Fine-Grained API Tokens
# ---------------------------------------------------------------------------


def test_api_token_lifecycle_hash_only_storage_audit_and_owner_only(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "tok_owner", "tok_owner@example.com")

    # Create a full member to verify non-owners cannot manage API tokens.
    member_resp = client.post(
        "/api/users/members",
        json={
            "username": "tok_full",
            "email": "tok_full@example.com",
            "password": "MemberPass123!",
            "role": "full",
        },
    )
    assert member_resp.status_code == 201, member_resp.text

    # Owner creates a fine-grained token.
    create_resp = client.post(
        "/api/users/tokens",
        json={
            "name": "CI Debts Reader",
            "scopes": ["read:debts", "read:analytics", "read:debts"],
            "expires_in_days": 30,
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    raw_token = created["token"]
    assert raw_token.startswith("ft_live_")
    assert len(raw_token) >= 40
    assert created["token_prefix"] == raw_token[:16]
    assert created["name"] == "CI Debts Reader"
    assert created["scopes"] == ["read:debts", "read:analytics"]
    assert created["status"] == "active"
    assert created["expires_at"] is not None
    assert created["last_used_at"] is None
    assert created["revoked_at"] is None

    # Database must store only the SHA-256 hash, never the raw token.
    db_row = db_session.scalar(select(ApiToken).where(ApiToken.id == created["id"]))
    assert db_row is not None
    assert db_row.workspace_owner_id == owner["id"]
    assert db_row.token_hash == hash_api_token(raw_token)
    assert db_row.token_hash != raw_token
    assert raw_token not in db_row.token_prefix
    assert raw_token not in db_row.scopes_json

    # Listing tokens never exposes raw token or token_hash.
    list_resp = client.get("/api/users/tokens")
    assert list_resp.status_code == 200, list_resp.text
    listed = list_resp.json()
    assert len(listed) == 1
    assert listed[0]["id"] == created["id"]
    assert listed[0]["token_prefix"] == raw_token[:16]
    assert "token" not in listed[0]
    assert "token_hash" not in listed[0]
    assert raw_token not in list_resp.text
    assert db_row.token_hash not in list_resp.text

    # Audit log recorded token.created without leaking raw token or hash.
    audits = list(
        db_session.scalars(
            select(AuditLog)
            .where(AuditLog.workspace_owner_id == owner["id"])
            .order_by(AuditLog.id.asc())
        )
    )
    created_audits = [a for a in audits if a.action == "token.created"]
    assert len(created_audits) == 1
    assert created_audits[0].entity_type == "api_token"
    assert created_audits[0].entity_id == created["id"]
    assert raw_token not in created_audits[0].summary
    assert db_row.token_hash not in created_audits[0].summary

    # Full member cannot list, create, or revoke tokens.
    _logout(client)
    _login(client, "tok_full", "MemberPass123!")
    assert client.get("/api/users/tokens").status_code == 403
    assert (
        client.post(
            "/api/users/tokens",
            json={"name": "Nope", "scopes": ["read:debts"]},
        ).status_code
        == 403
    )
    assert client.delete(f"/api/users/tokens/{created['id']}").status_code == 403

    # Owner revokes the token and verifies audit entry + status.
    _logout(client)
    _login(client, "tok_owner")
    revoke_resp = client.delete(f"/api/users/tokens/{created['id']}")
    assert revoke_resp.status_code == 200, revoke_resp.text

    listed_after = client.get("/api/users/tokens").json()
    assert listed_after[0]["status"] == "revoked"
    assert listed_after[0]["revoked_at"] is not None

    db_session.expire_all()
    revoked_audits = list(
        db_session.scalars(
            select(AuditLog).where(
                AuditLog.workspace_owner_id == owner["id"],
                AuditLog.action == "token.revoked",
            )
        )
    )
    assert len(revoked_audits) == 1
    assert revoked_audits[0].entity_id == created["id"]
    assert raw_token not in revoked_audits[0].summary


def test_api_token_bearer_auth_scopes_expiry_revocation_and_admin_hard_block(
    client: TestClient,
    db_session: Session,
) -> None:
    _register(client, "scope_owner", "scope_owner@example.com")

    # Seed a debt and an asset as owner.
    debt_resp = client.post(
        "/api/debts",
        json={
            "name": "Visa Card",
            "category": "credit_card",
            "balance": 1200.00,
            "apr": 19.99,
            "min_payment": 45.00,
            "due_day": 15,
            "credit_limit": 5000.00,
        },
    )
    assert debt_resp.status_code == 201, debt_resp.text

    asset_resp = client.post(
        "/api/assets",
        json={
            "name": "Primary Checking",
            "account_type": "checking",
            "balance": 3500.00,
        },
    )
    assert asset_resp.status_code == 201, asset_resp.text

    # Create narrow read:debts token.
    read_debts_tok = client.post(
        "/api/users/tokens",
        json={"name": "Read Debts Only", "scopes": ["read:debts"]},
    ).json()
    read_debts_raw = read_debts_tok["token"]

    # Create write:debts-only token (explicit scope: does NOT grant read:debts).
    write_debts_tok = client.post(
        "/api/users/tokens",
        json={"name": "Write Debts Only", "scopes": ["write:debts"]},
    ).json()
    write_debts_raw = write_debts_tok["token"]

    # Create a token with ALL 11 valid scopes to verify admin routes stay hard-blocked.
    all_scopes = [scope.value for scope in ApiTokenScope]
    super_tok = client.post(
        "/api/users/tokens",
        json={"name": "All Scopes", "scopes": all_scopes},
    ).json()
    super_raw = super_tok["token"]

    # Create a token that we will force-expire in DB.
    expiring_tok = client.post(
        "/api/users/tokens",
        json={"name": "Soon Expired", "scopes": ["read:debts"], "expires_in_days": 1},
    ).json()
    expiring_raw = expiring_tok["token"]
    db_expiring = db_session.get(ApiToken, expiring_tok["id"])
    assert db_expiring is not None
    db_expiring.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    db_session.add(db_expiring)
    db_session.commit()

    # Verify invalid Bearer token takes precedence over cookie (never falls back to cookie).
    bad_over_cookie = client.get(
        "/api/debts",
        headers={"Authorization": "Bearer ft_live_invalid_token_value"},
    )
    assert bad_over_cookie.status_code == 401

    # Log out so all subsequent requests rely strictly on Bearer tokens.
    _logout(client)

    # read:debts token can read debts and updates last_used_at.
    ok_debts = client.get(
        "/api/debts",
        headers={"Authorization": f"Bearer {read_debts_raw}"},
    )
    assert ok_debts.status_code == 200, ok_debts.text
    assert len(ok_debts.json()) == 1
    assert ok_debts.json()[0]["name"] == "Visa Card"

    db_session.expire_all()
    refreshed_row = db_session.get(ApiToken, read_debts_tok["id"])
    assert refreshed_row is not None
    assert refreshed_row.last_used_at is not None

    # read:debts token is denied (403) on write:debts and other read scopes.
    assert (
        client.post(
            "/api/debts",
            headers={"Authorization": f"Bearer {read_debts_raw}"},
            json={
                "name": "Unauthorized Loan",
                "category": "personal_loan",
                "balance": 500.00,
                "apr": 10.0,
                "min_payment": 25.00,
                "due_day": 10,
            },
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/assets",
            headers={"Authorization": f"Bearer {read_debts_raw}"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/analytics/dashboard",
            headers={"Authorization": f"Bearer {read_debts_raw}"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/audit-logs",
            headers={"Authorization": f"Bearer {read_debts_raw}"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/users/export",
            headers={"Authorization": f"Bearer {read_debts_raw}"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/notifications/in-app",
            headers={"Authorization": f"Bearer {read_debts_raw}"},
        ).status_code
        == 403
    )

    # write:debts-only token can create a debt, but CANNOT GET /api/debts.
    assert (
        client.get(
            "/api/debts",
            headers={"Authorization": f"Bearer {write_debts_raw}"},
        ).status_code
        == 403
    )
    created_via_token = client.post(
        "/api/debts",
        headers={"Authorization": f"Bearer {write_debts_raw}"},
        json={
            "name": "Token Added Loan",
            "category": "personal_loan",
            "balance": 900.00,
            "apr": 8.5,
            "min_payment": 40.00,
            "due_day": 20,
        },
    )
    assert created_via_token.status_code == 201, created_via_token.text

    # All-scopes token can access each scoped family cleanly.
    super_headers = {"Authorization": f"Bearer {super_raw}"}
    assert client.get("/api/debts", headers=super_headers).status_code == 200
    assert client.get("/api/assets", headers=super_headers).status_code == 200
    assert client.get("/api/cashflows", headers=super_headers).status_code == 200
    assert client.get("/api/analytics/dashboard", headers=super_headers).status_code == 200
    assert client.get("/api/notifications/in-app", headers=super_headers).status_code == 200
    assert client.post("/api/notifications/in-app/read-all", headers=super_headers).status_code == 200
    assert client.get("/api/audit-logs", headers=super_headers).status_code == 200
    assert client.get("/api/users/export", headers=super_headers).status_code == 200

    # All-scopes Bearer token MUST STILL be hard-blocked (403) on every admin/sensitive route.
    assert client.get("/api/users/tokens", headers=super_headers).status_code == 403
    assert (
        client.post(
            "/api/users/tokens",
            headers=super_headers,
            json={"name": "Escalate", "scopes": ["read:debts"]},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/users/tokens/{read_debts_tok['id']}",
            headers=super_headers,
        ).status_code
        == 403
    )
    assert client.get("/api/users/members", headers=super_headers).status_code == 403
    assert client.get("/api/users/invites", headers=super_headers).status_code == 403
    assert (
        client.put(
            "/api/users/password",
            headers=super_headers,
            json={"current_password": "StrongPass123!", "new_password": "NewPassword456!"},
        ).status_code
        == 403
    )
    assert client.delete("/api/users/me", headers=super_headers).status_code == 403
    assert (
        client.post(
            "/api/users/me/restore",
            headers=super_headers,
            json={"backup": {}, "dry_run": True, "confirm": False},
        ).status_code
        == 403
    )
    assert client.get("/api/notifications/settings", headers=super_headers).status_code == 403
    assert (
        client.put(
            "/api/notifications/settings",
            headers=super_headers,
            json={"enabled": False},
        ).status_code
        == 403
    )
    assert client.post("/api/notifications/test", headers=super_headers, json={}).status_code == 403
    assert client.post("/api/notifications/run-now", headers=super_headers, json={}).status_code == 403
    assert client.get("/api/assistant/settings", headers=super_headers).status_code == 403
    assert (
        client.put(
            "/api/assistant/settings",
            headers=super_headers,
            json={"enabled": False},
        ).status_code
        == 403
    )
    assert client.get("/api/assistant/status", headers=super_headers).status_code == 403
    assert (
        client.post(
            "/api/assistant/ask",
            headers=super_headers,
            json={"question": "What is my net worth?"},
        ).status_code
        == 403
    )

    # Expired token returns 401.
    assert (
        client.get(
            "/api/debts",
            headers={"Authorization": f"Bearer {expiring_raw}"},
        ).status_code
        == 401
    )

    # Revoke read:debts token as cookie owner -> subsequent Bearer calls fail with 401.
    _login(client, "scope_owner")
    assert client.delete(f"/api/users/tokens/{read_debts_tok['id']}").status_code == 200
    _logout(client)
    assert (
        client.get(
            "/api/debts",
            headers={"Authorization": f"Bearer {read_debts_raw}"},
        ).status_code
        == 401
    )


# ---------------------------------------------------------------------------
# Feature 2: In-App AI Assistant (OpenClaw / OpenAI-Compatible)
# ---------------------------------------------------------------------------


def test_ai_assistant_settings_encryption_url_binding_and_member_access(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "ai_owner", "ai_owner@example.com")
    member_resp = client.post(
        "/api/users/members",
        json={
            "username": "ai_member",
            "email": "ai_member@example.com",
            "password": "MemberPass123!",
            "role": "read_only",
        },
    )
    assert member_resp.status_code == 201, member_resp.text

    # Initial defaults before configuring.
    init_settings = client.get("/api/assistant/settings")
    assert init_settings.status_code == 200
    assert init_settings.json()["configured"] is False
    assert init_settings.json()["enabled"] is False
    assert init_settings.json()["has_api_key"] is False

    init_status = client.get("/api/assistant/status")
    assert init_status.status_code == 200
    assert init_status.json() == {
        "enabled": False,
        "available": False,
        "provider_name": "OpenClaw",
        "model": "",
    }

    # Asking while disabled returns 403.
    disabled_ask = client.post("/api/assistant/ask", json={"question": "Hello?"})
    assert disabled_ask.status_code == 403

    # Reject invalid schemes and CR/LF in base_url.
    bad_scheme = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "file:///etc/passwd",
            "model": "gpt-4o-mini",
            "api_key": "sk-secret-key-12345",
            "allow_member_access": True,
        },
    )
    assert bad_scheme.status_code == 422

    bad_crlf = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "http://openclaw:18789/v1\r\nX-Injected: 1",
            "model": "gpt-4o-mini",
        },
    )
    assert bad_crlf.status_code == 422

    # Save valid settings with secret API key.
    secret_key = "sk-openclaw-super-secret-9999"
    save_resp = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "http://openclaw:18789/v1/",
            "model": "openclaw:main",
            "api_key": secret_key,
            "allow_member_access": False,
        },
    )
    assert save_resp.status_code == 200, save_resp.text
    saved = save_resp.json()
    assert saved["configured"] is True
    assert saved["enabled"] is True
    assert saved["provider_name"] == "OpenClaw"
    assert saved["base_url"] == "http://openclaw:18789/v1"
    assert saved["model"] == "openclaw:main"
    assert saved["has_api_key"] is True
    assert saved["allow_member_access"] is False
    assert secret_key not in save_resp.text
    assert "api_key" not in saved
    assert "api_key_encrypted" not in saved

    # Stored API key must be v2$ encrypted in DB and never plaintext.
    row = db_session.scalar(
        select(AiAssistantSettings).where(AiAssistantSettings.user_id == owner["id"])
    )
    assert row is not None
    assert row.api_key_encrypted is not None
    assert row.api_key_encrypted.startswith("v2$")
    assert secret_key not in row.api_key_encrypted

    # Audit log recorded assistant.settings_updated without leaking the key.
    audit_rows = list(
        db_session.scalars(
            select(AuditLog).where(
                AuditLog.workspace_owner_id == owner["id"],
                AuditLog.action == "assistant.settings_updated",
            )
        )
    )
    assert len(audit_rows) == 1
    assert secret_key not in audit_rows[0].summary
    assert row.api_key_encrypted not in audit_rows[0].summary

    # Updating other fields with the SAME base_url preserves the stored API key.
    keep_key_resp = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw Local",
            "base_url": "http://openclaw:18789/v1",
            "model": "openclaw:main",
            "allow_member_access": False,
        },
    )
    assert keep_key_resp.status_code == 200
    assert keep_key_resp.json()["has_api_key"] is True

    # Member access check when allow_member_access=False.
    owner_status = client.get("/api/assistant/status").json()
    assert owner_status["enabled"] is True
    assert owner_status["available"] is True

    _logout(client)
    _login(client, "ai_member", "MemberPass123!")
    assert client.get("/api/assistant/settings").status_code == 403
    assert (
        client.put("/api/assistant/settings", json={"enabled": False}).status_code == 403
    )
    member_status_blocked = client.get("/api/assistant/status").json()
    assert member_status_blocked["enabled"] is True
    assert member_status_blocked["available"] is False
    assert (
        client.post("/api/assistant/ask", json={"question": "Summarize my debts"}).status_code
        == 403
    )

    # Changing base_url without supplying a new api_key MUST clear the stored key.
    _logout(client)
    _login(client, "ai_owner")
    changed_url_resp = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "Other Provider",
            "base_url": "https://api.other-provider.example/v1",
            "model": "other-model",
            "allow_member_access": True,
        },
    )
    assert changed_url_resp.status_code == 200
    assert changed_url_resp.json()["has_api_key"] is False

    db_session.expire_all()
    row_after = db_session.scalar(
        select(AiAssistantSettings).where(AiAssistantSettings.user_id == owner["id"])
    )
    assert row_after is not None
    assert row_after.api_key_encrypted is None

    # Now allow_member_access=True -> member sees available=True and can ask!
    _logout(client)
    _login(client, "ai_member", "MemberPass123!")
    member_status_ok = client.get("/api/assistant/status").json()
    assert member_status_ok["enabled"] is True
    assert member_status_ok["available"] is True

    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            return_value=_mock_urlopen_json(
                {"choices": [{"message": {"content": "Member answer OK"}}]}
            ),
        ),
    ):
        member_ask = client.post(
            "/api/assistant/ask",
            json={"question": "How is our cashflow?"},
        )
    assert member_ask.status_code == 200, member_ask.text
    assert member_ask.json()["answer"] == "Member answer OK"


def test_ai_assistant_snapshot_annuity_and_mocked_chat_and_error_sanitization(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "snap_owner", "snap_owner@example.com")
    owner_id = owner["id"]
    ref = date(2026, 6, 1)

    # Seed debts, assets (including annuity!), upcoming cashflows, and 18 ledger entries.
    debt = DebtAccount(
        user_id=owner_id,
        name="Auto Loan",
        category="auto_loan",
        balance=Decimal("12500.00"),
        apr=Decimal("5.250"),
        min_payment=Decimal("320.00"),
        due_day=12,
        is_active=True,
    )
    checking = AssetAccount(
        user_id=owner_id,
        name="Main Checking",
        account_type="checking",
        balance=Decimal("4000.00"),
    )
    annuity = AssetAccount(
        user_id=owner_id,
        name="Fixed Retirement Annuity",
        account_type="annuity",
        balance=Decimal("25000.00"),
    )
    home = AssetAccount(
        user_id=owner_id,
        name="Primary Residence",
        account_type="property",
        subtype="primary_home",
        balance=Decimal("300000.00"),
    )
    db_session.add_all([debt, checking, annuity, home])
    db_session.flush()

    cf_soon = ScheduledCashflow(
        user_id=owner_id,
        asset_account_id=checking.id,
        title="Biweekly Paycheck",
        flow_type="deposit",
        amount=Decimal("2800.00"),
        frequency="bi_weekly",
        next_date=date(2026, 6, 5),
        is_active=True,
    )
    cf_far = ScheduledCashflow(
        user_id=owner_id,
        asset_account_id=checking.id,
        title="Annual Tax Bonus",
        flow_type="deposit",
        amount=Decimal("5000.00"),
        frequency="annually",
        next_date=date(2026, 9, 1),
        is_active=True,
    )
    db_session.add_all([cf_soon, cf_far])

    for i in range(18):
        db_session.add(
            CashflowLedger(
                user_id=owner_id,
                asset_account_id=checking.id,
                title=f"Ledger Item {i + 1}",
                flow_type="debit",
                amount=Decimal("50.00"),
                posted_date=ref - timedelta(days=i),
                is_recurring=False,
                is_reversed=False,
            )
        )
    db_session.commit()

    # Verify build_financial_context_snapshot directly.
    snapshot = build_financial_context_snapshot(db_session, owner_id, ref_date=ref)
    assert snapshot["as_of_date"] == "2026-06-01"
    assert snapshot["totals"]["liquid_cash"] == 4000.0
    assert snapshot["totals"]["investments"] == 25000.0  # includes annuity!
    assert snapshot["totals"]["property"] == 300000.0
    assert snapshot["totals"]["total_debt"] == 12500.0
    assert snapshot["totals"]["net_worth"] == 316500.0

    assert len(snapshot["debts"]) == 1
    assert snapshot["debts"][0]["name"] == "Auto Loan"
    assert snapshot["debts"][0]["apr"] == 5.25
    assert snapshot["debts"][0]["due_day"] == 12

    asset_types = {a["name"]: a["type"] for a in snapshot["assets"]}
    assert asset_types["Fixed Retirement Annuity"] == "annuity"
    assert asset_types["Main Checking"] == "checking"
    assert asset_types["Primary Residence"] == "property"

    # Upcoming 30d cashflows includes Biweekly Paycheck (June 5, June 19) and excludes Sept 1.
    upcoming_titles = [item["title"] for item in snapshot["upcoming_cashflows_30d"]]
    assert "Biweekly Paycheck" in upcoming_titles
    assert "Annual Tax Bonus" not in upcoming_titles

    # Recent ledger capped at 15 most recent entries.
    assert len(snapshot["recent_ledger"]) == 15
    assert snapshot["recent_ledger"][0]["title"] == "Ledger Item 1"

    # Configure assistant and test mocked /chat/completions request + response.
    secret_key = "sk-very-secret-live-key-7777"
    put_resp = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "http://openclaw:18789/v1",
            "model": "openclaw:finance",
            "api_key": secret_key,
            "allow_member_access": True,
        },
    )
    assert put_resp.status_code == 200

    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 0) -> Any:
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _mock_urlopen_json(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Your net worth is $316,500 including your $25,000 annuity.",
                        }
                    }
                ]
            }
        )

    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=fake_urlopen,
        ),
    ):
        ask_resp = client.post(
            "/api/assistant/ask",
            json={
                "question": "What is my net worth and annuity balance?",
                "history": [
                    {"role": "user", "content": "Hi"},
                    {"role": "assistant", "content": "Hello! How can I help?"},
                ],
            },
        )

    assert ask_resp.status_code == 200, ask_resp.text
    ask_data = ask_resp.json()
    assert "316,500" in ask_data["answer"]
    assert ask_data["provider_name"] == "OpenClaw"
    assert ask_data["model"] == "openclaw:finance"
    assert ask_data["generated_at"] is not None

    assert captured["url"] == "http://openclaw:18789/v1/chat/completions"
    assert captured["timeout"] == 30.0
    assert captured["headers"]["authorization"] == f"Bearer {secret_key}"
    assert captured["body"]["model"] == "openclaw:finance"
    assert (
        captured["body"]["user"]
        == f"finance-tracking:{owner['role']}:{owner['username']}"
    )
    messages = captured["body"]["messages"]
    assert messages[0]["role"] == "system"
    assert "Fixed Retirement Annuity" in messages[0]["content"]
    assert '"type":"annuity"' in messages[0]["content"]
    assert messages[1] == {"role": "user", "content": "Hi"}
    assert messages[2] == {"role": "assistant", "content": "Hello! How can I help?"}
    assert messages[3] == {
        "role": "user",
        "content": "What is my net worth and annuity balance?",
    }

    # Test sanitized error handling when upstream returns HTTPError containing the API key.
    http_err = urllib.error.HTTPError(
        url="http://openclaw:18789/v1/chat/completions",
        code=401,
        msg=f"Unauthorized for {secret_key}",
        hdrs=Message(),
        fp=io.BytesIO(f"Invalid key {secret_key}".encode("utf-8")),
    )
    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=http_err,
        ),
    ):
        err_resp = client.post(
            "/api/assistant/ask",
            json={"question": "Test auth failure"},
        )
    assert err_resp.status_code == 502
    assert secret_key not in err_resp.text
    assert "authentication failed" in err_resp.json()["detail"].lower()

    # Test sanitized error handling when upstream raises URLError containing the API key.
    url_err = urllib.error.URLError(f"Connection refused while using Bearer {secret_key}")
    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=url_err,
        ),
    ):
        net_err_resp = client.post(
            "/api/assistant/ask",
            json={"question": "Test network failure"},
        )
    assert net_err_resp.status_code == 502
    assert secret_key not in net_err_resp.text

    # Test timeout handling -> 504.
    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=TimeoutError("timed out"),
        ),
    ):
        timeout_resp = client.post(
            "/api/assistant/ask",
            json={"question": "Test timeout"},
        )
    assert timeout_resp.status_code == 504

    # Direct unit test of sanitize_assistant_error.
    redacted = sanitize_assistant_error(
        f"Upstream failed with Bearer {secret_key} and sk-anotherkey12345\nnext line",
        secret_key,
    )
    assert secret_key not in redacted
    assert "sk-anotherkey12345" not in redacted
    assert "\n" not in redacted

    # Verify a second owner workspace sends a different outbound "user" session key.
    _logout(client)
    other_owner = _register(client, "snap_owner_two", "snap_owner_two@example.com")
    assert other_owner["id"] != owner["id"]
    other_put_resp = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "http://openclaw:18789/v1",
            "model": "openclaw:finance",
            "allow_member_access": True,
        },
    )
    assert other_put_resp.status_code == 200

    first_owner_session_user = captured["body"]["user"]
    captured.clear()
    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=fake_urlopen,
        ),
    ):
        other_ask_resp = client.post(
            "/api/assistant/ask",
            json={"question": "Summarize my workspace"},
        )
    assert other_ask_resp.status_code == 200, other_ask_resp.text
    assert (
        captured["body"]["user"]
        == f"finance-tracking:{other_owner['role']}:{other_owner['username']}"
    )
    assert captured["body"]["user"] != first_owner_session_user


def test_ai_assistant_system_instructions_persistence_forwarding_isolation_and_validation(
    client: TestClient,
    db_session: Session,
) -> None:
    owner_one = _register(client, "inst_owner_one", "inst_owner_one@example.com")

    # Default system_instructions is empty before saving settings.
    init_resp = client.get("/api/assistant/settings")
    assert init_resp.status_code == 200, init_resp.text
    assert init_resp.json()["system_instructions"] == ""

    # Reject null bytes and values exceeding 2000 characters with 422.
    null_resp = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "http://openclaw:18789/v1",
            "model": "openclaw:finance",
            "system_instructions": "Be concise.\x00No null bytes.",
        },
    )
    assert null_resp.status_code == 422

    too_long_resp = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "http://openclaw:18789/v1",
            "model": "openclaw:finance",
            "system_instructions": "a" * 2001,
        },
    )
    assert too_long_resp.status_code == 422

    # Save valid multiline instructions (normalizes CRLF and trims outer whitespace).
    owner_one_instructions = "Use concise bullet points.\nPrioritize high-APR debts first."
    put_one = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "http://openclaw:18789/v1",
            "model": "openclaw:finance",
            "allow_member_access": True,
            "system_instructions": "  Use concise bullet points.\r\nPrioritize high-APR debts first.  ",
        },
    )
    assert put_one.status_code == 200, put_one.text
    assert put_one.json()["system_instructions"] == owner_one_instructions

    # GET /api/assistant/settings and DB row reflect persisted instructions.
    get_one = client.get("/api/assistant/settings")
    assert get_one.status_code == 200, get_one.text
    assert get_one.json()["system_instructions"] == owner_one_instructions

    row_one = db_session.scalar(
        select(AiAssistantSettings).where(AiAssistantSettings.user_id == owner_one["id"])
    )
    assert row_one is not None
    assert row_one.system_instructions == owner_one_instructions

    # Verify instructions are forwarded in messages[0]["content"] on /api/assistant/ask.
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 0) -> Any:
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _mock_urlopen_json(
            {"choices": [{"message": {"role": "assistant", "content": "OK"}}]}
        )

    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=fake_urlopen,
        ),
    ):
        ask_one = client.post(
            "/api/assistant/ask",
            json={"question": "Summarize my debts"},
        )
    assert ask_one.status_code == 200, ask_one.text
    owner_one_system_msg = captured["body"]["messages"][0]
    assert owner_one_system_msg["role"] == "system"
    assert owner_one_instructions in owner_one_system_msg["content"]

    # Owner isolation: second owner does not see or inherit owner one's instructions.
    _logout(client)
    owner_two = _register(client, "inst_owner_two", "inst_owner_two@example.com")
    assert owner_two["id"] != owner_one["id"]

    init_two = client.get("/api/assistant/settings")
    assert init_two.status_code == 200, init_two.text
    assert init_two.json()["system_instructions"] == ""

    owner_two_instructions = "Always format answers as a short markdown table."
    put_two = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenClaw",
            "base_url": "http://openclaw:18789/v1",
            "model": "openclaw:finance",
            "allow_member_access": True,
            "system_instructions": owner_two_instructions,
        },
    )
    assert put_two.status_code == 200, put_two.text
    assert put_two.json()["system_instructions"] == owner_two_instructions

    captured.clear()
    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=fake_urlopen,
        ),
    ):
        ask_two = client.post(
            "/api/assistant/ask",
            json={"question": "Summarize my cashflow"},
        )
    assert ask_two.status_code == 200, ask_two.text
    owner_two_system_msg = captured["body"]["messages"][0]
    assert owner_two_system_msg["role"] == "system"
    assert owner_two_instructions in owner_two_system_msg["content"]
    assert owner_one_instructions not in owner_two_system_msg["content"]

    # Logging back in as owner one confirms owner one's instructions remain intact and isolated.
    _logout(client)
    _login(client, "inst_owner_one")
    get_one_again = client.get("/api/assistant/settings")
    assert get_one_again.status_code == 200, get_one_again.text
    assert get_one_again.json()["system_instructions"] == owner_one_instructions

    captured.clear()
    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=fake_urlopen,
        ),
    ):
        ask_one_again = client.post(
            "/api/assistant/ask",
            json={"question": "Any high APR alerts?"},
        )
    assert ask_one_again.status_code == 200, ask_one_again.text
    owner_one_system_msg_again = captured["body"]["messages"][0]
    assert owner_one_system_msg_again["role"] == "system"
    assert owner_one_instructions in owner_one_system_msg_again["content"]
    assert owner_two_instructions not in owner_one_system_msg_again["content"]


def test_assistant_ssrf_validation_no_redirect_and_rate_limiting(
    client: TestClient,
) -> None:
    # 1. No-redirect handler refuses 3xx redirects so Authorization headers cannot leak.
    handler = _NoRedirectHandler()
    req = urllib.request.Request("https://api.example.com/v1/chat/completions")
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        handler.redirect_request(
            req,
            io.BytesIO(b""),
            302,
            "Found",
            Message(),
            "https://evil.example/steal",
        )
    assert exc_info.value.code == 302
    assert "Redirects are not permitted" in str(exc_info.value.msg)

    # 2. SSRF validation: always block cloud metadata & link-local even if allow_private_hosts=True.
    for blocked_url in (
        "http://metadata.google.internal/v1",
        "http://sub.metadata.goog/v1",
    ):
        with pytest.raises(AssistantServiceError) as meta_exc:
            validate_assistant_target(blocked_url, allow_private_hosts=True)
        assert meta_exc.value.status_code == 400

    for blocked_ip, family in (
        ("169.254.169.254", socket.AF_INET),
        ("fe80::1", socket.AF_INET6),
        ("fd00:ec2::254", socket.AF_INET6),
    ):
        addr_tuple = (blocked_ip, 80) if family == socket.AF_INET else (blocked_ip, 80, 0, 0)
        with patch(
            "app.services.assistant_service.socket.getaddrinfo",
            return_value=[(family, socket.SOCK_STREAM, 6, "", addr_tuple)],
        ):
            with pytest.raises(AssistantServiceError) as ip_exc:
                validate_assistant_target("http://provider.local/v1", allow_private_hosts=True)
            assert ip_exc.value.status_code == 400

    # Private/loopback blocked by default, allowed when allow_private_hosts=True.
    with patch(
        "app.services.assistant_service.socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 18789))],
    ):
        with pytest.raises(AssistantServiceError) as priv_exc:
            validate_assistant_target("http://openclaw:18789/v1", allow_private_hosts=False)
        assert priv_exc.value.status_code == 400
        # Should succeed when private hosts are explicitly permitted.
        validate_assistant_target("http://openclaw:18789/v1", allow_private_hosts=True)

    # Public IP allowed by default.
    with patch(
        "app.services.assistant_service.socket.getaddrinfo",
        side_effect=_fake_public_getaddrinfo,
    ):
        validate_assistant_target("https://api.openai.com/v1", allow_private_hosts=False)

    # 3. Rate limit on POST /api/assistant/ask (20 requests per 60s keyed by user:<id>).
    _register(client, "rl_owner", "rl_owner@example.com")
    put_resp = client.put(
        "/api/assistant/settings",
        json={
            "enabled": True,
            "provider_name": "OpenAI",
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o-mini",
            "allow_member_access": True,
        },
    )
    assert put_resp.status_code == 200

    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            return_value=_mock_urlopen_json(
                {"choices": [{"message": {"content": "OK"}}]}
            ),
        ),
    ):
        for _ in range(20):
            ok = client.post("/api/assistant/ask", json={"question": "Ping"})
            assert ok.status_code == 200
        limited = client.post("/api/assistant/ask", json={"question": "One too many"})
        assert limited.status_code == 429


def test_api_token_last_used_at_write_throttling(
    client: TestClient,
    db_session: Session,
) -> None:
    _register(client, "throttle_owner", "throttle_owner@example.com")
    created = client.post(
        "/api/users/tokens",
        json={"name": "Throttle Check", "scopes": [ApiTokenScope.read_debts.value]},
    ).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    token_id = created["id"]

    # First call populates last_used_at.
    assert client.get("/api/debts", headers=headers).status_code == 200
    db_session.expire_all()
    row = db_session.get(ApiToken, token_id)
    assert row is not None and row.last_used_at is not None
    first_used = row.last_used_at

    # Immediate second call within 60s should NOT overwrite last_used_at.
    assert client.get("/api/debts", headers=headers).status_code == 200
    db_session.expire_all()
    row2 = db_session.get(ApiToken, token_id)
    assert row2 is not None and row2.last_used_at == first_used

    # Backdate last_used_at by >60s -> next call updates it.
    stale_ts = datetime.now(timezone.utc) - timedelta(seconds=120)
    row2.last_used_at = stale_ts
    db_session.add(row2)
    db_session.commit()

    assert client.get("/api/debts", headers=headers).status_code == 200
    db_session.expire_all()
    row3 = db_session.get(ApiToken, token_id)
    assert row3 is not None and row3.last_used_at is not None
    assert row3.last_used_at.replace(tzinfo=timezone.utc) > stale_ts


def test_ai_assistant_provider_payload_compatibility_for_gemini_claude_and_openclaw() -> None:
    assert _supports_openai_user_field(
        "https://generativelanguage.googleapis.com/v1beta/openai"
    ) is False
    assert _supports_openai_user_field("https://api.anthropic.com/v1") is False
    assert _supports_openai_user_field("http://openclaw:18789/v1") is True

    captured_bodies: list[dict[str, Any]] = []

    def fake_urlopen(req: Any, timeout: float = 0) -> Any:
        captured_bodies.append(json.loads(req.data.decode("utf-8")))
        return _mock_urlopen_json(
            {"choices": [{"message": {"role": "assistant", "content": "OK"}}]}
        )

    session_user = "finance-tracking:owner:alice"
    snapshot: dict[str, Any] = {"as_of": "2027-01-01", "summary": {}}

    with (
        patch(
            "app.services.assistant_service.socket.getaddrinfo",
            side_effect=_fake_public_getaddrinfo,
        ),
        patch(
            "app.services.assistant_service._NO_REDIRECT_OPENER.open",
            side_effect=fake_urlopen,
        ),
    ):
        # 1. Google Gemini omits "user" and does not force "max_tokens".
        ask_assistant(
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            model="gemini-2.5-flash",
            provider_name="Google Gemini",
            api_key="test-gemini-key",
            snapshot=snapshot,
            question="Summarize balances",
            session_user=session_user,
        )

        # 2. Anthropic Claude omits "user" and includes "max_tokens".
        ask_assistant(
            base_url="https://api.anthropic.com/v1",
            model="claude-sonnet-4-20250514",
            provider_name="Anthropic Claude",
            api_key="sk-ant-test-key-1234",
            snapshot=snapshot,
            question="Summarize balances",
            session_user=session_user,
        )

        # 3. OpenClaw keeps "user" unchanged and does not force "max_tokens".
        ask_assistant(
            base_url="http://openclaw:18789/v1",
            model="openclaw/default",
            provider_name="OpenClaw",
            api_key="sk-openclaw-test-1234",
            snapshot=snapshot,
            question="Summarize balances",
            session_user=session_user,
            allow_private_hosts=True,
        )

    assert len(captured_bodies) == 3

    gemini_payload, claude_payload, openclaw_payload = captured_bodies

    assert "user" not in gemini_payload
    assert "max_tokens" not in gemini_payload

    assert "user" not in claude_payload
    assert claude_payload["max_tokens"] == 2048

    assert openclaw_payload["user"] == session_user
    assert "max_tokens" not in openclaw_payload
