import base64
from datetime import date
from decimal import Decimal
import hashlib
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.auth import DUMMY_PASSWORD_HASH, hash_password, reset_all_rate_limiters
from app.config import Settings, get_settings
from app.database import get_db
from app.main import create_app
from app.models import AssetAccount, CashflowLedger, DebtAccount, DebtPayment, User
from app.services.crypto_service import (
    CredentialDecryptionError,
    _derive_v1_fernet_key,
    decrypt_secret,
    encrypt_secret,
)
from app.services.ledger_service import find_linked_debt_payment


def test_register_rate_limiting(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    for idx in range(test_settings.REGISTER_RATE_LIMIT_ATTEMPTS):
        resp = client.post(
            "/api/auth/register",
            json={
                "username": f"reg_user_{idx}",
                "email": f"reg_user_{idx}@example.com",
                "password": "StrongPassword123!",
            },
        )
        assert resp.status_code == 201

    blocked = client.post(
        "/api/auth/register",
        json={
            "username": "reg_user_overflow",
            "email": "reg_user_overflow@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert blocked.status_code == 429
    assert db_session.scalar(select(func.count(User.id))) == test_settings.REGISTER_RATE_LIMIT_ATTEMPTS


def test_password_change_rate_limiting(
    client: TestClient,
    test_settings: Settings,
) -> None:
    reg = client.post(
        "/api/auth/register",
        json={
            "username": "pw_limit_user",
            "email": "pw_limit@example.com",
            "password": "InitialPassword123!",
        },
    )
    assert reg.status_code == 201

    for _ in range(test_settings.PASSWORD_CHANGE_RATE_LIMIT_ATTEMPTS):
        bad = client.put(
            "/api/users/password",
            json={
                "current_password": "WrongPassword123!",
                "new_password": "NewPassword456!",
            },
        )
        assert bad.status_code == 400

    blocked = client.put(
        "/api/users/password",
        json={
            "current_password": "InitialPassword123!",
            "new_password": "NewPassword456!",
        },
    )
    assert blocked.status_code == 429


def test_case_insensitive_unique_user_indexes_and_integrity_error_race(
    client: TestClient,
    db_session: Session,
) -> None:
    u1 = User(
        username="Alice",
        email="Alice@Example.com",
        password_hash=hash_password("StrongPassword123!"),
    )
    db_session.add(u1)
    db_session.commit()

    # Case-variant username rejected at database layer
    db_session.add(
        User(
            username="alice",
            email="other@example.com",
            password_hash=hash_password("StrongPassword123!"),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Case-variant email rejected at database layer
    db_session.add(
        User(
            username="bob",
            email="ALICE@EXAMPLE.COM",
            password_hash=hash_password("StrongPassword123!"),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Simulated concurrent race where pre-check misses but DB unique index raises IntegrityError
    with patch("sqlalchemy.orm.Session.scalar", return_value=None):
        race_resp = client.post(
            "/api/auth/register",
            json={
                "username": "aLiCe",
                "email": "fresh@example.com",
                "password": "StrongPassword123!",
            },
        )
    assert race_resp.status_code == 409


def test_login_always_runs_argon2_for_unknown_user(client: TestClient) -> None:
    with patch("app.routers.auth.verify_password", return_value=False) as mock_verify:
        resp = client.post(
            "/api/auth/login",
            json={"username": "nonexistent_user", "password": "SomePassword123!"},
        )
    assert resp.status_code == 401
    mock_verify.assert_called_once_with("SomePassword123!", DUMMY_PASSWORD_HASH)


def test_spa_csp_permissions_policy_and_conditional_hsts(
    tmp_path: Path,
    test_db_engine: Engine,
    test_settings: Settings,
) -> None:
    inline_script = "window.__theme = 'dark';"
    expected_hash = base64.b64encode(
        hashlib.sha256(inline_script.encode("utf-8")).digest()
    ).decode("ascii")

    static_dir = tmp_path / "static"
    static_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text(
        f"<!doctype html><html><head><script>{inline_script}</script></head><body>SPA</body></html>",
        encoding="utf-8",
    )

    spa_app = create_app(static_dir=static_dir)
    TestingSessionLocal = sessionmaker(
        bind=test_db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    reset_all_rate_limiters()
    spa_app.dependency_overrides[get_db] = override_get_db
    spa_app.dependency_overrides[get_settings] = lambda: test_settings
    try:
        with TestClient(spa_app) as test_client:
            http_spa = test_client.get("/")
            assert http_spa.status_code == 200
            csp = http_spa.headers.get("content-security-policy", "")
            assert "default-src 'self'" in csp
            assert f"script-src 'self' 'sha256-{expected_hash}'" in csp
            assert "style-src 'self' 'unsafe-inline'" in csp
            assert "object-src 'none'" in csp
            assert "frame-ancestors 'none'" in csp
            assert "camera=()" in http_spa.headers.get("permissions-policy", "")
            assert "strict-transport-security" not in {k.lower() for k in http_spa.headers}

            https_spa = test_client.get("/", headers={"X-Forwarded-Proto": "https"})
            assert https_spa.status_code == 200
            assert "max-age=31536000" in https_spa.headers.get("strict-transport-security", "")

            api_resp = test_client.get("/api/auth/config", headers={"X-Forwarded-Proto": "https"})
            assert api_resp.status_code == 200
            assert api_resp.headers.get("content-security-policy") == "default-src 'none'; frame-ancestors 'none'"
            assert "max-age=31536000" in api_resp.headers.get("strict-transport-security", "")

            docs_resp = test_client.get("/docs")
            assert docs_resp.status_code == 200
            assert "content-security-policy" not in {k.lower() for k in docs_resp.headers}
    finally:
        spa_app.dependency_overrides.clear()
        reset_all_rate_limiters()


def test_crypto_v2_pbkdf2_user_binding_rotation_and_v1_fallback() -> None:
    secret = "smtp-relay-password-!234"
    key_v1 = "legacy-secret-key-at-least-32-bytes-long"
    key_v2 = "dedicated-smtp-encryption-key-32bytes-new"

    ct1 = encrypt_secret(secret, key_v2, user_id=7)
    ct2 = encrypt_secret(secret, key_v2, user_id=7)
    assert ct1.startswith("v2$")
    assert ct1 != ct2  # Unique per-record random salt
    assert decrypt_secret(ct1, key_v2, user_id=7) == secret

    # Wrong user_id must fail even with the correct key
    with pytest.raises(CredentialDecryptionError):
        decrypt_secret(ct1, key_v2, user_id=8)
    with pytest.raises(CredentialDecryptionError):
        decrypt_secret(ct1, key_v2, user_id=None)

    # Rotation via fallback_keys decrypts v2 ciphertext encrypted under previous key
    rotated_key = "rotated-smtp-encryption-key-32bytes-newer"
    assert decrypt_secret(ct1, rotated_key, fallback_keys=[key_v2], user_id=7) == secret

    # Backwards-compatible v1 fallback decryption
    legacy_v1_token = Fernet(_derive_v1_fernet_key(key_v1)).encrypt(secret.encode("utf-8")).decode("ascii")
    assert decrypt_secret(legacy_v1_token, key_v1, user_id=7) == secret
    assert decrypt_secret(legacy_v1_token, key_v2, fallback_keys=[key_v1], user_id=7) == secret

    # Settings.smtp_encryption_keys prioritizes dedicated key + fallbacks + SECRET_KEY
    cfg = Settings(
        SECRET_KEY=key_v1,
        SMTP_ENCRYPTION_KEY=rotated_key,
        SMTP_ENCRYPTION_FALLBACK_KEYS=f"{key_v2}, {key_v1}",
    )
    assert cfg.smtp_encryption_keys == [rotated_key, key_v2, key_v1]


def test_find_linked_debt_payment_fallback_guards(db_session: Session) -> None:
    user = User(
        username="ledger_guard",
        email="ledger_guard@example.com",
        password_hash=hash_password("StrongPassword123!"),
    )
    db_session.add(user)
    db_session.flush()

    checking = AssetAccount(
        user_id=user.id, name="Checking", account_type="checking", balance=Decimal("2000.00")
    )
    savings = AssetAccount(
        user_id=user.id, name="Savings", account_type="savings", balance=Decimal("2000.00")
    )
    debt = DebtAccount(
        user_id=user.id,
        name="Visa",
        category="credit_card",
        balance=Decimal("1000.00"),
        apr=Decimal("19.990"),
        min_payment=Decimal("50.00"),
        due_day=15,
    )
    db_session.add_all([checking, savings, debt])
    db_session.flush()

    # 1. Payment already referenced by another ledger entry must NEVER be matched
    referenced_payment = DebtPayment(
        debt_account_id=debt.id,
        user_id=user.id,
        source_asset_id=checking.id,
        entry_type="payment",
        amount=Decimal("100.00"),
        payment_date=date(2026, 12, 1),
        note="Posted from ledger: Visa Payment",
    )
    db_session.add(referenced_payment)
    db_session.flush()

    owner_ledger = CashflowLedger(
        user_id=user.id,
        asset_account_id=checking.id,
        linked_debt_id=debt.id,
        linked_payment_id=referenced_payment.id,
        title="Visa Payment",
        flow_type="debit",
        amount=Decimal("100.00"),
        posted_date=date(2026, 12, 1),
    )
    orphan_ledger = CashflowLedger(
        user_id=user.id,
        asset_account_id=checking.id,
        linked_debt_id=debt.id,
        linked_payment_id=None,
        title="Visa Payment",
        flow_type="debit",
        amount=Decimal("100.00"),
        posted_date=date(2026, 12, 1),
    )
    db_session.add_all([owner_ledger, orphan_ledger])
    db_session.flush()

    found_p, found_d = find_linked_debt_payment(db_session, orphan_ledger, user.id)
    assert found_p is None and found_d is None

    # 2. Unreferenced payment from a DIFFERENT source asset must NOT be matched
    other_asset_payment = DebtPayment(
        debt_account_id=debt.id,
        user_id=user.id,
        source_asset_id=savings.id,
        entry_type="payment",
        amount=Decimal("100.00"),
        payment_date=date(2026, 12, 1),
        note="Posted from ledger: Visa Payment",
    )
    db_session.add(other_asset_payment)
    db_session.flush()
    found_p, found_d = find_linked_debt_payment(db_session, orphan_ledger, user.id)
    assert found_p is None and found_d is None

    # 3. Unrelated manual payment (different note) must NOT be matched
    manual_payment = DebtPayment(
        debt_account_id=debt.id,
        user_id=user.id,
        source_asset_id=None,
        entry_type="payment",
        amount=Decimal("100.00"),
        payment_date=date(2026, 12, 1),
        note="Paid directly on issuer portal",
    )
    db_session.add(manual_payment)
    db_session.flush()
    found_p, found_d = find_linked_debt_payment(db_session, orphan_ledger, user.id)
    assert found_p is None and found_d is None

    # 4. Unambiguous single legacy payment (source_asset_id=None + matching ledger note) matches
    legacy_payment_1 = DebtPayment(
        debt_account_id=debt.id,
        user_id=user.id,
        source_asset_id=None,
        entry_type="payment",
        amount=Decimal("100.00"),
        payment_date=date(2026, 12, 1),
        note="Posted from ledger: Visa Payment",
    )
    db_session.add(legacy_payment_1)
    db_session.flush()
    found_p, found_d = find_linked_debt_payment(db_session, orphan_ledger, user.id)
    assert found_p is not None and found_p.id == legacy_payment_1.id
    assert found_d is not None and found_d.id == debt.id

    # 5. Ambiguous duplicate legacy payments refuse match rather than guessing
    legacy_payment_2 = DebtPayment(
        debt_account_id=debt.id,
        user_id=user.id,
        source_asset_id=None,
        entry_type="payment",
        amount=Decimal("100.00"),
        payment_date=date(2026, 12, 1),
        note="Posted from ledger: Visa Payment",
    )
    db_session.add(legacy_payment_2)
    db_session.flush()
    found_p, found_d = find_linked_debt_payment(db_session, orphan_ledger, user.id)
    assert found_p is None and found_d is None
