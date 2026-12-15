from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.database import create_db_engine, init_db


def _register_and_login(client: TestClient, username: str, email: str) -> None:
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 201, resp.text


def _login(client: TestClient, username: str) -> None:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 200, resp.text


def _create_debt(
    client: TestClient,
    *,
    name: str = "Chase Freedom",
    balance: float = 1000.00,
    apr: float = 24.0,
    min_payment: float = 50.00,
    due_day: int = 15,
    credit_limit: float | None = 5000.00,
    is_active: bool = True,
) -> dict:
    resp = client.post(
        "/api/debts",
        json={
            "name": name,
            "category": "credit_card",
            "balance": balance,
            "apr": apr,
            "min_payment": min_payment,
            "due_day": due_day,
            "credit_limit": credit_limit,
            "is_active": is_active,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_debt_charges_and_reconcile_require_auth(client: TestClient) -> None:
    assert client.get("/api/debt-charges").status_code == 401
    assert client.get("/api/debts/1/charges").status_code == 401
    assert client.post("/api/debts/1/charges", json={}).status_code == 401
    assert client.patch("/api/debt-charges/1", json={}).status_code == 401
    assert client.delete("/api/debt-charges/1").status_code == 401
    assert client.post("/api/debts/1/reconcile", json={}).status_code == 401


def test_scheduled_debt_charges_crud_forecast_only_and_monthly_run_rate(
    client: TestClient,
) -> None:
    _register_and_login(client, "charge_crud", "charge_crud@example.com")
    card = _create_debt(client, name="Sapphire", balance=1200.00)

    # Create monthly estimated charge (even with past next_date, must stay forecast-only)
    c1 = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "  Monthly Groceries & Dining  ",
            "estimated_amount": 600.00,
            "frequency": "monthly",
            "next_date": "2026-11-15",
            "note": "  Everyday spending  ",
        },
    )
    assert c1.status_code == 201, c1.text
    charge1 = c1.json()
    assert charge1["title"] == "Monthly Groceries & Dining"
    assert charge1["estimated_amount"] == 600.0
    assert charge1["frequency"] == "monthly"
    assert charge1["is_active"] is True
    assert charge1["note"] == "Everyday spending"
    assert charge1["last_reconciled_date"] is None

    # Balance MUST NOT auto-mutate when scheduling an estimated charge
    refreshed_card = client.get(f"/api/debts/{card['id']}").json()
    assert refreshed_card["balance"] == 1200.0
    assert refreshed_card["has_scheduled_charge"] is True
    assert refreshed_card["estimated_monthly_charge"] == 600.0

    # Add a quarterly charge ($300 -> $100/mo) and a one_time charge ($400 -> $0/mo run-rate)
    c2 = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "Quarterly Insurance",
            "estimated_amount": 300.00,
            "frequency": "quarterly",
            "next_date": "2027-01-10",
        },
    )
    assert c2.status_code == 201
    charge2 = c2.json()

    c3 = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "One-Time Flight",
            "estimated_amount": 400.00,
            "frequency": "one_time",
            "next_date": "2027-01-20",
        },
    )
    assert c3.status_code == 201
    charge3 = c3.json()

    refreshed_card = client.get(f"/api/debts/{card['id']}").json()
    assert refreshed_card["estimated_monthly_charge"] == 700.0

    # List endpoints & filters
    all_charges = client.get("/api/debt-charges").json()
    assert len(all_charges) == 3
    per_debt = client.get(f"/api/debts/{card['id']}/charges").json()
    assert len(per_debt) == 3

    # Validation refusals produce zero side effects
    assert (
        client.post(
            f"/api/debts/{card['id']}/charges",
            json={
                "title": "Bad zero",
                "estimated_amount": 0,
                "frequency": "monthly",
                "next_date": "2027-01-15",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/debts/{card['id']}/charges",
            json={
                "title": "Bad dates",
                "estimated_amount": 50,
                "frequency": "monthly",
                "next_date": "2027-02-15",
                "end_date": "2027-01-15",
            },
        ).status_code
        == 422
    )
    assert len(client.get("/api/debt-charges").json()) == 3

    # Pause charge2 and verify active filter & monthly run-rate drop
    upd = client.patch(
        f"/api/debt-charges/{charge2['id']}",
        json={"is_active": False, "estimated_amount": 360.00},
    )
    assert upd.status_code == 200
    assert upd.json()["is_active"] is False
    assert upd.json()["estimated_amount"] == 360.0
    assert len(client.get("/api/debt-charges?include_inactive=false").json()) == 2
    assert client.get(f"/api/debts/{card['id']}").json()["estimated_monthly_charge"] == 600.0

    # Delete charge3
    del_resp = client.delete(f"/api/debt-charges/{charge3['id']}")
    assert del_resp.status_code == 200
    assert len(client.get("/api/debt-charges").json()) == 2


def test_reconcile_splits_new_spend_and_interest_and_overwrites_single_estimate(
    client: TestClient,
) -> None:
    _register_and_login(client, "reconciler", "reconciler@example.com")
    card = _create_debt(client, name="Everyday Visa", balance=1000.00, apr=24.0)

    sched = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "Monthly Card Spend",
            "estimated_amount": 500.00,
            "frequency": "monthly",
            "next_date": "2026-12-15",
        },
    ).json()

    # Reconcile to $1,642.50: $620.00 exact new spend + $22.50 exact interest
    rec = client.post(
        f"/api/debts/{card['id']}/reconcile",
        json={
            "statement_balance": 1642.50,
            "reconcile_date": "2026-12-15",
            "new_spend_amount": 620.00,
            "interest_amount": 22.50,
            "reconciled_charge_ids": [sched["id"]],
            "note": "December statement",
        },
    )
    assert rec.status_code == 200, rec.text
    body = rec.json()
    assert body["previous_balance"] == 1000.0
    assert body["new_balance"] == 1642.5
    assert body["balance_delta"] == 642.5
    assert body["debt_account"]["balance"] == 1642.5
    assert body["debt_account"]["last_transaction_date"] == "2026-12-15"
    # Recurring estimate automatically overwritten from $500 -> $620 and advanced to Jan 15!
    assert body["debt_account"]["estimated_monthly_charge"] == 620.0

    assert len(body["entries"]) == 2
    by_type = {e["entry_type"]: e for e in body["entries"]}
    assert by_type["charge"]["amount"] == 620.0
    assert by_type["charge"]["note"] == "December statement"
    assert by_type["interest_charge"]["amount"] == 22.5

    assert len(body["updated_scheduled_charges"]) == 1
    updated_sched = body["updated_scheduled_charges"][0]
    assert updated_sched["estimated_amount"] == 620.0
    assert updated_sched["next_date"] == "2027-01-15"
    assert updated_sched["last_reconciled_date"] == "2026-12-15"
    assert updated_sched["is_active"] is True


def test_reconcile_multiple_schedules_zero_spend_one_time_and_refusals(
    client: TestClient,
) -> None:
    _register_and_login(client, "multi_rec", "multi_rec@example.com")
    card = _create_debt(client, name="Multi Card", balance=500.00, apr=18.0)

    s1 = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "Groceries",
            "estimated_amount": 300.00,
            "frequency": "monthly",
            "next_date": "2026-10-15",  # 2 cycles overdue
        },
    ).json()
    s2 = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "Dining",
            "estimated_amount": 100.00,
            "frequency": "monthly",
            "next_date": "2026-12-15",
        },
    ).json()
    s_once = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "Annual Trip",
            "estimated_amount": 250.00,
            "frequency": "one_time",
            "next_date": "2026-12-15",
        },
    ).json()

    # Refusal: breakdown mismatch must produce ZERO DB side effects
    bad = client.post(
        f"/api/debts/{card['id']}/reconcile",
        json={
            "statement_balance": 900.00,
            "reconcile_date": "2026-12-15",
            "new_spend_amount": 300.00,
            "interest_amount": 10.00,  # sum 310 != 400
            "reconciled_charge_ids": [s1["id"]],
        },
    )
    assert bad.status_code == 422
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 500.0
    assert client.get(f"/api/debts/{card['id']}/payments").json() == []
    assert client.get(f"/api/debts/{card['id']}/charges").json()[0]["next_date"] == "2026-10-15"

    # Reconcile s1 + s2 with proportional auto-distribution ($400 total -> $300 & $100 -> $480 -> $360 & $120)
    # Also verify overdue s1 (2026-10-15) advances past reconcile_date (2026-12-15) to 2027-01-15
    rec1 = client.post(
        f"/api/debts/{card['id']}/reconcile",
        json={
            "statement_balance": 995.00,
            "reconcile_date": "2026-12-15",
            "new_spend_amount": 480.00,
            "interest_amount": 15.00,
            "reconciled_charge_ids": [s1["id"], s2["id"]],
        },
    )
    assert rec1.status_code == 200, rec1.text
    upd_map = {c["id"]: c for c in rec1.json()["updated_scheduled_charges"]}
    assert upd_map[s1["id"]]["estimated_amount"] == 360.0
    assert upd_map[s1["id"]]["next_date"] == "2027-01-15"
    assert upd_map[s2["id"]]["estimated_amount"] == 120.0
    assert upd_map[s2["id"]]["next_date"] == "2027-01-15"

    # Reconcile with $0.00 actual new spend (statement balance matches tracked) while advancing s1 + deactivating s_once:
    # Existing recurring estimated_amount ($360) must be preserved intact!
    rec_zero = client.post(
        f"/api/debts/{card['id']}/reconcile",
        json={
            "statement_balance": 995.00,
            "reconcile_date": "2027-01-15",
            "new_spend_amount": 0.00,
            "interest_amount": 0.00,
            "reconciled_charge_ids": [s1["id"], s_once["id"]],
        },
    )
    assert rec_zero.status_code == 200, rec_zero.text
    assert rec_zero.json()["entries"] == []
    zero_map = {c["id"]: c for c in rec_zero.json()["updated_scheduled_charges"]}
    assert zero_map[s1["id"]]["estimated_amount"] == 360.0  # preserved!
    assert zero_map[s1["id"]]["next_date"] == "2027-02-15"
    assert zero_map[s_once["id"]]["is_active"] is False

    # Negative statement delta reconciliation via credit adjustment
    rec_neg = client.post(
        f"/api/debts/{card['id']}/reconcile",
        json={
            "statement_balance": 950.00,
            "reconcile_date": "2027-01-20",
            "adjustment_amount": -45.00,
            "note": "Merchant refund",
        },
    )
    assert rec_neg.status_code == 200
    assert rec_neg.json()["new_balance"] == 950.0
    assert rec_neg.json()["entries"][0]["entry_type"] == "adjustment"
    assert rec_neg.json()["entries"][0]["amount"] == -45.0


def test_estimated_charges_impact_payoff_forecast_dashboard_and_avoid_double_counting(
    client: TestClient,
) -> None:
    _register_and_login(client, "forecaster", "forecaster@example.com")

    checking = client.post(
        "/api/assets",
        json={"name": "Main Checking", "account_type": "checking", "balance": 5000.00},
    ).json()

    # Debt 1: Active balance with monthly recurring spend ($200/mo)
    card1 = _create_debt(
        client,
        name="Active Card",
        balance=2000.00,
        apr=20.0,
        min_payment=100.00,
        due_day=20,
    )
    # Debt 2: $0 balance unlinked card with $400 estimated charge on Jan 5 -> triggers $40 min payment on Jan 25
    card2 = _create_debt(
        client,
        name="Zero Bal Card",
        balance=0.00,
        apr=18.0,
        min_payment=40.00,
        due_day=25,
    )

    ch1 = client.post(
        f"/api/debts/{card1['id']}/charges",
        json={
            "title": "Ongoing Bills",
            "estimated_amount": 200.00,
            "frequency": "monthly",
            "next_date": "2027-01-10",
            "end_date": "2027-06-10",
        },
    ).json()
    client.post(
        f"/api/debts/{card2['id']}/charges",
        json={
            "title": "Monthly Subscriptions",
            "estimated_amount": 400.00,
            "frequency": "monthly",
            "next_date": "2027-01-05",
        },
    )

    # 1. Debt summary & Dashboard KPIs reflect $600/mo combined estimated debt spend
    debt_sum = client.get("/api/analytics/debt-summary").json()
    assert debt_sum["estimated_monthly_debt_charges"] == 600.0
    dash = client.get("/api/analytics/dashboard").json()
    assert dash["estimated_monthly_debt_charges"] == 600.0

    # 2. Payoff simulation: including estimated charges extends payoff and increases interest & total_estimated_charges
    sim_without = client.post(
        "/api/analytics/payoff-simulation",
        json={
            "strategy": "avalanche",
            "extra_monthly_payment": 300.00,
            "start_date": "2027-01-01",
            "include_estimated_charges": False,
        },
    ).json()
    sim_with = client.post(
        "/api/analytics/payoff-simulation",
        json={
            "strategy": "avalanche",
            "extra_monthly_payment": 300.00,
            "start_date": "2027-01-01",
            "include_estimated_charges": True,
        },
    ).json()
    assert sim_without["avalanche"]["total_estimated_charges"] == 0.0
    assert sim_with["avalanche"]["total_estimated_charges"] > 0.0
    assert sim_with["avalanche"]["months_to_debt_free"] > sim_without["avalanche"]["months_to_debt_free"]
    assert sim_with["avalanche"]["total_paid"] > sim_without["avalanche"]["total_paid"]

    # Goal-date solver requires higher extra payment when estimated charges are included
    goal_without = client.post(
        "/api/analytics/payoff-simulation",
        json={
            "strategy": "avalanche",
            "start_date": "2027-01-01",
            "goal_date": "2027-12-31",
            "include_estimated_charges": False,
        },
    ).json()
    goal_with = client.post(
        "/api/analytics/payoff-simulation",
        json={
            "strategy": "avalanche",
            "start_date": "2027-01-01",
            "goal_date": "2027-12-31",
            "include_estimated_charges": True,
        },
    ).json()
    assert (
        goal_with["goal_solution"]["required_extra_monthly_payment"]
        > goal_without["goal_solution"]["required_extra_monthly_payment"]
    )

    # 3. Cashflow forecast: tracks projected_debt_charges_total without directly deducting charges from liquid cash,
    #    AND feeds card2's $400 charge into card2's unlinked balance so its $40 min payment appears on Jan 25!
    fc = client.get(
        "/api/analytics/cashflow-forecast?days=30&start_date=2027-01-01"
    ).json()
    assert fc["projected_debt_charges_total"] == 600.0
    assert fc["estimated_monthly_debt_charges"] == 600.0
    points_by_date = {p["projection_date"]: p for p in fc["points"]}
    # On Jan 5 ($400 card2 charge), liquid cash is unchanged ($5000), while debt_charges_delta is $400
    assert points_by_date["2027-01-05"]["projected_balance"] == 5000.0
    assert points_by_date["2027-01-05"]["debt_charges_delta"] == 400.0
    assert len(points_by_date["2027-01-05"]["debt_charge_events"]) == 1
    # On Jan 20 ($100 card1 min payment) and Jan 25 ($40 card2 min payment), liquid cash drops to $4860
    assert points_by_date["2027-01-20"]["projected_balance"] == 4900.0
    assert points_by_date["2027-01-25"]["projected_balance"] == 4860.0

    # 4. Reconciling ch1 on 2027-01-10 advances ch1.next_date to 2027-02-10, so Jan 2027 forecast does NOT double-count it!
    rec = client.post(
        f"/api/debts/{card1['id']}/reconcile",
        json={
            "statement_balance": 2230.00,
            "reconcile_date": "2027-01-10",
            "new_spend_amount": 210.00,
            "interest_amount": 20.00,
            "reconciled_charge_ids": [ch1["id"]],
        },
    )
    assert rec.status_code == 200
    fc_after = client.get(
        "/api/analytics/cashflow-forecast?days=30&start_date=2027-01-01"
    ).json()
    # Only card2's $400 charge remains in Jan 1..Jan 31; ch1 moved to Feb 10!
    assert fc_after["projected_debt_charges_total"] == 400.0
    assert fc_after["estimated_monthly_debt_charges"] == 610.0  # 210 (updated) + 400

    # Ensure checking account exists and was never mutated by forecast/reconcile
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 5000.0


def test_tenant_isolation_and_backup_restore_roundtrip_with_scheduled_debt_charges(
    client: TestClient,
) -> None:
    _register_and_login(client, "owner_a", "owner_a@example.com")
    debt_a = _create_debt(client, name="Owner A Card", balance=800.00)
    charge_a = client.post(
        f"/api/debts/{debt_a['id']}/charges",
        json={
            "title": "A Monthly Spend",
            "estimated_amount": 350.00,
            "frequency": "monthly",
            "next_date": "2027-01-15",
        },
    ).json()
    # Record a 'charge' entry via reconcile
    rec_a = client.post(
        f"/api/debts/{debt_a['id']}/reconcile",
        json={
            "statement_balance": 1165.00,
            "reconcile_date": "2027-01-15",
            "new_spend_amount": 350.00,
            "interest_amount": 15.00,
            "reconciled_charge_ids": [charge_a["id"]],
        },
    )
    assert rec_a.status_code == 200

    # Export JSON and CSV before switching users
    export_json = client.get("/api/users/export?format=json").json()
    assert len(export_json["scheduled_debt_charges"]) == 1
    assert export_json["scheduled_debt_charges"][0]["title"] == "A Monthly Spend"
    assert any(p["entry_type"] == "charge" for p in export_json["debt_payments"])

    export_csv = client.get("/api/users/export?format=csv").text
    assert "scheduled_debt_charge" in export_csv
    assert "A Monthly Spend" in export_csv

    # Switch to User B and verify strict tenant isolation
    client.post("/api/auth/logout")
    _register_and_login(client, "owner_b", "owner_b@example.com")
    debt_b = _create_debt(client, name="Owner B Card", balance=200.00)

    assert client.get("/api/debt-charges").json() == []
    assert client.get(f"/api/debts/{debt_a['id']}/charges").status_code == 404
    assert client.patch(f"/api/debt-charges/{charge_a['id']}", json={"title": "Hacked"}).status_code == 404
    assert client.delete(f"/api/debt-charges/{charge_a['id']}").status_code == 404
    assert (
        client.post(
            f"/api/debts/{debt_a['id']}/reconcile",
            json={
                "statement_balance": 1200.00,
                "reconcile_date": "2027-01-16",
                "new_spend_amount": 35.00,
            },
        ).status_code
        == 404
    )
    # User B cannot reference User A's charge_id inside User B's reconcile
    assert (
        client.post(
            f"/api/debts/{debt_b['id']}/reconcile",
            json={
                "statement_balance": 250.00,
                "reconcile_date": "2027-01-16",
                "new_spend_amount": 50.00,
                "reconciled_charge_ids": [charge_a["id"]],
            },
        ).status_code
        == 404
    )

    # Restore Owner A's JSON backup into Owner B and verify scheduled_debt_charges + charge entries restore cleanly
    preview = client.post(
        "/api/users/me/restore",
        json={"backup": export_json, "dry_run": True, "confirm": False},
    ).json()
    assert preview["valid"] is True
    assert preview["counts"]["scheduled_debt_charges"] == 1

    restored = client.post(
        "/api/users/me/restore",
        json={"backup": export_json, "dry_run": False, "confirm": True},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["restored"] is True
    b_charges = client.get("/api/debt-charges").json()
    assert len(b_charges) == 1
    assert b_charges[0]["title"] == "A Monthly Spend"
    assert b_charges[0]["estimated_amount"] == 350.0
    assert b_charges[0]["debt_account_id"] != debt_a["id"]  # remapped cleanly to B's new debt ID

    # Verify Owner A's data is completely intact
    client.post("/api/auth/logout")
    _login(client, "owner_a")
    assert client.get(f"/api/debts/{debt_a['id']}").json()["balance"] == 1165.0
    assert len(client.get("/api/debt-charges").json()) == 1


def test_sqlite_migration_upgrades_pre_ft33_db_for_charge_entry_and_table(
    tmp_path: Path,
) -> None:
    """Verify a pre-FT-33 SQLite DB migrates losslessly to support entry_type='charge' and scheduled_debt_charges."""
    db_file = tmp_path / "pre_ft33.db"
    pre_engine = create_db_engine(str(db_file))
    try:
        with pre_engine.begin() as conn:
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
                    CREATE TABLE debt_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        category VARCHAR(32) NOT NULL CHECK (category IN ('credit_card', 'personal_loan', 'auto_loan', 'student_loan', 'line_of_credit', 'mortgage')),
                        account_last4 VARCHAR(4),
                        notes TEXT,
                        balance NUMERIC(12, 2) NOT NULL CHECK (balance >= 0),
                        original_balance NUMERIC(12, 2),
                        apr NUMERIC(6, 3) NOT NULL CHECK (apr >= 0),
                        min_payment NUMERIC(12, 2) NOT NULL CHECK (min_payment >= 0),
                        due_day INTEGER NOT NULL CHECK (due_day >= 1 AND due_day <= 31),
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
                    CREATE TABLE asset_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        name VARCHAR(150) NOT NULL,
                        account_type VARCHAR(32) NOT NULL CHECK (account_type IN ('checking', 'savings', 'investment', 'property')),
                        subtype VARCHAR(32),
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
                    CREATE TABLE debt_payments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        debt_account_id INTEGER NOT NULL REFERENCES debt_accounts(id) ON DELETE CASCADE,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        source_asset_id INTEGER REFERENCES asset_accounts(id) ON DELETE SET NULL,
                        entry_type VARCHAR(32) NOT NULL DEFAULT 'payment' CHECK (entry_type IN ('payment', 'interest_charge', 'fee', 'adjustment')),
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
                    "INSERT INTO users (id, username, email, password_hash, created_at) "
                    "VALUES (1, 'pre33', 'pre33@example.com', 'hash', '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_accounts (id, user_id, name, category, balance, apr, min_payment, due_day, is_active, updated_at) "
                    "VALUES (10, 1, 'Legacy Card', 'credit_card', 900.00, 19.990, 35.00, 15, 1, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO debt_payments (id, debt_account_id, user_id, entry_type, amount, payment_date, note, created_at) "
                    "VALUES (20, 10, 1, 'interest_charge', 15.00, '2026-11-15', 'Old interest', '2026-11-15 00:00:00')"
                )
            )

        # Idempotent migration
        init_db(pre_engine)
        init_db(pre_engine)

        inspector = inspect(pre_engine)
        assert "scheduled_debt_charges" in set(inspector.get_table_names())

        with pre_engine.begin() as conn:
            # Existing row preserved verbatim
            row = conn.execute(
                text("SELECT entry_type, amount, note FROM debt_payments WHERE id = 20")
            ).one()
            assert row[0] == "interest_charge"
            assert Decimal(str(row[1])) == Decimal("15.00")
            assert row[2] == "Old interest"

            # New 'charge' entry_type succeeds after migration
            conn.execute(
                text(
                    "INSERT INTO debt_payments (debt_account_id, user_id, entry_type, amount, payment_date, note, created_at) "
                    "VALUES (10, 1, 'charge', 250.00, '2026-12-15', 'New spend', '2026-12-15 00:00:00')"
                )
            )
            # New scheduled_debt_charges row succeeds and cascades on debt/user delete
            conn.execute(
                text(
                    "INSERT INTO scheduled_debt_charges (user_id, debt_account_id, title, estimated_amount, frequency, next_date, is_active, created_at, updated_at) "
                    "VALUES (1, 10, 'Est Spend', 400.00, 'monthly', '2027-01-15', 1, '2026-12-15 00:00:00', '2026-12-15 00:00:00')"
                )
            )
            assert conn.execute(text("PRAGMA foreign_key_check;")).fetchall() == []

        # CHECK constraint on scheduled_debt_charges rejects non-positive estimated_amount
        with pytest.raises(IntegrityError):
            with pre_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO scheduled_debt_charges (user_id, debt_account_id, title, estimated_amount, frequency, next_date, is_active, created_at, updated_at) "
                        "VALUES (1, 10, 'Bad Est', 0.00, 'monthly', '2027-01-15', 1, '2026-12-15 00:00:00', '2026-12-15 00:00:00')"
                    )
                )

        # Cascade delete from users removes scheduled_debt_charges
        with pre_engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = 1"))
            assert conn.execute(text("SELECT COUNT(*) FROM scheduled_debt_charges")).scalar() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM debt_payments")).scalar() == 0
    finally:
        pre_engine.dispose()


def test_explicit_multi_schedule_reconcile_and_plan_vs_actual_excludes_charge_from_paid(
    client: TestClient,
) -> None:
    _register_and_login(client, "plan_charge", "plan_charge@example.com")
    card = _create_debt(client, name="Rewards Card", balance=1000.00, apr=20.0, min_payment=100.00)

    # Save an active payoff plan starting 2026-11-01
    plan_resp = client.put(
        "/api/analytics/payoff-plan",
        json={
            "strategy": "avalanche",
            "extra_monthly_payment": 200.00,
            "plan_start_date": "2026-11-01",
            "include_estimated_charges": False,
        },
    )
    assert plan_resp.status_code == 200, plan_resp.text

    s1 = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "Groceries",
            "estimated_amount": 250.00,
            "frequency": "monthly",
            "next_date": "2026-11-15",
        },
    ).json()
    s2 = client.post(
        f"/api/debts/{card['id']}/charges",
        json={
            "title": "Gas",
            "estimated_amount": 150.00,
            "frequency": "monthly",
            "next_date": "2026-11-15",
        },
    ).json()

    # Reconcile with explicit per-schedule actual spend ($310 + $90 = $400) + $18 interest
    rec = client.post(
        f"/api/debts/{card['id']}/reconcile",
        json={
            "statement_balance": 1418.00,
            "reconcile_date": "2026-11-15",
            "new_spend_amount": 400.00,
            "interest_amount": 18.00,
            "reconciled_charge_ids": [s1["id"], s2["id"]],
            "updated_charge_estimates": [
                {"charge_id": s1["id"], "estimated_amount": 310.00},
                {"charge_id": s2["id"], "estimated_amount": 90.00},
            ],
        },
    )
    assert rec.status_code == 200, rec.text
    upd = {c["id"]: c for c in rec.json()["updated_scheduled_charges"]}
    assert upd[s1["id"]]["estimated_amount"] == 310.0
    assert upd[s2["id"]]["estimated_amount"] == 90.0

    # Log a real $300 payment on 2026-11-20 -> balance drops to $1,118.00
    pmt = client.post(
        f"/api/debts/{card['id']}/payments",
        json={"entry_type": "payment", "amount": 300.00, "payment_date": "2026-11-20"},
    )
    assert pmt.status_code == 201

    # Plan vs Actual: actual_paid_to_date must count ONLY the $300 payment (NOT the $400 charge or $18 interest)
    comp = client.get("/api/analytics/payoff-plan/comparison?as_of_date=2026-11-30").json()
    assert comp["actual_paid_to_date"] == 300.0
    assert comp["actual_remaining_balance"] == 1118.0
