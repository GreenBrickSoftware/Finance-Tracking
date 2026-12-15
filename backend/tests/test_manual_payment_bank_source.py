from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.database import create_db_engine, init_db


def _register(client: TestClient, username: str, email: str) -> None:
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 201


def _login(client: TestClient, username: str) -> None:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 200


def _create_asset(
    client: TestClient,
    name: str,
    account_type: str = "checking",
    balance: float = 2000.00,
) -> dict:
    resp = client.post(
        "/api/assets",
        json={"name": name, "account_type": account_type, "balance": balance},
    )
    assert resp.status_code == 201
    return resp.json()


def _create_debt(
    client: TestClient,
    name: str,
    balance: float = 1500.00,
    category: str = "credit_card",
    apr: float = 19.99,
    min_payment: float = 50.00,
) -> dict:
    resp = client.post(
        "/api/debts",
        json={
            "name": name,
            "category": category,
            "balance": balance,
            "apr": apr,
            "min_payment": min_payment,
            "due_day": 15,
        },
    )
    assert resp.status_code == 201
    return resp.json()


def test_manual_debt_payment_with_bank_source_updates_debt_bank_and_register(
    client: TestClient,
) -> None:
    _register(client, "bank_pay_user", "bank_pay@example.com")
    checking = _create_asset(client, "Main Checking", "checking", 3000.00)
    card = _create_debt(client, "Sapphire Reserve", 1800.00)

    # Seed an earlier bank deposit so we verify starting_balance & running_balance math across entries.
    dep = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "credit",
            "amount": 500.00,
            "description": "Side Gig Payout",
            "posted_date": "2026-12-01",
        },
    )
    assert dep.status_code == 201
    assert dep.json()["asset_account"]["balance"] == 3500.00

    # 1. Manual debt payment WITH bank account selected and a note
    p1_resp = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 450.25,
            "payment_date": "2026-12-05",
            "note": "December extra payment",
            "source_asset_id": checking["id"],
        },
    )
    assert p1_resp.status_code == 201
    p1 = p1_resp.json()
    assert p1["amount"] == 450.25
    assert p1["source_asset_id"] == checking["id"]
    assert p1["note"] == "December extra payment"

    # Debt balance decreased: 1800.00 - 450.25 = 1349.75
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 1349.75
    # Bank balance decreased: 3500.00 - 450.25 = 3049.75
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 3049.75

    # 2. Second manual debt payment WITH bank account selected and no note
    p2_resp = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 100.00,
            "payment_date": "2026-12-10",
            "source_asset_id": checking["id"],
        },
    )
    assert p2_resp.status_code == 201
    p2 = p2_resp.json()
    assert p2["source_asset_id"] == checking["id"]

    # Debt: 1349.75 - 100.00 = 1249.75; Bank: 3049.75 - 100.00 = 2949.75
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 1249.75
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2949.75

    # Verify Bank Register transactions, running_balance, starting_balance, and non-recurring flags
    reg_resp = client.get(f"/api/assets/{checking['id']}/transactions")
    assert reg_resp.status_code == 200
    reg = reg_resp.json()
    assert reg["current_balance"] == 2949.75
    assert reg["starting_balance"] == 3000.00
    assert reg["total_count"] == 3

    tx_newest, tx_mid, tx_oldest = reg["transactions"]
    assert tx_newest["linked_debt_id"] == card["id"]
    assert tx_newest["linked_payment_id"] == p2["id"]
    assert tx_newest["is_recurring"] is False
    assert tx_newest["scheduled_id"] is None
    assert tx_newest["transaction_type"] == "debit"
    assert tx_newest["flow_type"] == "debit"
    assert tx_newest["amount"] == 100.00
    assert tx_newest["signed_amount"] == -100.00
    assert tx_newest["running_balance"] == 2949.75
    assert "Sapphire Reserve" in tx_newest["description"]

    assert tx_mid["linked_debt_id"] == card["id"]
    assert tx_mid["linked_payment_id"] == p1["id"]
    assert tx_mid["is_recurring"] is False
    assert tx_mid["scheduled_id"] is None
    assert tx_mid["transaction_type"] == "debit"
    assert tx_mid["amount"] == 450.25
    assert tx_mid["signed_amount"] == -450.25
    assert tx_mid["running_balance"] == 3049.75
    assert "Sapphire Reserve" in tx_mid["description"]
    assert "December extra payment" in tx_mid["description"]

    assert tx_oldest["amount"] == 500.00
    assert tx_oldest["running_balance"] == 3500.00


def test_manual_debt_payment_with_breakdown_and_bank_source(client: TestClient) -> None:
    _register(client, "mortgage_bank_user", "mortgage_bank@example.com")
    checking = _create_asset(client, "Bills Checking", "checking", 5000.00)
    mortgage = _create_debt(
        client,
        "Home Mortgage",
        balance=250000.00,
        category="mortgage",
        apr=6.25,
        min_payment=2000.00,
    )

    resp = client.post(
        f"/api/debts/{mortgage['id']}/payments",
        json={
            "amount": 2000.00,
            "principal_amount": 600.00,
            "interest_amount": 1100.00,
            "escrow_amount": 300.00,
            "payment_date": "2026-12-01",
            "note": "Dec mortgage",
            "source_asset_id": checking["id"],
        },
    )
    assert resp.status_code == 201
    pmt = resp.json()
    assert pmt["source_asset_id"] == checking["id"]

    # Only principal ($600) reduces mortgage balance; full $2000 debits bank account
    assert client.get(f"/api/debts/{mortgage['id']}").json()["balance"] == 249400.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 3000.00

    reg = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert reg["starting_balance"] == 5000.00
    assert reg["current_balance"] == 3000.00
    assert reg["total_count"] == 1
    assert reg["transactions"][0]["amount"] == 2000.00
    assert reg["transactions"][0]["running_balance"] == 3000.00
    assert reg["transactions"][0]["is_recurring"] is False

    # Re-allocating P/I split with same $2000 total updates debt balance without changing bank balance
    edit_resp = client.patch(
        f"/api/payments/{pmt['id']}",
        json={
            "amount": 2000.00,
            "principal_amount": 650.00,
            "interest_amount": 1050.00,
            "escrow_amount": 300.00,
        },
    )
    assert edit_resp.status_code == 200
    assert client.get(f"/api/debts/{mortgage['id']}").json()["balance"] == 249350.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 3000.00


def test_manual_debt_payment_without_bank_source_is_backward_compatible(
    client: TestClient,
) -> None:
    _register(client, "no_bank_user", "no_bank@example.com")
    checking = _create_asset(client, "Untouched Checking", "checking", 1200.00)
    debt = _create_debt(client, "Auto Loan", 10000.00, category="auto_loan")

    # Omit source_asset_id completely
    r1 = client.post(
        f"/api/debts/{debt['id']}/payments",
        json={"amount": 250.00, "payment_date": "2026-12-01", "note": "Cash payment"},
    )
    assert r1.status_code == 201
    assert r1.json()["source_asset_id"] is None

    # Explicitly send source_asset_id=None
    r2 = client.post(
        f"/api/debts/{debt['id']}/payments",
        json={
            "amount": 150.00,
            "payment_date": "2026-12-02",
            "source_asset_id": None,
        },
    )
    assert r2.status_code == 201
    assert r2.json()["source_asset_id"] is None

    assert client.get(f"/api/debts/{debt['id']}").json()["balance"] == 9600.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1200.00
    reg = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert reg["total_count"] == 0
    assert reg["starting_balance"] == 1200.00


def test_manual_debt_payment_bank_source_validation_and_tenant_isolation(
    client: TestClient,
) -> None:
    # Alice creates a bank account
    _register(client, "alice_src", "alice_src@example.com")
    alice_bank = _create_asset(client, "Alice Checking", "checking", 4000.00)
    client.post("/api/auth/logout")

    # Bob creates his own bank account and debt
    _register(client, "bob_src", "bob_src@example.com")
    bob_bank = _create_asset(client, "Bob Checking", "checking", 1000.00)
    bob_debt = _create_debt(client, "Bob Card", 900.00)

    # 1. Non-existent asset ID -> 404, zero DB side effects
    r_missing = client.post(
        f"/api/debts/{bob_debt['id']}/payments",
        json={
            "amount": 100.00,
            "payment_date": "2026-12-05",
            "source_asset_id": 999999,
        },
    )
    assert r_missing.status_code == 404

    # 2. Invalid asset ID (0 / negative) -> 422, zero DB side effects
    for bad_id in (0, -5):
        r_bad = client.post(
            f"/api/debts/{bob_debt['id']}/payments",
            json={
                "amount": 100.00,
                "payment_date": "2026-12-05",
                "source_asset_id": bad_id,
            },
        )
        assert r_bad.status_code == 422

    # 3. Non-payment entry_type with source_asset_id -> 422, zero DB side effects
    for entry_type in ("interest_charge", "fee", "adjustment"):
        r_non_pmt = client.post(
            f"/api/debts/{bob_debt['id']}/payments",
            json={
                "entry_type": entry_type,
                "amount": 25.00,
                "payment_date": "2026-12-05",
                "source_asset_id": bob_bank["id"],
            },
        )
        assert r_non_pmt.status_code == 422

    # 4. Cross-tenant: Bob tries to debit Alice's bank account -> 404, zero side effects
    r_cross = client.post(
        f"/api/debts/{bob_debt['id']}/payments",
        json={
            "amount": 200.00,
            "payment_date": "2026-12-05",
            "source_asset_id": alice_bank["id"],
        },
    )
    assert r_cross.status_code == 404

    # Verify zero side effects on Bob
    assert client.get(f"/api/debts/{bob_debt['id']}").json()["balance"] == 900.00
    assert client.get(f"/api/debts/{bob_debt['id']}/payments").json() == []
    assert client.get(f"/api/assets/{bob_bank['id']}").json()["balance"] == 1000.00
    assert client.get(f"/api/assets/{bob_bank['id']}/transactions").json()["total_count"] == 0

    # Verify zero side effects on Alice
    client.post("/api/auth/logout")
    _login(client, "alice_src")
    assert client.get(f"/api/assets/{alice_bank['id']}").json()["balance"] == 4000.00
    assert client.get(f"/api/assets/{alice_bank['id']}/transactions").json()["total_count"] == 0


def test_edit_and_delete_manual_payment_reconciles_bank_account_and_register(
    client: TestClient,
) -> None:
    _register(client, "edit_del_bank_pmt", "edit_del_bank_pmt@example.com")
    checking = _create_asset(client, "Checking", "checking", 2500.00)
    card = _create_debt(client, "Amex Gold", 1200.00)

    # Record $300 manual payment from Checking
    pmt = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 300.00,
            "payment_date": "2026-12-05",
            "note": "Initial note",
            "source_asset_id": checking["id"],
        },
    ).json()
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 900.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2200.00

    # 1. Edit payment upward ($300 -> $425), change date and note
    upd = client.patch(
        f"/api/payments/{pmt['id']}",
        json={
            "amount": 425.00,
            "payment_date": "2026-12-06",
            "note": "Corrected amount",
        },
    )
    assert upd.status_code == 200
    assert upd.json()["source_asset_id"] == checking["id"]
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 775.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2075.00

    reg = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert reg["starting_balance"] == 2500.00
    assert reg["current_balance"] == 2075.00
    assert reg["total_count"] == 1
    assert reg["transactions"][0]["amount"] == 425.00
    assert reg["transactions"][0]["posted_date"] == "2026-12-06"
    assert "Corrected amount" in reg["transactions"][0]["description"]

    # 2. Delete payment -> restores BOTH debt balance ($1200) and checking balance ($2500), removes register entry
    del_resp = client.delete(f"/api/payments/{pmt['id']}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 1200.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2500.00
    reg_after = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert reg_after["total_count"] == 0
    assert reg_after["starting_balance"] == 2500.00
    assert client.get(f"/api/payments/{pmt['id']}").status_code == 404

    # 3. Record another manual payment, then convert entry_type from 'payment' to 'fee'
    pmt2 = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 50.00,
            "payment_date": "2026-12-08",
            "source_asset_id": checking["id"],
        },
    ).json()
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 1150.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2450.00

    convert = client.patch(
        f"/api/payments/{pmt2['id']}",
        json={"entry_type": "fee", "amount": 50.00},
    )
    assert convert.status_code == 200
    assert convert.json()["source_asset_id"] is None
    # Debt goes from 1150 -> 1250 (+100 net delta: reversed -50 payment and added +50 fee)
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 1250.00
    # Checking restored to 2500.00 and linked bank debit removed
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2500.00
    assert client.get(f"/api/assets/{checking['id']}/transactions").json()["total_count"] == 0


def test_reverse_and_delete_ledger_entry_prevents_double_reversal(client: TestClient) -> None:
    _register(client, "rev_del_ledger", "rev_del_ledger@example.com")
    checking = _create_asset(client, "Primary Checking", "checking", 2000.00)
    card = _create_debt(client, "Discover Card", 1000.00)

    # Path A: Reverse ledger entry from Bank Register
    p1 = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 250.00,
            "payment_date": "2026-12-05",
            "note": "Monthly payment",
            "source_asset_id": checking["id"],
        },
    ).json()
    reg1 = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert reg1["total_count"] == 1
    ledger_id_1 = reg1["transactions"][0]["id"]
    assert reg1["transactions"][0]["linked_payment_id"] == p1["id"]

    rev = client.post(
        f"/api/cashflows/ledger/{ledger_id_1}/reverse",
        json={"posted_date": "2026-12-06"},
    )
    assert rev.status_code == 200
    rev_body = rev.json()
    assert rev_body["original_entry"]["is_reversed"] is True
    assert rev_body["asset_account"]["balance"] == 2000.00
    assert rev_body["debt_account"]["balance"] == 1000.00

    # Linked DebtPayment was deleted atomically -> cannot delete again (no double-reversal)
    assert client.get(f"/api/payments/{p1['id']}").status_code == 404
    assert client.delete(f"/api/payments/{p1['id']}").status_code == 404
    # Reversing original ledger entry a second time returns 409 Conflict
    assert client.post(f"/api/cashflows/ledger/{ledger_id_1}/reverse").status_code == 409

    # Deleting the already-reversed original entry does NOT double-reverse balances
    assert client.delete(f"/api/cashflows/ledger/{ledger_id_1}").status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 1000.00

    # Bank Register starting_balance remains exact even with orphaned reversal entry
    reg_after_rev = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert reg_after_rev["starting_balance"] == 2000.00
    assert reg_after_rev["current_balance"] == 2000.00

    # Path B: Delete ledger entry directly from Bank Register
    p2 = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 175.00,
            "payment_date": "2026-12-10",
            "source_asset_id": checking["id"],
        },
    ).json()
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 825.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1825.00

    reg2 = client.get(f"/api/assets/{checking['id']}/transactions").json()
    ledger_id_2 = next(tx["id"] for tx in reg2["transactions"] if tx["linked_payment_id"] == p2["id"])

    del_ledger = client.delete(f"/api/cashflows/ledger/{ledger_id_2}")
    assert del_ledger.status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 1000.00
    assert client.get(f"/api/payments/{p2['id']}").status_code == 404


def test_sqlite_migration_adds_and_backfills_debt_payment_source_asset_id(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "legacy_payment_source.db"
    mig_engine = create_db_engine(str(db_file))
    try:
        with mig_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        username VARCHAR(100) NOT NULL UNIQUE,
                        email VARCHAR(255) NOT NULL UNIQUE,
                        password_hash VARCHAR(255) NOT NULL,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE asset_accounts (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        account_type VARCHAR(32) NOT NULL,
                        subtype VARCHAR(32),
                        account_last4 VARCHAR(4),
                        notes TEXT,
                        balance NUMERIC(12, 2) NOT NULL,
                        updated_at DATETIME NOT NULL,
                        CONSTRAINT ck_asset_accounts_account_type CHECK (
                            account_type IN ('checking', 'savings', 'investment', 'property')
                        ),
                        CONSTRAINT ck_asset_accounts_subtype CHECK (
                            subtype IS NULL OR subtype IN ('401k', 'ira', 'roth_ira', 'brokerage', 'primary_home', 'rental_property', 'real_estate')
                        )
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_accounts (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        category VARCHAR(32) NOT NULL,
                        account_last4 VARCHAR(4),
                        notes TEXT,
                        balance NUMERIC(12, 2) NOT NULL,
                        original_balance NUMERIC(12, 2),
                        apr NUMERIC(6, 3) NOT NULL,
                        min_payment NUMERIC(12, 2) NOT NULL,
                        due_day INTEGER NOT NULL,
                        credit_limit NUMERIC(12, 2),
                        is_active BOOLEAN NOT NULL,
                        updated_at DATETIME NOT NULL,
                        CONSTRAINT ck_debt_accounts_category CHECK (
                            category IN ('credit_card', 'personal_loan', 'auto_loan', 'student_loan', 'line_of_credit', 'mortgage')
                        )
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_payments (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        debt_account_id INTEGER NOT NULL REFERENCES debt_accounts(id) ON DELETE CASCADE,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        entry_type VARCHAR(32) NOT NULL DEFAULT 'payment',
                        amount NUMERIC(12, 2) NOT NULL,
                        principal_amount NUMERIC(12, 2),
                        interest_amount NUMERIC(12, 2),
                        escrow_amount NUMERIC(12, 2),
                        payment_date DATE NOT NULL,
                        note TEXT,
                        created_at DATETIME NOT NULL,
                        CONSTRAINT ck_debt_payments_entry_type CHECK (
                            entry_type IN ('payment', 'interest_charge', 'fee', 'adjustment')
                        )
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE scheduled_cashflows (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        asset_account_id INTEGER NOT NULL REFERENCES asset_accounts(id) ON DELETE CASCADE,
                        to_asset_account_id INTEGER REFERENCES asset_accounts(id) ON DELETE SET NULL,
                        linked_debt_id INTEGER REFERENCES debt_accounts(id) ON DELETE SET NULL,
                        title VARCHAR(150) NOT NULL,
                        flow_type VARCHAR(16) NOT NULL,
                        amount NUMERIC(12, 2) NOT NULL,
                        frequency VARCHAR(32) NOT NULL,
                        next_date DATE NOT NULL,
                        end_date DATE,
                        is_active BOOLEAN NOT NULL,
                        CONSTRAINT ck_scheduled_cashflows_flow_type CHECK (
                            flow_type IN ('deposit', 'debit', 'transfer')
                        )
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE cashflow_ledger (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        asset_account_id INTEGER NOT NULL REFERENCES asset_accounts(id) ON DELETE CASCADE,
                        to_asset_account_id INTEGER REFERENCES asset_accounts(id) ON DELETE SET NULL,
                        linked_debt_id INTEGER REFERENCES debt_accounts(id) ON DELETE SET NULL,
                        linked_payment_id INTEGER REFERENCES debt_payments(id) ON DELETE SET NULL,
                        scheduled_id INTEGER REFERENCES scheduled_cashflows(id) ON DELETE SET NULL,
                        title VARCHAR(150) NOT NULL,
                        flow_type VARCHAR(16) NOT NULL,
                        amount NUMERIC(12, 2) NOT NULL,
                        posted_date DATE NOT NULL,
                        is_recurring BOOLEAN NOT NULL DEFAULT 0,
                        is_reversed BOOLEAN NOT NULL DEFAULT 0,
                        reversed_entry_id INTEGER,
                        CONSTRAINT ck_cashflow_ledger_flow_type CHECK (
                            flow_type IN ('deposit', 'debit', 'transfer')
                        )
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "INSERT INTO users (id, username, email, password_hash, created_at) "
                    "VALUES (1, 'mig_u', 'mig_u@example.com', 'hash', '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO asset_accounts (id, user_id, name, account_type, balance, updated_at) "
                    "VALUES (5, 1, 'Legacy Checking', 'checking', 1000.00, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_accounts (id, user_id, name, category, balance, apr, min_payment, due_day, is_active, updated_at) "
                    "VALUES (7, 1, 'Legacy Card', 'credit_card', 500.00, 18.000, 25.00, 15, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_payments (id, debt_account_id, user_id, entry_type, amount, payment_date, note, created_at) "
                    "VALUES (11, 7, 1, 'payment', 120.00, '2026-02-01', 'Linked pmt', '2026-02-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_payments (id, debt_account_id, user_id, entry_type, amount, payment_date, note, created_at) "
                    "VALUES (12, 7, 1, 'payment', 80.00, '2026-02-02', 'Manual unlinked', '2026-02-02 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO cashflow_ledger (id, user_id, asset_account_id, linked_debt_id, linked_payment_id, title, flow_type, amount, posted_date, is_recurring, is_reversed) "
                    "VALUES (30, 1, 5, 7, 11, 'Card Payment', 'transfer', 120.00, '2026-02-01', 1, 0)"
                )
            )

        # Run migration twice to verify idempotency
        init_db(mig_engine)
        init_db(mig_engine)

        cols = {c["name"] for c in inspect(mig_engine).get_columns("debt_payments")}
        assert "source_asset_id" in cols

        with mig_engine.connect() as conn:
            rows = dict(
                conn.execute(text("SELECT id, source_asset_id FROM debt_payments")).fetchall()
            )
            assert rows == {11: 5, 12: None}
            assert conn.execute(text("PRAGMA foreign_key_check;")).fetchall() == []
    finally:
        mig_engine.dispose()


def test_backup_export_and_restore_preserves_and_remaps_payment_source_asset_id(
    client: TestClient,
) -> None:
    _register(client, "backup_src_a", "backup_src_a@example.com")
    checking = _create_asset(client, "Checking A", "checking", 2200.00)
    debt = _create_debt(client, "Card A", 900.00)

    pmt = client.post(
        f"/api/debts/{debt['id']}/payments",
        json={
            "amount": 150.00,
            "payment_date": "2026-12-05",
            "note": "Funded from checking",
            "source_asset_id": checking["id"],
        },
    ).json()
    assert pmt["source_asset_id"] == checking["id"]

    # Verify JSON export includes source_asset_id
    json_export = client.get("/api/users/export?format=json").json()
    assert json_export["debt_payments"][0]["source_asset_id"] == checking["id"]

    # Verify CSV export includes asset_account_id for debt_payment row
    csv_export = client.get("/api/users/export?format=csv").text
    assert f"debt_payment,{pmt['id']}" in csv_export
    assert f",{checking['id']},,{debt['id']}," in csv_export

    client.post("/api/auth/logout")

    # Restore into a brand-new user account (new primary keys!)
    _register(client, "backup_src_b", "backup_src_b@example.com")
    # Seed throwaway account so IDs definitely shift
    _create_asset(client, "Throwaway", "savings", 10.00)

    # Dry-run rejects unknown source_asset_id
    bad_backup = {
        **json_export,
        "debt_payments": [
            {**json_export["debt_payments"][0], "source_asset_id": 999999}
        ],
    }
    bad_dry = client.post(
        "/api/users/me/restore",
        json={"backup": bad_backup, "dry_run": True},
    )
    assert bad_dry.status_code == 200
    assert bad_dry.json()["valid"] is False
    assert any("source_asset_id" in err for err in bad_dry.json()["errors"])

    # Valid restore succeeds and remaps source_asset_id to new asset ID
    restore_resp = client.post(
        "/api/users/me/restore",
        json={"backup": json_export, "dry_run": False, "confirm": True},
    )
    assert restore_resp.status_code == 200
    assert restore_resp.json()["restored"] is True

    restored_assets = client.get("/api/assets").json()
    restored_payments = client.get("/api/payments").json()
    assert len(restored_assets) == 1
    assert len(restored_payments) == 1
    assert restored_payments[0]["source_asset_id"] == restored_assets[0]["id"]
    assert restored_payments[0]["source_asset_id"] != checking["id"]


def test_manual_payment_from_bank_paying_debt_to_zero_keeps_debt_active(
    client: TestClient,
) -> None:
    _register(client, "bank_pay_zero", "bank_pay_zero@example.com")
    checking = _create_asset(client, "Checking Zero", "checking", 2000.00)
    card = _create_debt(client, "Zero Balance Card", 500.00)

    # 1. Partial payment from checking -> debt = $200, active = True
    p1 = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 300.00,
            "payment_date": "2026-12-05",
            "source_asset_id": checking["id"],
        },
    )
    assert p1.status_code == 201
    p1_id = p1.json()["id"]

    # 2. Edit payment upward to full $500 -> debt hits $0.00, MUST remain is_active == True
    upd = client.patch(f"/api/payments/{p1_id}", json={"amount": 500.00})
    assert upd.status_code == 200
    debt_after_edit = client.get(f"/api/debts/{card['id']}").json()
    assert debt_after_edit["balance"] == 0.00
    assert debt_after_edit["is_active"] is True
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1500.00

    # 3. Delete payment -> restores debt ($500) and checking ($2000), still active
    assert client.delete(f"/api/payments/{p1_id}").status_code == 200
    debt_after_del = client.get(f"/api/debts/{card['id']}").json()
    assert debt_after_del["balance"] == 500.00
    assert debt_after_del["is_active"] is True
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00

    # 4. Direct payoff to $0.00 from bank account -> debt = $0.00, MUST remain is_active == True
    p2 = client.post(
        f"/api/debts/{card['id']}/payments",
        json={
            "amount": 500.00,
            "payment_date": "2026-12-06",
            "note": "Paid in full from checking",
            "source_asset_id": checking["id"],
        },
    )
    assert p2.status_code == 201
    assert p2.json()["source_asset_id"] == checking["id"]

    debt_paid_off = client.get(f"/api/debts/{card['id']}").json()
    assert debt_paid_off["balance"] == 0.00
    assert debt_paid_off["is_active"] is True
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1500.00

    reg = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert reg["total_count"] == 1
    assert reg["transactions"][0]["amount"] == 500.00
    assert reg["transactions"][0]["running_balance"] == 1500.00
    assert reg["transactions"][0]["is_recurring"] is False

