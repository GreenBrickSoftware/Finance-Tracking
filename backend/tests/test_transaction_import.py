from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import resolve_api_token_access
from app.models import AuditLog, CashflowLedger
from app.schemas import ApiTokenScope


def _register(
    client: TestClient,
    username: str,
    email: str,
    password: str = "StrongPassword123!",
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
    password: str = "StrongPassword123!",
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


def _create_asset(
    client: TestClient,
    name: str = "Primary Checking",
    account_type: str = "checking",
    balance: float = 1000.00,
) -> dict[str, Any]:
    resp = client.post(
        "/api/assets",
        json={"name": name, "account_type": account_type, "balance": balance},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_import_credits_and_debits_updates_balance_and_records_audit(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "imp_owner", "imp_owner@example.com")
    asset = _create_asset(client, name="Primary Checking", balance=1000.00)
    asset_id = asset["id"]

    resp = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json={
            "apply_to_balance": True,
            "transactions": [
                {
                    "title": "  Payroll Direct Deposit  ",
                    "transaction_type": "credit",
                    "amount": 250.00,
                    "posted_date": "2026-12-01",
                },
                {
                    "title": "Electric Utility",
                    "transaction_type": "debit",
                    "amount": 42.25,
                    "posted_date": "2026-12-02",
                },
                {
                    "title": "Corner Bakery",
                    "transaction_type": "debit",
                    "amount": 32.25,
                    "posted_date": "2026-12-03",
                },
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported_count"] == 3
    assert body["skipped_duplicate_count"] == 0
    assert body["net_balance_change"] == 175.5
    assert body["account"]["id"] == asset_id
    assert body["account"]["balance"] == 1175.5

    db_session.expire_all()
    rows = list(
        db_session.scalars(
            select(CashflowLedger)
            .where(CashflowLedger.asset_account_id == asset_id)
            .order_by(CashflowLedger.posted_date.asc(), CashflowLedger.id.asc())
        )
    )
    assert len(rows) == 3
    assert [r.title for r in rows] == [
        "Payroll Direct Deposit",
        "Electric Utility",
        "Corner Bakery",
    ]
    assert [r.flow_type for r in rows] == ["deposit", "debit", "debit"]
    assert [r.amount for r in rows] == [
        Decimal("250.00"),
        Decimal("42.25"),
        Decimal("32.25"),
    ]
    assert [r.posted_date for r in rows] == [
        date(2026, 12, 1),
        date(2026, 12, 2),
        date(2026, 12, 3),
    ]
    assert all(r.user_id == owner["id"] for r in rows)
    assert all(r.is_recurring is False for r in rows)
    assert all(r.is_reversed is False for r in rows)

    # Register listing reflects all imported transactions cleanly.
    list_resp = client.get(f"/api/assets/{asset_id}/transactions")
    assert list_resp.status_code == 200, list_resp.text
    list_body = list_resp.json()
    assert list_body["total_count"] == 3
    assert list_body["current_balance"] == 1175.5
    assert list_body["starting_balance"] == 1000.0

    # Single audit entry recorded for the batch import.
    audits = list(
        db_session.scalars(
            select(AuditLog)
            .where(
                AuditLog.workspace_owner_id == owner["id"],
                AuditLog.action == "transaction.created",
                AuditLog.entity_type == "asset",
                AuditLog.entity_id == asset_id,
            )
            .order_by(AuditLog.id.asc())
        )
    )
    assert len(audits) == 1
    assert (
        audits[0].summary
        == "Imported 3 register transaction(s) into 'Primary Checking' (0 duplicates skipped)"
    )


def test_import_apply_to_balance_false_preserves_reconciled_balance(
    client: TestClient,
    db_session: Session,
) -> None:
    _register(client, "hist_owner", "hist_owner@example.com")
    asset = _create_asset(client, name="Reconciled Checking", balance=2500.00)
    asset_id = asset["id"]

    resp = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json={
            "apply_to_balance": False,
            "transactions": [
                {
                    "title": "Historical Bonus",
                    "transaction_type": "credit",
                    "amount": 500.00,
                    "posted_date": "2026-10-15",
                },
                {
                    "title": "Historical Rent",
                    "transaction_type": "debit",
                    "amount": 125.00,
                    "posted_date": "2026-10-20",
                },
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported_count"] == 2
    assert body["skipped_duplicate_count"] == 0
    assert body["net_balance_change"] == 0.0
    assert body["account"]["balance"] == 2500.0

    get_resp = client.get(f"/api/assets/{asset_id}")
    assert get_resp.status_code == 200, get_resp.text
    assert get_resp.json()["balance"] == 2500.0

    db_session.expire_all()
    rows = list(
        db_session.scalars(
            select(CashflowLedger).where(CashflowLedger.asset_account_id == asset_id)
        )
    )
    assert len(rows) == 2


def test_import_duplicate_skipping_existing_within_batch_and_reversed(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "dup_owner", "dup_owner@example.com")
    asset = _create_asset(client, name="Daily Checking", balance=500.00)
    asset_id = asset["id"]

    # Seed an existing non-reversed transaction (balance becomes 493.50).
    seed_resp = client.post(
        f"/api/assets/{asset_id}/transactions",
        json={
            "transaction_type": "debit",
            "amount": 6.50,
            "description": "Coffee Shop",
            "posted_date": "2026-12-01",
        },
    )
    assert seed_resp.status_code == 201, seed_resp.text

    # Seed and reverse another transaction (balance returns to 493.50).
    to_reverse = client.post(
        f"/api/assets/{asset_id}/transactions",
        json={
            "transaction_type": "debit",
            "amount": 20.00,
            "description": "Reversed Bill",
            "posted_date": "2026-12-02",
        },
    )
    assert to_reverse.status_code == 201, to_reverse.text
    rev_id = to_reverse.json()["transaction"]["id"]
    rev_resp = client.post(
        f"/api/cashflows/ledger/{rev_id}/reverse",
        json={"posted_date": "2026-12-02"},
    )
    assert rev_resp.status_code == 200, rev_resp.text

    # Import a batch exercising all duplicate matching rules:
    # 1. Case-insensitive match against existing DB row -> skipped
    # 2. New row "Grocery Store" debit -> imported (-50.00)
    # 3. Same-batch case-insensitive duplicate "GROCERY STORE" -> skipped
    # 4. Same-batch duplicate with skip_if_duplicate=False -> imported (-50.00)
    # 5. Same title/date/amount but different flow_type (credit) -> imported (+50.00)
    # 6. Matches only a reversed row -> imported (-20.00)
    import_resp = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json={
            "apply_to_balance": True,
            "transactions": [
                {
                    "title": "coffee shop",
                    "transaction_type": "debit",
                    "amount": 6.50,
                    "posted_date": "2026-12-01",
                    "skip_if_duplicate": True,
                },
                {
                    "title": "Grocery Store",
                    "transaction_type": "debit",
                    "amount": 50.00,
                    "posted_date": "2026-12-03",
                    "skip_if_duplicate": True,
                },
                {
                    "title": "GROCERY STORE",
                    "transaction_type": "debit",
                    "amount": 50.00,
                    "posted_date": "2026-12-03",
                    "skip_if_duplicate": True,
                },
                {
                    "title": "Grocery Store",
                    "transaction_type": "debit",
                    "amount": 50.00,
                    "posted_date": "2026-12-03",
                    "skip_if_duplicate": False,
                },
                {
                    "title": "Grocery Store",
                    "transaction_type": "credit",
                    "amount": 50.00,
                    "posted_date": "2026-12-03",
                    "skip_if_duplicate": True,
                },
                {
                    "title": "Reversed Bill",
                    "transaction_type": "debit",
                    "amount": 20.00,
                    "posted_date": "2026-12-02",
                    "skip_if_duplicate": True,
                },
            ],
        },
    )
    assert import_resp.status_code == 200, import_resp.text
    body = import_resp.json()
    assert body["imported_count"] == 4
    assert body["skipped_duplicate_count"] == 2
    assert body["net_balance_change"] == -70.0
    assert body["account"]["balance"] == 423.5

    db_session.expire_all()
    audits = list(
        db_session.scalars(
            select(AuditLog).where(
                AuditLog.workspace_owner_id == owner["id"],
                AuditLog.action == "transaction.created",
                AuditLog.entity_type == "asset",
                AuditLog.entity_id == asset_id,
            )
        )
    )
    assert len(audits) == 1
    assert (
        audits[0].summary
        == "Imported 4 register transaction(s) into 'Daily Checking' (2 duplicates skipped)"
    )


def test_import_read_only_forbidden_full_member_allowed_and_tenant_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "role_owner", "role_owner@example.com")
    asset = _create_asset(client, name="Shared Checking", balance=1000.00)
    asset_id = asset["id"]

    # Create read_only and full workspace members.
    ro_resp = client.post(
        "/api/users/members",
        json={
            "username": "ro_viewer",
            "email": "ro_viewer@example.com",
            "password": "MemberPassword1!",
            "role": "read_only",
        },
    )
    assert ro_resp.status_code == 201, ro_resp.text

    full_resp = client.post(
        "/api/users/members",
        json={
            "username": "full_editor",
            "email": "full_editor@example.com",
            "password": "MemberPassword1!",
            "role": "full",
        },
    )
    assert full_resp.status_code == 201, full_resp.text

    sample_payload = {
        "apply_to_balance": True,
        "transactions": [
            {
                "title": "Shared Deposit",
                "transaction_type": "credit",
                "amount": 100.00,
                "posted_date": "2026-12-05",
            }
        ],
    }

    # read_only gets 403 Forbidden with zero DB side effects.
    _login(client, "ro_viewer", "MemberPassword1!")
    ro_import = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json=sample_payload,
    )
    assert ro_import.status_code == 403, ro_import.text

    db_session.expire_all()
    assert (
        len(
            list(
                db_session.scalars(
                    select(CashflowLedger).where(
                        CashflowLedger.asset_account_id == asset_id
                    )
                )
            )
        )
        == 0
    )

    # full member succeeds and writes under workspace owner's scope.
    _login(client, "full_editor", "MemberPassword1!")
    full_import = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json=sample_payload,
    )
    assert full_import.status_code == 200, full_import.text
    assert full_import.json()["imported_count"] == 1
    assert full_import.json()["account"]["balance"] == 1100.0

    db_session.expire_all()
    rows = list(
        db_session.scalars(
            select(CashflowLedger).where(CashflowLedger.asset_account_id == asset_id)
        )
    )
    assert len(rows) == 1
    assert rows[0].user_id == owner["id"]

    # Another independent workspace owner cannot import into this asset (404).
    _logout(client)
    _register(client, "other_owner", "other_owner@example.com")
    other_import = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json=sample_payload,
    )
    assert other_import.status_code == 404, other_import.text


def test_import_validation_bounds_max_rows_empty_amount_and_title(
    client: TestClient,
    db_session: Session,
) -> None:
    _register(client, "bounds_owner", "bounds_owner@example.com")
    asset = _create_asset(client, name="Bounds Checking", balance=1000.00)
    asset_id = asset["id"]

    # Empty list -> 422
    empty_resp = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json={"transactions": []},
    )
    assert empty_resp.status_code == 422

    # Over max_length (501 rows) -> 422 with zero DB side effects
    over_max_rows = [
        {
            "title": f"Overflow Row {i}",
            "transaction_type": "credit",
            "amount": 1.00,
            "posted_date": "2026-12-01",
        }
        for i in range(501)
    ]
    over_resp = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json={"transactions": over_max_rows},
    )
    assert over_resp.status_code == 422

    # Invalid amounts (0, negative, sub-cent rounding to 0, above max) and blank title -> 422
    for invalid_item in (
        {
            "title": "Zero Amount",
            "transaction_type": "debit",
            "amount": 0,
            "posted_date": "2026-12-01",
        },
        {
            "title": "Negative Amount",
            "transaction_type": "debit",
            "amount": -10.00,
            "posted_date": "2026-12-01",
        },
        {
            "title": "Sub-cent Amount",
            "transaction_type": "debit",
            "amount": 0.001,
            "posted_date": "2026-12-01",
        },
        {
            "title": "Over Max Amount",
            "transaction_type": "credit",
            "amount": 1000000000.00,
            "posted_date": "2026-12-01",
        },
        {
            "title": "   ",
            "transaction_type": "debit",
            "amount": 5.00,
            "posted_date": "2026-12-01",
        },
    ):
        bad_resp = client.post(
            f"/api/assets/{asset_id}/transactions/import",
            json={"transactions": [invalid_item]},
        )
        assert bad_resp.status_code == 422, f"Expected 422 for {invalid_item}"

    db_session.expire_all()
    assert (
        len(
            list(
                db_session.scalars(
                    select(CashflowLedger).where(
                        CashflowLedger.asset_account_id == asset_id
                    )
                )
            )
        )
        == 0
    )

    # Exactly 500 rows -> 200 OK
    exact_max_rows = [
        {
            "title": f"Valid Row {i}",
            "transaction_type": "credit",
            "amount": 1.00,
            "posted_date": "2026-12-01",
        }
        for i in range(500)
    ]
    ok_resp = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        json={"transactions": exact_max_rows, "apply_to_balance": True},
    )
    assert ok_resp.status_code == 200, ok_resp.text
    body = ok_resp.json()
    assert body["imported_count"] == 500
    assert body["skipped_duplicate_count"] == 0
    assert body["net_balance_change"] == 500.0
    assert body["account"]["balance"] == 1500.0


def test_import_api_token_scope_requires_write_assets(
    client: TestClient,
) -> None:
    assert resolve_api_token_access("POST", "/api/assets/42/transactions/import") == (
        True,
        ApiTokenScope.write_assets,
    )

    _register(client, "tok_imp_owner", "tok_imp_owner@example.com")
    asset = _create_asset(client, name="Token Checking", balance=200.00)
    asset_id = asset["id"]

    read_tok_resp = client.post(
        "/api/users/tokens",
        json={"name": "Assets Reader", "scopes": ["read:assets"], "expires_in_days": 7},
    )
    assert read_tok_resp.status_code == 201, read_tok_resp.text
    read_token = read_tok_resp.json()["token"]

    write_tok_resp = client.post(
        "/api/users/tokens",
        json={"name": "Assets Writer", "scopes": ["write:assets"], "expires_in_days": 7},
    )
    assert write_tok_resp.status_code == 201, write_tok_resp.text
    write_token = write_tok_resp.json()["token"]

    _logout(client)

    payload = {
        "transactions": [
            {
                "title": "API Imported Deposit",
                "transaction_type": "credit",
                "amount": 75.00,
                "posted_date": "2026-12-10",
            }
        ]
    }

    denied = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        headers={"Authorization": f"Bearer {read_token}"},
        json=payload,
    )
    assert denied.status_code == 403, denied.text

    allowed = client.post(
        f"/api/assets/{asset_id}/transactions/import",
        headers={"Authorization": f"Bearer {write_token}"},
        json=payload,
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["imported_count"] == 1
    assert allowed.json()["account"]["balance"] == 275.0
