import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import io

from fastapi.testclient import TestClient
import jwt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.main import app
from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    DebtPayment,
    ScheduledCashflow,
    User,
)


def _seed_user_financial_records(db_session: Session, user_id: int, prefix: str) -> None:
    debt = DebtAccount(
        user_id=user_id,
        name=f"{prefix} Visa",
        category="credit_card",
        balance=Decimal("2450.75"),
        apr=Decimal("21.990"),
        min_payment=Decimal("65.00"),
        due_day=18,
        credit_limit=Decimal("8000.00"),
        is_active=True,
    )
    asset = AssetAccount(
        user_id=user_id,
        name=f"{prefix} Checking",
        account_type="checking",
        subtype=None,
        balance=Decimal("4120.50"),
    )
    db_session.add_all([debt, asset])
    db_session.flush()

    payment = DebtPayment(
        debt_account_id=debt.id,
        user_id=user_id,
        amount=Decimal("200.00"),
        payment_date=date(2026, 11, 10),
        note=f"{prefix} payment note",
    )
    schedule = ScheduledCashflow(
        user_id=user_id,
        asset_account_id=asset.id,
        linked_debt_id=debt.id,
        title=f"{prefix} Visa Autopay",
        flow_type="debit",
        amount=Decimal("200.00"),
        frequency="monthly",
        next_date=date(2026, 12, 18),
        end_date=None,
        is_active=True,
    )
    db_session.add_all([payment, schedule])
    db_session.flush()

    ledger = CashflowLedger(
        user_id=user_id,
        asset_account_id=asset.id,
        scheduled_id=schedule.id,
        title=f"{prefix} Paycheck",
        flow_type="deposit",
        amount=Decimal("3200.00"),
        posted_date=date(2026, 11, 15),
    )
    db_session.add(ledger)
    db_session.commit()


def test_auth_config_and_registration_gate(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    resp = client.get("/api/auth/config")
    assert resp.status_code == 200
    assert resp.json() == {"allow_registration": True}

    disabled_settings = test_settings.model_copy(update={"ALLOW_REGISTRATION": False})
    app.dependency_overrides[get_settings] = lambda: disabled_settings

    resp_disabled = client.get("/api/auth/config")
    assert resp_disabled.status_code == 200
    assert resp_disabled.json() == {"allow_registration": False}

    register_resp = client.post(
        "/api/auth/register",
        json={
            "username": "blocked_user",
            "email": "blocked@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert register_resp.status_code == 403
    assert "set-cookie" not in {k.lower() for k in register_resp.headers}
    assert db_session.scalar(select(func.count(User.id))) == 0

    # Existing users can still log in while ALLOW_REGISTRATION=false
    app.dependency_overrides[get_settings] = lambda: test_settings
    created = client.post(
        "/api/auth/register",
        json={
            "username": "existing_user",
            "email": "existing@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert created.status_code == 201
    client.post("/api/auth/logout")

    app.dependency_overrides[get_settings] = lambda: disabled_settings
    blocked_second = client.post(
        "/api/auth/register",
        json={
            "username": "second_blocked",
            "email": "second_blocked@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert blocked_second.status_code == 403
    assert db_session.scalar(select(func.count(User.id))) == 1

    existing_login = client.post(
        "/api/auth/login",
        json={"username": "existing_user", "password": "StrongPassword123!"},
    )
    assert existing_login.status_code == 200
    assert existing_login.json()["username"] == "existing_user"


def test_register_login_me_logout_and_proxy_cookie_flags(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    # Plain HTTP registration -> HttpOnly, SameSite=lax, NOT Secure
    reg = client.post(
        "/api/auth/register",
        json={
            "username": "alice",
            "email": "Alice@Example.com",
            "password": "SuperSecretPassword1!",
        },
    )
    assert reg.status_code == 201
    data = reg.json()
    assert data["username"] == "alice"
    assert data["email"] == "alice@example.com"
    assert "password" not in data
    assert "password_hash" not in data

    set_cookie_http = reg.headers.get("set-cookie", "")
    assert f"{test_settings.COOKIE_NAME}=" in set_cookie_http
    assert "httponly" in set_cookie_http.lower()
    assert "samesite=lax" in set_cookie_http.lower()
    assert "; secure" not in set_cookie_http.lower()

    # Password stored as Argon2 hash, never plaintext
    db_user = db_session.scalar(select(User).where(User.username == "alice"))
    assert db_user is not None
    assert db_user.password_hash.startswith("$argon2")
    assert "SuperSecretPassword1!" not in db_user.password_hash

    # Duplicate registration fails with 409 and does not add another user
    dup = client.post(
        "/api/auth/register",
        json={
            "username": "ALICE",
            "email": "other@example.com",
            "password": "AnotherPassword1!",
        },
    )
    assert dup.status_code == 409
    assert db_session.scalar(select(func.count(User.id))) == 1

    # /api/auth/me works via cookie
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "alice"

    # Logout clears session cookie
    logout_resp = client.post("/api/auth/logout")
    assert logout_resp.status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    # Login behind reverse proxy with X-Forwarded-Proto: https -> Secure flag set
    proxy_login = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-Proto": "https, http"},
        json={"username": "ALICE@EXAMPLE.COM", "password": "SuperSecretPassword1!"},
    )
    assert proxy_login.status_code == 200
    set_cookie_https = proxy_login.headers.get("set-cookie", "")
    assert "httponly" in set_cookie_https.lower()
    assert "samesite=lax" in set_cookie_https.lower()
    assert "secure" in set_cookie_https.lower()


def test_invalid_and_expired_tokens_rejected(
    client: TestClient,
    test_settings: Settings,
) -> None:
    assert client.get("/api/auth/me").status_code == 401

    client.cookies.set(test_settings.COOKIE_NAME, "not-a-valid-jwt")
    assert client.get("/api/auth/me").status_code == 401

    expired_token = jwt.encode(
        {
            "sub": "1",
            "type": "access",
            "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
        },
        test_settings.SECRET_KEY,
        algorithm=test_settings.JWT_ALGORITHM,
    )
    client.cookies.set(test_settings.COOKIE_NAME, expired_token)
    assert client.get("/api/auth/me").status_code == 401


def test_login_rate_limiting(client: TestClient, test_settings: Settings) -> None:
    client.post(
        "/api/auth/register",
        json={
            "username": "ratelimit_user",
            "email": "ratelimit@example.com",
            "password": "CorrectPassword123!",
        },
    )
    client.post("/api/auth/logout")

    for _ in range(test_settings.LOGIN_RATE_LIMIT_ATTEMPTS):
        resp = client.post(
            "/api/auth/login",
            json={"username": "ratelimit_user", "password": "WrongPassword!"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/api/auth/login",
        json={"username": "ratelimit_user", "password": "CorrectPassword123!"},
    )
    assert blocked.status_code == 429


def test_password_update_and_refusal(client: TestClient) -> None:
    client.post(
        "/api/auth/register",
        json={
            "username": "pwd_user",
            "email": "pwd@example.com",
            "password": "InitialPassword1!",
        },
    )

    # Wrong current password -> 400 and password unchanged
    bad = client.put(
        "/api/users/password",
        json={"current_password": "WrongPassword1!", "new_password": "NewPassword2!"},
    )
    assert bad.status_code == 400

    # Correct current password -> 200
    good = client.put(
        "/api/users/password",
        json={"current_password": "InitialPassword1!", "new_password": "NewPassword2!"},
    )
    assert good.status_code == 200

    client.post("/api/auth/logout")
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "pwd_user", "password": "InitialPassword1!"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "pwd_user", "password": "NewPassword2!"},
        ).status_code
        == 200
    )


def test_export_isolation_and_cascading_account_deletion(
    client: TestClient,
    db_session: Session,
) -> None:
    # Create User A
    reg_a = client.post(
        "/api/auth/register",
        json={
            "username": "user_a",
            "email": "a@example.com",
            "password": "PasswordA123!",
        },
    )
    assert reg_a.status_code == 201
    user_a_id = reg_a.json()["id"]
    client.post("/api/auth/logout")

    # Create User B
    reg_b = client.post(
        "/api/auth/register",
        json={
            "username": "user_b",
            "email": "b@example.com",
            "password": "PasswordB123!",
        },
    )
    assert reg_b.status_code == 201
    user_b_id = reg_b.json()["id"]
    client.post("/api/auth/logout")

    # Populate all 5 financial tables for BOTH users
    _seed_user_financial_records(db_session, user_a_id, "Alpha")
    _seed_user_financial_records(db_session, user_b_id, "Beta")

    # Authenticate as User A and export JSON
    login_a = client.post(
        "/api/auth/login",
        json={"username": "user_a", "password": "PasswordA123!"},
    )
    assert login_a.status_code == 200

    export_json_resp = client.get("/api/users/export?format=json")
    assert export_json_resp.status_code == 200
    assert "application/json" in export_json_resp.headers["content-type"]
    exported = export_json_resp.json()
    assert exported["user"]["id"] == user_a_id
    assert len(exported["debt_accounts"]) == 1
    assert exported["debt_accounts"][0]["name"] == "Alpha Visa"
    assert len(exported["debt_payments"]) == 1
    assert len(exported["asset_accounts"]) == 1
    assert exported["asset_accounts"][0]["name"] == "Alpha Checking"
    assert len(exported["scheduled_cashflows"]) == 1
    assert len(exported["cashflow_ledger"]) == 1
    assert "Beta" not in export_json_resp.text

    # Export CSV as User A
    export_csv_resp = client.get("/api/users/export?format=csv")
    assert export_csv_resp.status_code == 200
    assert "text/csv" in export_csv_resp.headers["content-type"]
    rows = list(csv.DictReader(io.StringIO(export_csv_resp.text)))
    assert len(rows) == 5
    assert {row["record_type"] for row in rows} == {
        "debt_account",
        "debt_payment",
        "asset_account",
        "scheduled_cashflow",
        "cashflow_ledger",
    }
    assert "Beta" not in export_csv_resp.text

    # Delete User A -> cascades all User A data, preserves User B data
    del_resp = client.delete("/api/users/me")
    assert del_resp.status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    db_session.expire_all()
    assert db_session.get(User, user_a_id) is None
    assert db_session.scalar(select(func.count(DebtAccount.id)).where(DebtAccount.user_id == user_a_id)) == 0
    assert db_session.scalar(select(func.count(DebtPayment.id)).where(DebtPayment.user_id == user_a_id)) == 0
    assert db_session.scalar(select(func.count(AssetAccount.id)).where(AssetAccount.user_id == user_a_id)) == 0
    assert db_session.scalar(select(func.count(ScheduledCashflow.id)).where(ScheduledCashflow.user_id == user_a_id)) == 0
    assert db_session.scalar(select(func.count(CashflowLedger.id)).where(CashflowLedger.user_id == user_a_id)) == 0

    # Verify User B's data is 100% untouched
    assert db_session.get(User, user_b_id) is not None
    assert db_session.scalar(select(func.count(DebtAccount.id)).where(DebtAccount.user_id == user_b_id)) == 1
    assert db_session.scalar(select(func.count(DebtPayment.id)).where(DebtPayment.user_id == user_b_id)) == 1
    assert db_session.scalar(select(func.count(AssetAccount.id)).where(AssetAccount.user_id == user_b_id)) == 1
    assert db_session.scalar(select(func.count(ScheduledCashflow.id)).where(ScheduledCashflow.user_id == user_b_id)) == 1
    assert db_session.scalar(select(func.count(CashflowLedger.id)).where(CashflowLedger.user_id == user_b_id)) == 1


def test_proxy_secure_cookie_flag_across_session_lifecycle(
    client: TestClient,
    test_settings: Settings,
) -> None:
    # Registration with X-Forwarded-Proto: https sets Secure, HttpOnly, SameSite=lax
    reg = client.post(
        "/api/auth/register",
        headers={"X-Forwarded-Proto": "https"},
        json={
            "username": "proxy_cookie_user",
            "email": "proxy_cookie@example.com",
            "password": "InitialPassword123!",
        },
    )
    assert reg.status_code == 201
    reg_cookie_raw = reg.headers.get("set-cookie", "")
    reg_cookie = reg_cookie_raw.lower()
    assert f"{test_settings.COOKIE_NAME}=" in reg_cookie
    assert "httponly" in reg_cookie
    assert "samesite=lax" in reg_cookie
    assert "; secure" in reg_cookie

    # Standards-compliant HTTP client refuses to send a Secure cookie over plain http://
    assert client.get("/api/auth/me").status_code == 401

    # Extract session token as a TLS-terminating proxy forwards it to the origin
    token = reg.cookies.get(test_settings.COOKIE_NAME)
    assert token is not None

    # Password rotation behind HTTPS proxy preserves Secure flag on rotated cookie
    pwd = client.put(
        "/api/users/password",
        headers={
            "X-Forwarded-Proto": "https",
            "Cookie": f"{test_settings.COOKIE_NAME}={token}",
        },
        json={
            "current_password": "InitialPassword123!",
            "new_password": "RotatedPassword456!",
        },
    )
    assert pwd.status_code == 200
    pwd_cookie = pwd.headers.get("set-cookie", "").lower()
    assert "httponly" in pwd_cookie
    assert "; secure" in pwd_cookie

    # Logout behind HTTPS proxy clears cookie with Secure flag
    logout = client.post(
        "/api/auth/logout",
        headers={"X-Forwarded-Proto": "https"},
    )
    assert logout.status_code == 200
    logout_cookie = logout.headers.get("set-cookie", "").lower()
    assert "; secure" in logout_cookie

    # Explicit X-Forwarded-Proto: http overrides CF-Visitor https -> NOT Secure
    http_login = client.post(
        "/api/auth/login",
        headers={
            "X-Forwarded-Proto": "http",
            "CF-Visitor": '{"scheme":"https"}',
        },
        json={"username": "proxy_cookie_user", "password": "RotatedPassword456!"},
    )
    assert http_login.status_code == 200
    http_cookie = http_login.headers.get("set-cookie", "").lower()
    assert "httponly" in http_cookie
    assert "; secure" not in http_cookie
