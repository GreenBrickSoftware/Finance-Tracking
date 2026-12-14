from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.database import create_db_engine, init_db
from app.models import CashflowLedger
from app.schemas.common import BankTransactionType
from app.services.ledger_service import (
    compute_account_balance_history,
    compute_account_running_balances,
    derive_account_transaction_direction,
)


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
    balance: float = 1000.00,
) -> dict:
    resp = client.post(
        "/api/assets",
        json={"name": name, "account_type": account_type, "balance": balance},
    )
    assert resp.status_code == 201
    return resp.json()


def test_derive_account_transaction_direction_unit() -> None:
    """Unit test: signed direction math for deposits, debits, outgoing and incoming transfers."""
    dep = CashflowLedger(
        user_id=1,
        asset_account_id=10,
        title="Deposit",
        flow_type="deposit",
        amount=Decimal("250.00"),
        posted_date=date(2026, 12, 1),
    )
    assert derive_account_transaction_direction(dep, 10) == (
        BankTransactionType.credit,
        Decimal("250.00"),
    )

    deb = CashflowLedger(
        user_id=1,
        asset_account_id=10,
        title="Debit",
        flow_type="debit",
        amount=Decimal("42.50"),
        posted_date=date(2026, 12, 2),
    )
    assert derive_account_transaction_direction(deb, 10) == (
        BankTransactionType.debit,
        Decimal("-42.50"),
    )

    xfer = CashflowLedger(
        user_id=1,
        asset_account_id=10,
        to_asset_account_id=20,
        title="Savings Transfer",
        flow_type="transfer",
        amount=Decimal("300.00"),
        posted_date=date(2026, 12, 3),
    )
    assert derive_account_transaction_direction(xfer, 10) == (
        BankTransactionType.debit,
        Decimal("-300.00"),
    )
    assert derive_account_transaction_direction(xfer, 20) == (
        BankTransactionType.credit,
        Decimal("300.00"),
    )


def test_compute_account_running_balances_unit() -> None:
    """Unit test: deterministic backward running balance and starting balance math across all entry types and reversals."""
    assert compute_account_running_balances([], 10, Decimal("500.00")) == {}
    assert compute_account_balance_history([], 10, Decimal("500.00")) == ({}, Decimal("500.00"))

    # Chronological oldest -> newest:
    # Opening: 1000.00
    # id=1 (Dec 1): deposit +500 -> 1500.00
    # id=2 (Dec 2): debit -125 -> 1375.00 (later reversed by id=4)
    # id=3 (Dec 2): outgoing transfer -200 -> 1175.00
    # id=4 (Dec 3): reversal credit +125 (reversed_entry_id=2) -> 1300.00
    # id=5 (Dec 4): incoming transfer +50 -> 1350.00
    e1 = CashflowLedger(
        id=1,
        user_id=1,
        asset_account_id=10,
        title="Paycheck",
        flow_type="deposit",
        amount=Decimal("500.00"),
        posted_date=date(2026, 12, 1),
        is_reversed=False,
    )
    e2 = CashflowLedger(
        id=2,
        user_id=1,
        asset_account_id=10,
        title="Duplicate Bill",
        flow_type="debit",
        amount=Decimal("125.00"),
        posted_date=date(2026, 12, 2),
        is_reversed=True,
    )
    e3 = CashflowLedger(
        id=3,
        user_id=1,
        asset_account_id=10,
        to_asset_account_id=20,
        title="Savings Transfer",
        flow_type="transfer",
        amount=Decimal("200.00"),
        posted_date=date(2026, 12, 2),
        is_reversed=False,
    )
    e4 = CashflowLedger(
        id=4,
        user_id=1,
        asset_account_id=10,
        title="Reversal: Duplicate Bill",
        flow_type="deposit",
        amount=Decimal("125.00"),
        posted_date=date(2026, 12, 3),
        is_reversed=False,
        reversed_entry_id=2,
    )
    e5 = CashflowLedger(
        id=5,
        user_id=1,
        asset_account_id=20,
        to_asset_account_id=10,
        title="From Savings",
        flow_type="transfer",
        amount=Decimal("50.00"),
        posted_date=date(2026, 12, 4),
        is_reversed=False,
    )

    # Entries passed in canonical reverse-chronological order (posted_date DESC, id DESC)
    running, starting_balance = compute_account_balance_history(
        [e5, e4, e3, e2, e1],
        asset_account_id=10,
        current_balance=Decimal("1350.00"),
    )
    assert starting_balance == Decimal("1000.00")
    assert running == {
        5: Decimal("1350.00"),
        4: Decimal("1300.00"),
        3: Decimal("1175.00"),
        2: Decimal("1375.00"),
        1: Decimal("1500.00"),
    }
    # Verify invariant: starting_balance + oldest tx signed effect == oldest tx running_balance
    _, oldest_delta = derive_account_transaction_direction(e1, 10)
    assert starting_balance + oldest_delta == running[e1.id]

    assert compute_account_running_balances(
        [e5, e4, e3, e2, e1],
        asset_account_id=10,
        current_balance=Decimal("1350.00"),
    ) == running

    # If the reversal entry e4 was deleted while e2 remained marked is_reversed=True,
    # e2 has net 0 impact on current_balance and does not skew earlier rows or starting_balance.
    running_orphaned_reversed, starting_orphaned = compute_account_balance_history(
        [e5, e3, e2, e1],
        asset_account_id=10,
        current_balance=Decimal("1350.00"),
    )
    assert starting_orphaned == Decimal("1000.00")
    assert running_orphaned_reversed == {
        5: Decimal("1350.00"),
        3: Decimal("1300.00"),
        2: Decimal("1500.00"),
        1: Decimal("1500.00"),
    }


def test_running_balance_across_credits_debits_transfers_filters_pagination_and_mutations(
    client: TestClient,
) -> None:
    _register(client, "bank_running_bal", "bank_running_bal@example.com")
    checking = _create_asset(client, "Main Checking", "checking", 1000.00)
    savings = _create_asset(client, "Savings", "savings", 500.00)

    # 1. Recurring deposit on Dec 1 (+2000 -> checking 3000.00)
    paycheck = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Paycheck",
            "flow_type": "deposit",
            "amount": 2000.00,
            "frequency": "monthly",
            "next_date": "2026-12-01",
        },
    ).json()
    assert (
        client.post(
            f"/api/cashflows/{paycheck['id']}/execute",
            json={"posted_date": "2026-12-01"},
        ).status_code
        == 200
    )

    # 2. Recurring transfer out on Dec 5 (-400 -> checking 2600.00, savings 900.00)
    xfer = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": "Save Transfer",
            "flow_type": "transfer",
            "amount": 400.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    ).json()
    assert (
        client.post(
            f"/api/cashflows/{xfer['id']}/execute",
            json={"posted_date": "2026-12-05"},
        ).status_code
        == 200
    )

    # 3. Same-date manual debit on Dec 5 (-45 -> checking 2555.00)
    t3 = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "debit",
            "amount": 45.00,
            "description": "Groceries",
            "posted_date": "2026-12-05",
        },
    ).json()
    assert t3["transaction"]["running_balance"] == 2555.00

    # 4. Same-date manual credit on Dec 5 (+100 -> checking 2655.00)
    t4 = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "credit",
            "amount": 100.00,
            "description": "Cash Rebate",
            "posted_date": "2026-12-05",
        },
    ).json()
    assert t4["transaction"]["running_balance"] == 2655.00

    # 5. Backdated debit on Dec 3 (-55 -> checking becomes 2600.00, all subsequent rows shift by -55)
    t5 = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "debit",
            "amount": 55.00,
            "description": "Gas Station",
            "posted_date": "2026-12-03",
        },
    ).json()
    assert t5["asset_account"]["balance"] == 2600.00
    # After Dec 1 (+2000 -> 3000) and Dec 3 (-55 -> 2945)
    assert t5["transaction"]["running_balance"] == 2945.00

    full_res = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert full_res["asset_account_id"] == checking["id"]
    assert full_res["current_balance"] == 2600.00
    assert full_res["starting_balance"] == 1000.00
    assert full_res["total_count"] == 5
    full_hist = full_res["transactions"]
    assert [(t["description"], t["running_balance"]) for t in full_hist] == [
        ("Cash Rebate", 2600.00),
        ("Groceries", 2500.00),
        ("Save Transfer", 2545.00),
        ("Gas Station", 2945.00),
        ("Paycheck", 3000.00),
    ]
    # Mathematical invariant: starting_balance + oldest tx signed_amount == oldest tx running_balance
    assert round(full_res["starting_balance"] + full_hist[-1]["signed_amount"], 2) == full_hist[-1]["running_balance"]

    # Oldest-first sort returns chronological order with identical starting_balance
    oldest_res = client.get(f"/api/assets/{checking['id']}/transactions?sort=oldest").json()
    assert oldest_res["starting_balance"] == 1000.00
    assert oldest_res["total_count"] == 5
    assert [(t["description"], t["running_balance"]) for t in oldest_res["transactions"]] == [
        ("Paycheck", 3000.00),
        ("Gas Station", 2945.00),
        ("Save Transfer", 2545.00),
        ("Groceries", 2500.00),
        ("Cash Rebate", 2600.00),
    ]

    # Savings register reflects incoming transfer running balance and starting balance accurately
    sav_res = client.get(f"/api/assets/{savings['id']}/transactions").json()
    assert sav_res["starting_balance"] == 500.00
    assert sav_res["current_balance"] == 900.00
    assert sav_res["total_count"] == 1
    assert [(t["description"], t["running_balance"]) for t in sav_res["transactions"]] == [
        ("Save Transfer", 900.00),
    ]

    # Filters preserve true account running_balance AND unfiltered starting_balance
    credits_res = client.get(
        f"/api/assets/{checking['id']}/transactions?transaction_type=credit"
    ).json()
    assert credits_res["starting_balance"] == 1000.00
    assert credits_res["total_count"] == 2
    assert [(t["description"], t["running_balance"]) for t in credits_res["transactions"]] == [
        ("Cash Rebate", 2600.00),
        ("Paycheck", 3000.00),
    ]

    debits_res = client.get(
        f"/api/assets/{checking['id']}/transactions?transaction_type=debit"
    ).json()
    assert debits_res["starting_balance"] == 1000.00
    assert debits_res["total_count"] == 3
    assert [(t["description"], t["running_balance"]) for t in debits_res["transactions"]] == [
        ("Groceries", 2500.00),
        ("Save Transfer", 2545.00),
        ("Gas Station", 2945.00),
    ]

    recurring_res = client.get(
        f"/api/assets/{checking['id']}/transactions?is_recurring=true"
    ).json()
    assert recurring_res["starting_balance"] == 1000.00
    assert recurring_res["total_count"] == 2
    assert [(t["description"], t["running_balance"]) for t in recurring_res["transactions"]] == [
        ("Save Transfer", 2545.00),
        ("Paycheck", 3000.00),
    ]

    # Pagination preserves exact running_balance, starting_balance, and total_count on every page
    page1_res = client.get(f"/api/assets/{checking['id']}/transactions?limit=2&offset=0").json()
    page2_res = client.get(f"/api/assets/{checking['id']}/transactions?limit=2&offset=2").json()
    page3_res = client.get(f"/api/assets/{checking['id']}/transactions?limit=2&offset=4").json()
    for p_res in (page1_res, page2_res, page3_res):
        assert p_res["starting_balance"] == 1000.00
        assert p_res["total_count"] == 5
    page1, page2, page3 = page1_res["transactions"], page2_res["transactions"], page3_res["transactions"]
    assert [(t["description"], t["running_balance"]) for t in page1 + page2 + page3] == [
        ("Cash Rebate", 2600.00),
        ("Groceries", 2500.00),
        ("Save Transfer", 2545.00),
        ("Gas Station", 2945.00),
        ("Paycheck", 3000.00),
    ]

    # Oldest-first pagination also preserves exact order and starting_balance
    old_p1 = client.get(f"/api/assets/{checking['id']}/transactions?sort=oldest&limit=2&offset=0").json()
    old_p2 = client.get(f"/api/assets/{checking['id']}/transactions?sort=oldest&limit=2&offset=2").json()
    old_p3 = client.get(f"/api/assets/{checking['id']}/transactions?sort=oldest&limit=2&offset=4").json()
    assert old_p1["starting_balance"] == 1000.00
    assert [t["description"] for t in old_p1["transactions"] + old_p2["transactions"] + old_p3["transactions"]] == [
        "Paycheck",
        "Gas Station",
        "Save Transfer",
        "Groceries",
        "Cash Rebate",
    ]

    # Edit "Gas Station" from 55 -> 105 (-50 net change -> balance 2550.00)
    assert (
        client.patch(
            f"/api/cashflows/ledger/{t5['transaction']['id']}",
            json={"amount": 105.00},
        ).status_code
        == 200
    )
    after_edit_res = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert after_edit_res["starting_balance"] == 1000.00
    assert [(t["description"], t["running_balance"]) for t in after_edit_res["transactions"]] == [
        ("Cash Rebate", 2550.00),
        ("Groceries", 2450.00),
        ("Save Transfer", 2495.00),
        ("Gas Station", 2895.00),
        ("Paycheck", 3000.00),
    ]

    # Reverse "Groceries" (-45) on Dec 6 -> restores +45 -> balance 2595.00
    rev = client.post(
        f"/api/cashflows/ledger/{t3['transaction']['id']}/reverse",
        json={"posted_date": "2026-12-06"},
    )
    assert rev.status_code == 200
    after_reverse_res = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert after_reverse_res["starting_balance"] == 1000.00
    assert [(t["description"], t["running_balance"]) for t in after_reverse_res["transactions"]] == [
        ("Reversal: Groceries", 2595.00),
        ("Cash Rebate", 2550.00),
        ("Groceries", 2450.00),
        ("Save Transfer", 2495.00),
        ("Gas Station", 2895.00),
        ("Paycheck", 3000.00),
    ]

    # Delete non-reversed "Cash Rebate" (+100) -> balance rolls back by -100 to 2495.00
    assert client.delete(f"/api/cashflows/ledger/{t4['transaction']['id']}").status_code == 200
    after_delete_res = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert after_delete_res["starting_balance"] == 1000.00
    assert [(t["description"], t["running_balance"]) for t in after_delete_res["transactions"]] == [
        ("Reversal: Groceries", 2495.00),
        ("Groceries", 2450.00),
        ("Save Transfer", 2495.00),
        ("Gas Station", 2895.00),
        ("Paycheck", 3000.00),
    ]

    # Reconciling account balance (+5.00 -> 2500.00) cleanly re-anchors running & starting balances
    assert (
        client.patch(f"/api/assets/{checking['id']}", json={"balance": 2500.00}).status_code
        == 200
    )
    after_reconcile_res = client.get(f"/api/assets/{checking['id']}/transactions").json()
    after_reconcile = after_reconcile_res["transactions"]
    assert after_reconcile_res["starting_balance"] == 1005.00
    assert after_reconcile[0]["running_balance"] == 2500.00
    assert after_reconcile[-1]["running_balance"] == 3005.00
    assert (
        round(after_reconcile_res["starting_balance"] + after_reconcile[-1]["signed_amount"], 2)
        == after_reconcile[-1]["running_balance"]
    )


def test_create_non_recurring_credit_and_debit_updates_balance_and_defaults_date(
    client: TestClient,
) -> None:
    _register(client, "bank_tx_basic", "bank_tx_basic@example.com")
    checking = _create_asset(client, "Main Checking", "checking", 1000.00)

    # Empty account starts with empty history and starting_balance == asset.balance
    empty_res = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert empty_res["asset_account_id"] == checking["id"]
    assert empty_res["current_balance"] == 1000.00
    assert empty_res["starting_balance"] == 1000.00
    assert empty_res["total_count"] == 0
    assert empty_res["transactions"] == []

    # 1. Add non-recurring credit without explicit posted_date -> defaults to today & trims description
    credit_resp = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "credit",
            "amount": 250.75,
            "description": "  Tax Refund Check  ",
        },
    )
    assert credit_resp.status_code == 201, credit_resp.text
    credit_body = credit_resp.json()
    assert credit_body["asset_account"]["balance"] == 1250.75
    tx1 = credit_body["transaction"]
    assert tx1["transaction_type"] == "credit"
    assert tx1["flow_type"] == "deposit"
    assert tx1["amount"] == 250.75
    assert tx1["signed_amount"] == 250.75
    assert tx1["description"] == "Tax Refund Check"
    assert tx1["title"] == "Tax Refund Check"
    assert tx1["posted_date"] == date.today().isoformat()
    assert tx1["is_recurring"] is False
    assert tx1["scheduled_id"] is None
    assert tx1["is_reversed"] is False

    # 2. Add non-recurring debit with explicit editable posted_date
    debit_resp = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "debit",
            "amount": 85.25,
            "description": "  Car Inspection Fee  ",
            "posted_date": "2026-12-10",
            "is_recurring": False,
        },
    )
    assert debit_resp.status_code == 201, debit_resp.text
    debit_body = debit_resp.json()
    assert debit_body["asset_account"]["balance"] == 1165.50
    tx2 = debit_body["transaction"]
    assert tx2["transaction_type"] == "debit"
    assert tx2["flow_type"] == "debit"
    assert tx2["amount"] == 85.25
    assert tx2["signed_amount"] == -85.25
    assert tx2["description"] == "Car Inspection Fee"
    assert tx2["posted_date"] == "2026-12-10"
    assert tx2["is_recurring"] is False
    assert tx2["scheduled_id"] is None

    # Persisted asset balance matches
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1165.50


def test_non_recurring_transaction_validation_rejects_bad_payloads_with_zero_side_effects(
    client: TestClient,
) -> None:
    _register(client, "bank_tx_val", "bank_tx_val@example.com")
    checking = _create_asset(client, "Checking", "checking", 500.00)

    bad_payloads = [
        # Blank or whitespace-only description
        {"transaction_type": "debit", "amount": 25.00, "description": ""},
        {"transaction_type": "debit", "amount": 25.00, "description": "    "},
        # Missing description
        {"transaction_type": "credit", "amount": 25.00},
        # Description over 150 chars
        {"transaction_type": "debit", "amount": 10.00, "description": "x" * 151},
        # Non-positive amounts
        {"transaction_type": "debit", "amount": 0, "description": "Zero"},
        {"transaction_type": "credit", "amount": -50.00, "description": "Negative"},
        # Invalid transaction_type
        {"transaction_type": "transfer", "amount": 10.00, "description": "Wrong type"},
        {"transaction_type": "deposit", "amount": 10.00, "description": "Not credit/debit"},
        # Attempt to set is_recurring=True on non-recurring endpoint
        {
            "transaction_type": "debit",
            "amount": 10.00,
            "description": "Trying recurring",
            "is_recurring": True,
        },
    ]

    for payload in bad_payloads:
        resp = client.post(f"/api/assets/{checking['id']}/transactions", json=payload)
        assert resp.status_code == 422, f"Expected 422 for {payload!r}, got {resp.status_code}"

    # Non-existent account returns 404
    assert (
        client.post(
            "/api/assets/999999/transactions",
            json={"transaction_type": "debit", "amount": 10.00, "description": "Ghost"},
        ).status_code
        == 404
    )
    assert client.get("/api/assets/999999/transactions").status_code == 404

    # Zero unintended DB side effects
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 500.00
    empty_check = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert empty_check["transactions"] == []
    assert empty_check["starting_balance"] == 500.00
    assert empty_check["total_count"] == 0


def test_account_history_ordering_filters_transfers_and_recurring_vs_one_time(
    client: TestClient,
) -> None:
    _register(client, "bank_tx_hist", "bank_tx_hist@example.com")
    checking = _create_asset(client, "Main Checking", "checking", 3000.00)
    savings = _create_asset(client, "Emergency Savings", "savings", 1000.00)

    # 1. Recurring monthly paycheck executed on 2026-12-01 (+2000 -> checking 5000)
    recurring_paycheck = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Monthly Salary",
            "flow_type": "deposit",
            "amount": 2000.00,
            "frequency": "monthly",
            "next_date": "2026-12-01",
        },
    ).json()
    exec_rec = client.post(
        f"/api/cashflows/{recurring_paycheck['id']}/execute",
        json={"posted_date": "2026-12-01"},
    )
    assert exec_rec.status_code == 200
    assert exec_rec.json()["ledger_entry"]["is_recurring"] is True

    # 2. One-time scheduled expense executed on 2026-12-03 (-150 -> checking 4850)
    one_time_sched = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Annual Registration",
            "flow_type": "debit",
            "amount": 150.00,
            "frequency": "one_time",
            "next_date": "2026-12-03",
        },
    ).json()
    exec_ot = client.post(
        f"/api/cashflows/{one_time_sched['id']}/execute",
        json={"posted_date": "2026-12-03"},
    )
    assert exec_ot.status_code == 200
    assert exec_ot.json()["ledger_entry"]["is_recurring"] is False

    # 3. Recurring transfer Checking -> Savings on 2026-12-05 ($400 -> chk 4450, sav 1400)
    rec_xfer = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": "Auto-Save Transfer",
            "flow_type": "transfer",
            "amount": 400.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    ).json()
    exec_xfer = client.post(
        f"/api/cashflows/{rec_xfer['id']}/execute",
        json={"posted_date": "2026-12-05"},
    )
    assert exec_xfer.status_code == 200
    assert exec_xfer.json()["ledger_entry"]["is_recurring"] is True

    # 4. Non-recurring manual debit on 2026-12-05 (same date, later id -> appears first!) (-45 -> chk 4405)
    assert (
        client.post(
            f"/api/assets/{checking['id']}/transactions",
            json={
                "transaction_type": "debit",
                "amount": 45.00,
                "description": "Hardware Store",
                "posted_date": "2026-12-05",
            },
        ).status_code
        == 201
    )

    # 5. Non-recurring manual credit on 2026-12-10 (+120 -> chk 4525)
    assert (
        client.post(
            f"/api/assets/{checking['id']}/transactions",
            json={
                "transaction_type": "credit",
                "amount": 120.00,
                "description": "Sold Old Monitor",
                "posted_date": "2026-12-10",
            },
        ).status_code
        == 201
    )

    # Deleting the parent recurring schedule preserves `is_recurring=True` on historical ledger rows!
    assert client.delete(f"/api/cashflows/{recurring_paycheck['id']}").status_code == 200

    # Checking history is strictly reverse-chronological (newest first; same-date tie-broken by id desc)
    chk_res = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert chk_res["starting_balance"] == 3000.00
    assert chk_res["total_count"] == 5
    chk_hist = chk_res["transactions"]
    assert [t["description"] for t in chk_hist] == [
        "Sold Old Monitor",
        "Hardware Store",
        "Auto-Save Transfer",
        "Annual Registration",
        "Monthly Salary",
    ]
    assert [t["transaction_type"] for t in chk_hist] == [
        "credit",
        "debit",
        "debit",
        "debit",
        "credit",
    ]
    assert [t["signed_amount"] for t in chk_hist] == [120.0, -45.0, -400.0, -150.0, 2000.0]
    assert [t["is_recurring"] for t in chk_hist] == [False, False, True, False, True]
    # Deleted schedule row still keeps is_recurring=True even though scheduled_id is None
    assert chk_hist[-1]["scheduled_id"] is None
    assert chk_hist[-1]["is_recurring"] is True

    # Savings history includes the incoming transfer as a CREDIT (+400.00, is_recurring=True)
    sav_res = client.get(f"/api/assets/{savings['id']}/transactions").json()
    assert sav_res["starting_balance"] == 1000.00
    sav_hist = sav_res["transactions"]
    assert len(sav_hist) == 1
    assert sav_hist[0]["description"] == "Auto-Save Transfer"
    assert sav_hist[0]["transaction_type"] == "credit"
    assert sav_hist[0]["flow_type"] == "transfer"
    assert sav_hist[0]["signed_amount"] == 400.00
    assert sav_hist[0]["is_recurring"] is True

    # Filters on per-account endpoint
    chk_credits = client.get(
        f"/api/assets/{checking['id']}/transactions?transaction_type=credit"
    ).json()["transactions"]
    assert [t["description"] for t in chk_credits] == ["Sold Old Monitor", "Monthly Salary"]

    chk_debits = client.get(
        f"/api/assets/{checking['id']}/transactions?transaction_type=debit"
    ).json()["transactions"]
    assert [t["description"] for t in chk_debits] == [
        "Hardware Store",
        "Auto-Save Transfer",
        "Annual Registration",
    ]

    chk_one_time = client.get(
        f"/api/assets/{checking['id']}/transactions?is_recurring=false"
    ).json()["transactions"]
    assert [t["description"] for t in chk_one_time] == [
        "Sold Old Monitor",
        "Hardware Store",
        "Annual Registration",
    ]

    chk_recurring = client.get(
        f"/api/assets/{checking['id']}/transactions?is_recurring=true"
    ).json()["transactions"]
    assert [t["description"] for t in chk_recurring] == [
        "Auto-Save Transfer",
        "Monthly Salary",
    ]

    # Savings credit filter matches incoming transfer; debit filter is empty
    assert (
        len(
            client.get(
                f"/api/assets/{savings['id']}/transactions?transaction_type=credit"
            ).json()["transactions"]
        )
        == 1
    )
    sav_debits_res = client.get(
        f"/api/assets/{savings['id']}/transactions?transaction_type=debit"
    ).json()
    assert sav_debits_res["transactions"] == []
    assert sav_debits_res["starting_balance"] == 1000.00
    assert sav_debits_res["total_count"] == 0

    # Consolidated ledger endpoint also supports is_recurring filter
    assert len(client.get("/api/cashflows/ledger?is_recurring=true").json()) == 2
    assert len(client.get("/api/cashflows/ledger?is_recurring=false").json()) == 3


def test_edit_reverse_delete_non_recurring_transaction_and_forecast_dashboard_non_regression(
    client: TestClient,
) -> None:
    _register(client, "bank_tx_reconcile", "bank_tx_reconcile@example.com")
    checking = _create_asset(client, "Checking", "checking", 2000.00)

    # Add a recurring monthly bill for forecast verification
    client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Internet Bill",
            "flow_type": "debit",
            "amount": 100.00,
            "frequency": "monthly",
            "next_date": "2026-12-20",
        },
    )

    # Add a non-recurring debit (-200 -> 1800)
    created = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "debit",
            "amount": 200.00,
            "description": "Emergency Plumber",
            "posted_date": "2026-12-10",
        },
    ).json()
    tx_id = created["transaction"]["id"]
    assert created["asset_account"]["balance"] == 1800.00

    # Dashboard & Forecast reflect the updated balance (1800) and forecast only projects the recurring bill
    dashboard = client.get("/api/analytics/dashboard").json()
    assert dashboard["liquid_assets"] == 1800.00
    assert dashboard["net_worth"] == 1800.00

    forecast = client.get(
        f"/api/analytics/cashflow-forecast?days=30&start_date=2026-12-15&asset_account_id={checking['id']}"
    ).json()
    assert forecast["starting_liquid_balance"] == 1800.00
    assert forecast["lowest_balance"] == 1700.00
    # Non-recurring transaction must NOT be projected as a future scheduled event
    all_events = [evt for pt in forecast["points"] for evt in pt["events"]]
    assert any("Internet Bill" in evt for evt in all_events)
    assert not any("Emergency Plumber" in evt for evt in all_events)

    # Edit non-recurring debit -> change to credit of $150 (1800 + 200 rollback + 150 credit = 2150)
    edited = client.patch(
        f"/api/cashflows/ledger/{tx_id}",
        json={
            "flow_type": "deposit",
            "amount": 150.00,
            "title": "Plumber Rebate",
        },
    )
    assert edited.status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2150.00

    # Delete non-recurring transaction -> rolls back the $150 credit back to 2000.00
    deleted = client.delete(f"/api/cashflows/ledger/{tx_id}")
    assert deleted.status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00
    empty_after_del = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert empty_after_del["transactions"] == []
    assert empty_after_del["starting_balance"] == 2000.00

    # Add another debit (-75 -> 1925) and reverse it -> restores 2000.00 & records reversal
    deb2 = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "debit",
            "amount": 75.00,
            "description": "Duplicate Charge",
            "posted_date": "2026-12-11",
        },
    ).json()
    assert deb2["asset_account"]["balance"] == 1925.00

    rev = client.post(
        f"/api/cashflows/ledger/{deb2['transaction']['id']}/reverse",
        json={"posted_date": "2026-12-12"},
    )
    assert rev.status_code == 200
    assert rev.json()["asset_account"]["balance"] == 2000.00
    hist_res = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert hist_res["starting_balance"] == 2000.00
    hist = hist_res["transactions"]
    assert len(hist) == 2
    assert hist[0]["reversed_entry_id"] == deb2["transaction"]["id"]
    assert hist[0]["transaction_type"] == "credit"
    assert hist[0]["is_recurring"] is False
    assert hist[1]["is_reversed"] is True


def test_bank_account_transactions_strict_tenant_isolation(client: TestClient) -> None:
    _register(client, "alice_bank_tx", "alice_bank_tx@example.com")
    alice_acc = _create_asset(client, "Alice Checking", "checking", 1500.00)
    assert (
        client.post(
            f"/api/assets/{alice_acc['id']}/transactions",
            json={
                "transaction_type": "credit",
                "amount": 100.00,
                "description": "Alice Refund",
                "posted_date": "2026-12-10",
            },
        ).status_code
        == 201
    )

    client.post("/api/auth/logout")
    _register(client, "bob_bank_tx", "bob_bank_tx@example.com")
    _create_asset(client, "Bob Checking", "checking", 900.00)

    # Bob cannot read or write transactions on Alice's account
    assert client.get(f"/api/assets/{alice_acc['id']}/transactions").status_code == 404
    assert (
        client.post(
            f"/api/assets/{alice_acc['id']}/transactions",
            json={
                "transaction_type": "debit",
                "amount": 500.00,
                "description": "Unauthorized Debit",
            },
        ).status_code
        == 404
    )

    # Verify Alice's account and transactions are completely untouched
    client.post("/api/auth/logout")
    _login(client, "alice_bank_tx")
    assert client.get(f"/api/assets/{alice_acc['id']}").json()["balance"] == 1600.00
    alice_res = client.get(f"/api/assets/{alice_acc['id']}/transactions").json()
    assert alice_res["starting_balance"] == 1500.00
    alice_txs = alice_res["transactions"]
    assert len(alice_txs) == 1
    assert alice_txs[0]["description"] == "Alice Refund"


def test_is_recurring_export_and_backup_restore_roundtrip(client: TestClient) -> None:
    _register(client, "bank_tx_backup", "bank_tx_backup@example.com")
    checking = _create_asset(client, "Backup Checking", "checking", 1000.00)

    sched = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Biweekly Pay",
            "flow_type": "deposit",
            "amount": 1500.00,
            "frequency": "bi_weekly",
            "next_date": "2026-12-01",
        },
    ).json()
    assert (
        client.post(
            f"/api/cashflows/{sched['id']}/execute",
            json={"posted_date": "2026-12-01"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/assets/{checking['id']}/transactions",
            json={
                "transaction_type": "debit",
                "amount": 60.00,
                "description": "One-Time Gift",
                "posted_date": "2026-12-02",
            },
        ).status_code
        == 201
    )

    exported = client.get("/api/users/export?format=json").json()
    by_title = {e["title"]: e for e in exported["cashflow_ledger"]}
    assert by_title["Biweekly Pay"]["is_recurring"] is True
    assert by_title["One-Time Gift"]["is_recurring"] is False

    # Restore into the account and confirm is_recurring is preserved
    restore_resp = client.post(
        "/api/users/me/restore",
        json={"backup": exported, "dry_run": False, "confirm": True},
    )
    assert restore_resp.status_code == 200
    assert restore_resp.json()["restored"] is True

    restored_assets = client.get("/api/assets").json()
    restored_id = restored_assets[0]["id"]
    restored_res = client.get(f"/api/assets/{restored_id}/transactions").json()
    assert restored_res["starting_balance"] == 1000.00
    restored_txs = restored_res["transactions"]
    restored_by_desc = {t["description"]: t for t in restored_txs}
    assert restored_by_desc["Biweekly Pay"]["is_recurring"] is True
    assert restored_by_desc["One-Time Gift"]["is_recurring"] is False


def test_starting_balance_penny_precision_backdated_earliest_and_zero_tx(
    client: TestClient,
) -> None:
    """Verify exact penny-level starting_balance math across 0 tx, backdated earliest entries, and reversals."""
    _register(client, "bank_start_bal", "bank_start_bal@example.com")
    checking = _create_asset(client, "Penny Checking", "checking", 1234.56)

    # 1. Zero transactions -> starting_balance == current_balance == 1234.56
    r0 = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert r0["starting_balance"] == 1234.56
    assert r0["current_balance"] == 1234.56
    assert r0["total_count"] == 0
    assert r0["transactions"] == []

    # 2. Credit +0.33 on Dec 10 -> 1234.89
    assert (
        client.post(
            f"/api/assets/{checking['id']}/transactions",
            json={
                "transaction_type": "credit",
                "amount": 0.33,
                "description": "Interest",
                "posted_date": "2026-12-10",
            },
        ).status_code
        == 201
    )

    # 3. Backdated debit -100.67 BEFORE oldest entry on Dec 1 -> current 1134.22
    deb_earliest = client.post(
        f"/api/assets/{checking['id']}/transactions",
        json={
            "transaction_type": "debit",
            "amount": 100.67,
            "description": "Earlier Utility",
            "posted_date": "2026-12-01",
        },
    ).json()
    assert deb_earliest["asset_account"]["balance"] == 1134.22

    r1 = client.get(f"/api/assets/{checking['id']}/transactions").json()
    assert r1["starting_balance"] == 1234.56
    assert r1["current_balance"] == 1134.22
    assert r1["total_count"] == 2
    oldest_tx = r1["transactions"][-1]
    assert oldest_tx["description"] == "Earlier Utility"
    assert oldest_tx["signed_amount"] == -100.67
    assert oldest_tx["running_balance"] == 1133.89
    assert Decimal(str(r1["starting_balance"])) + Decimal(str(oldest_tx["signed_amount"])) == Decimal(
        str(oldest_tx["running_balance"])
    )

    # 4. Reverse the earliest entry -> starting_balance remains 1234.56, current_balance becomes 1234.89
    rev = client.post(
        f"/api/cashflows/ledger/{deb_earliest['transaction']['id']}/reverse",
        json={"posted_date": "2026-12-12"},
    )
    assert rev.status_code == 200
    r2 = client.get(f"/api/assets/{checking['id']}/transactions?sort=oldest").json()
    assert r2["starting_balance"] == 1234.56
    assert r2["current_balance"] == 1234.89
    assert r2["transactions"][0]["description"] == "Earlier Utility"
    assert Decimal(str(r2["starting_balance"])) + Decimal(
        str(r2["transactions"][0]["signed_amount"])
    ) == Decimal(str(r2["transactions"][0]["running_balance"]))
    assert r2["transactions"][-1]["running_balance"] == 1234.89


def test_sqlite_migration_adds_is_recurring_and_backfills_recurring_rows(
    tmp_path: Path,
) -> None:
    """Verify existing cashflow_ledger tables without is_recurring migrate cleanly and backfill."""
    legacy_db = tmp_path / "pre_is_recurring.db"
    eng = create_db_engine(str(legacy_db))
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username VARCHAR(100) NOT NULL UNIQUE,
                        email VARCHAR(255) NOT NULL UNIQUE,
                        password_hash VARCHAR(255) NOT NULL,
                        created_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE asset_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        account_type VARCHAR(32) NOT NULL CHECK (account_type IN ('checking', 'savings', 'investment', 'property')),
                        subtype VARCHAR(32) CHECK (subtype IS NULL OR subtype IN ('401k', 'ira', 'roth_ira', 'brokerage', 'primary_home', 'rental_property', 'real_estate')),
                        account_last4 VARCHAR(4),
                        notes TEXT,
                        balance NUMERIC(12, 2) NOT NULL,
                        updated_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        category VARCHAR(32) NOT NULL CHECK (category IN ('credit_card', 'personal_loan', 'auto_loan', 'student_loan', 'line_of_credit', 'mortgage')),
                        account_last4 VARCHAR(4),
                        notes TEXT,
                        balance NUMERIC(12, 2) NOT NULL,
                        original_balance NUMERIC(12, 2),
                        apr NUMERIC(6, 3) NOT NULL,
                        min_payment NUMERIC(12, 2) NOT NULL,
                        due_day INTEGER NOT NULL,
                        credit_limit NUMERIC(12, 2),
                        is_active BOOLEAN NOT NULL,
                        updated_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE debt_payments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        debt_account_id INTEGER NOT NULL REFERENCES debt_accounts(id) ON DELETE CASCADE,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        entry_type VARCHAR(32) NOT NULL DEFAULT 'payment',
                        amount NUMERIC(12, 2) NOT NULL,
                        principal_amount NUMERIC(12, 2),
                        interest_amount NUMERIC(12, 2),
                        escrow_amount NUMERIC(12, 2),
                        payment_date DATE NOT NULL,
                        note TEXT,
                        created_at DATETIME NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE scheduled_cashflows (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        asset_account_id INTEGER NOT NULL REFERENCES asset_accounts(id) ON DELETE CASCADE,
                        to_asset_account_id INTEGER REFERENCES asset_accounts(id) ON DELETE SET NULL,
                        linked_debt_id INTEGER REFERENCES debt_accounts(id) ON DELETE SET NULL,
                        title VARCHAR(150) NOT NULL,
                        flow_type VARCHAR(16) NOT NULL CHECK (flow_type IN ('deposit', 'debit', 'transfer')),
                        amount NUMERIC(12, 2) NOT NULL,
                        frequency VARCHAR(32) NOT NULL,
                        next_date DATE NOT NULL,
                        end_date DATE,
                        is_active BOOLEAN NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE cashflow_ledger (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        asset_account_id INTEGER NOT NULL REFERENCES asset_accounts(id) ON DELETE CASCADE,
                        to_asset_account_id INTEGER REFERENCES asset_accounts(id) ON DELETE SET NULL,
                        linked_debt_id INTEGER REFERENCES debt_accounts(id) ON DELETE SET NULL,
                        linked_payment_id INTEGER REFERENCES debt_payments(id) ON DELETE SET NULL,
                        scheduled_id INTEGER REFERENCES scheduled_cashflows(id) ON DELETE SET NULL,
                        title VARCHAR(150) NOT NULL,
                        flow_type VARCHAR(16) NOT NULL CHECK (flow_type IN ('deposit', 'debit', 'transfer')),
                        amount NUMERIC(12, 2) NOT NULL,
                        posted_date DATE NOT NULL,
                        is_reversed BOOLEAN NOT NULL DEFAULT 0,
                        reversed_entry_id INTEGER
                    );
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
                    "VALUES (10, 1, 'Checking', 'checking', 1000.00, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO scheduled_cashflows (id, user_id, asset_account_id, title, flow_type, amount, frequency, next_date, is_active) "
                    "VALUES (100, 1, 10, 'Monthly Rent', 'debit', 1500.00, 'monthly', '2026-02-01', 1)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO scheduled_cashflows (id, user_id, asset_account_id, title, flow_type, amount, frequency, next_date, is_active) "
                    "VALUES (101, 1, 10, 'One-Time Tax', 'debit', 300.00, 'one_time', '2026-02-05', 0)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO cashflow_ledger (id, user_id, asset_account_id, scheduled_id, title, flow_type, amount, posted_date, is_reversed) "
                    "VALUES (1, 1, 10, 100, 'Monthly Rent', 'debit', 1500.00, '2026-01-01', 0)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO cashflow_ledger (id, user_id, asset_account_id, scheduled_id, title, flow_type, amount, posted_date, is_reversed) "
                    "VALUES (2, 1, 10, 101, 'One-Time Tax', 'debit', 300.00, '2026-01-05', 0)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO cashflow_ledger (id, user_id, asset_account_id, scheduled_id, title, flow_type, amount, posted_date, is_reversed) "
                    "VALUES (3, 1, 10, NULL, 'Manual ATM', 'debit', 40.00, '2026-01-06', 0)"
                )
            )

        # Idempotent migration runs cleanly twice
        init_db(eng)
        init_db(eng)

        cols = {c["name"] for c in inspect(eng).get_columns("cashflow_ledger")}
        assert "is_recurring" in cols

        with eng.begin() as conn:
            rows = dict(
                conn.execute(text("SELECT id, is_recurring FROM cashflow_ledger")).fetchall()
            )
            assert rows == {1: 1, 2: 0, 3: 0}
    finally:
        eng.dispose()
