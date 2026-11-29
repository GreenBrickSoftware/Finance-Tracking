from datetime import date

from fastapi.testclient import TestClient

from app.schemas.common import CashflowFrequency
from app.services.forecast_engine import advance_cashflow_date, iter_cashflow_occurrences


def _register(client: TestClient, username: str, email: str) -> None:
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 201


def test_frequency_date_advancement_and_occurrence_generation() -> None:
    assert advance_cashflow_date(date(2026, 11, 1), CashflowFrequency.one_time) is None
    assert advance_cashflow_date(date(2026, 11, 1), CashflowFrequency.weekly) == date(2026, 11, 8)
    assert advance_cashflow_date(date(2026, 11, 1), CashflowFrequency.bi_weekly) == date(2026, 11, 15)

    # Semi-monthly 1st & 15th cycle
    assert advance_cashflow_date(date(2026, 11, 1), CashflowFrequency.semi_monthly) == date(2026, 11, 15)
    assert advance_cashflow_date(date(2026, 11, 15), CashflowFrequency.semi_monthly) == date(2026, 12, 1)
    # Semi-monthly 5th & 20th cycle
    assert advance_cashflow_date(date(2026, 11, 5), CashflowFrequency.semi_monthly) == date(2026, 11, 20)
    assert advance_cashflow_date(date(2026, 11, 20), CashflowFrequency.semi_monthly) == date(2026, 12, 5)

    # Monthly clamping across month lengths & leap year
    assert advance_cashflow_date(date(2027, 1, 31), CashflowFrequency.monthly) == date(2027, 2, 28)
    assert advance_cashflow_date(date(2028, 1, 31), CashflowFrequency.monthly) == date(2028, 2, 29)
    assert advance_cashflow_date(date(2026, 11, 15), CashflowFrequency.quarterly) == date(2027, 2, 15)
    assert advance_cashflow_date(date(2026, 11, 15), CashflowFrequency.annually) == date(2027, 11, 15)

    # Anchor day preservation on monthly series: Jan 31 -> Feb 28 -> Mar 31 -> Apr 30
    occs = iter_cashflow_occurrences(
        anchor_date=date(2027, 1, 31),
        frequency=CashflowFrequency.monthly,
        end_date=None,
        window_start=date(2027, 1, 1),
        window_end=date(2027, 5, 1),
    )
    assert occs == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
    ]


def test_asset_crud_subtypes_and_inline_balance_update(client: TestClient) -> None:
    _register(client, "asset_owner", "asset_owner@example.com")

    # Reject subtype on non-investment account with zero DB side effects
    bad = client.post(
        "/api/assets",
        json={"name": "Bad Checking", "account_type": "checking", "subtype": "401k", "balance": 500},
    )
    assert bad.status_code == 422
    assert client.get("/api/assets").json() == []

    checking = client.post(
        "/api/assets",
        json={"name": "Main Checking", "account_type": "checking", "balance": 2500.50},
    ).json()
    savings = client.post(
        "/api/assets",
        json={"name": "Emergency Fund", "account_type": "savings", "balance": 10000.00},
    ).json()

    for subtype in ("401k", "ira", "roth_ira", "brokerage"):
        inv = client.post(
            "/api/assets",
            json={
                "name": f"My {subtype}",
                "account_type": "investment",
                "subtype": subtype,
                "balance": 5000.00,
            },
        )
        assert inv.status_code == 201
        assert inv.json()["subtype"] == subtype

    assert len(client.get("/api/assets").json()) == 6
    assert len(client.get("/api/assets?account_type=investment").json()) == 4

    # Inline balance update via PATCH /api/assets/{id} (primary locked route) and /balance
    patched = client.patch(f"/api/assets/{checking['id']}", json={"balance": 3000.00})
    assert patched.status_code == 200
    assert patched.json()["balance"] == 3000.00

    patched_bal = client.patch(f"/api/assets/{checking['id']}/balance", json={"balance": 3125.75})
    assert patched_bal.status_code == 200
    assert patched_bal.json()["balance"] == 3125.75

    # Refusal: setting subtype on checking via PATCH
    assert (
        client.patch(f"/api/assets/{checking['id']}", json={"subtype": "ira"}).status_code == 422
    )
    assert client.get(f"/api/assets/{checking['id']}").json()["subtype"] is None

    # Delete savings
    assert client.delete(f"/api/assets/{savings['id']}").status_code == 200
    assert client.get(f"/api/assets/{savings['id']}").status_code == 404


def test_scheduled_cashflow_crud_execute_now_deactivation_and_linked_debt(
    client: TestClient,
) -> None:
    _register(client, "cf_owner", "cf_owner@example.com")

    checking = client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 1000.00},
    ).json()
    debt = client.post(
        "/api/debts",
        json={
            "name": "Car Loan",
            "category": "auto_loan",
            "balance": 400.00,
            "apr": 5.0,
            "min_payment": 200.00,
            "due_day": 15,
        },
    ).json()

    # Reject end_date < next_date
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": checking["id"],
                "title": "Bad Dates",
                "flow_type": "debit",
                "amount": 50.0,
                "frequency": "monthly",
                "next_date": "2026-12-15",
                "end_date": "2026-12-01",
            },
        ).status_code
        == 422
    )

    # 1. Recurring deposit with end_date reached after 1 execution
    paycheck = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Biweekly Paycheck",
            "flow_type": "deposit",
            "amount": 1500.00,
            "frequency": "bi_weekly",
            "next_date": "2026-12-01",
            "end_date": "2026-12-10",
        },
    ).json()

    exec_dep = client.post(
        f"/api/cashflows/{paycheck['id']}/execute",
        json={"posted_date": "2026-12-01"},
    )
    assert exec_dep.status_code == 200
    dep_body = exec_dep.json()
    assert dep_body["asset_account"]["balance"] == 2500.00
    assert dep_body["ledger_entry"]["flow_type"] == "deposit"
    assert dep_body["ledger_entry"]["amount"] == 1500.00
    assert dep_body["scheduled_cashflow"]["next_date"] == "2026-12-15"
    # Advanced next_date (2026-12-15) > end_date (2026-12-10) => auto-deactivated!
    assert dep_body["scheduled_cashflow"]["is_active"] is False

    # Re-executing an inactive cashflow is refused with zero side effects
    assert client.post(f"/api/cashflows/{paycheck['id']}/execute").status_code == 400
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2500.00

    # Completed deactivated cashflow still serializes cleanly and respects include_inactive filter
    assert len(client.get("/api/cashflows?include_inactive=true").json()) == 1
    assert len(client.get("/api/cashflows?include_inactive=false").json()) == 0
    assert client.get("/api/users/export?format=json").status_code == 200

    # Edit cashflow title via PATCH /api/cashflows/{id}
    patched_cf = client.patch(
        f"/api/cashflows/{paycheck['id']}",
        json={"title": "Biweekly Paycheck (Completed)"},
    )
    assert patched_cf.status_code == 200
    assert patched_cf.json()["title"] == "Biweekly Paycheck (Completed)"

    # 2. One-time debit linked to Car Loan -> atomically deducts checking AND logs debt payment
    car_cf = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": debt["id"],
            "title": "Car Loan Final Payoff",
            "flow_type": "debit",
            "amount": 400.00,
            "frequency": "one_time",
            "next_date": "2026-12-05",
        },
    ).json()

    exec_debit = client.post(
        f"/api/cashflows/{car_cf['id']}/execute",
        json={"posted_date": "2026-12-05"},
    )
    assert exec_debit.status_code == 200
    debit_body = exec_debit.json()
    assert debit_body["asset_account"]["balance"] == 2100.00
    assert debit_body["scheduled_cashflow"]["is_active"] is False  # one_time auto-deactivates
    assert debit_body["debt_payment"]["amount"] == 400.00
    assert debit_body["debt_account"]["balance"] == 0.00
    assert debit_body["debt_account"]["is_active"] is False

    # Ledger contains both posted entries
    ledger = client.get("/api/cashflows/ledger").json()
    assert len(ledger) == 2

    # Deleting a scheduled cashflow preserves historical ledger rows with scheduled_id=None
    assert client.delete(f"/api/cashflows/{car_cf['id']}").status_code == 200
    ledger_after_del = client.get("/api/cashflows/ledger").json()
    assert len(ledger_after_del) == 2
    assert any(entry["scheduled_id"] is None for entry in ledger_after_del)


def test_cashflow_forecast_30_60_90_no_double_counting_and_net_worth_kpi(
    client: TestClient,
) -> None:
    _register(client, "forecast_user", "forecast_user@example.com")

    # Assets: Checking $1,000 + Savings $500 (liquid = $1,500) + 401k $20,000 (investment)
    checking = client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 1000.00},
    ).json()
    client.post(
        "/api/assets",
        json={"name": "Savings", "account_type": "savings", "balance": 500.00},
    )
    client.post(
        "/api/assets",
        json={
            "name": "Company 401k",
            "account_type": "investment",
            "subtype": "401k",
            "balance": 20000.00,
        },
    )

    # Debts:
    # Linked Debt A: $1,200, min $400, due day 10 -> LINKED to a scheduled debit ($400 on Dec 10)
    # Unlinked Debt B: $800, min $300, due day 12 -> NOT linked (must appear on Dec 12!)
    linked_debt = client.post(
        "/api/debts",
        json={
            "name": "Linked Visa",
            "category": "credit_card",
            "balance": 1200.00,
            "apr": 20.0,
            "min_payment": 400.00,
            "due_day": 10,
            "credit_limit": 4000.00,
        },
    ).json()
    client.post(
        "/api/debts",
        json={
            "name": "Unlinked Loan",
            "category": "personal_loan",
            "balance": 800.00,
            "apr": 10.0,
            "min_payment": 300.00,
            "due_day": 12,
        },
    )

    # Scheduled Cashflows:
    # 1. Rent debit $1,200 on Dec 5 (monthly) -> balance drops to $300
    # 2. Linked Visa Autopay debit $400 on Dec 10 (monthly, linked_debt_id=linked_debt.id) -> balance drops to -$100 (NEGATIVE!)
    # 3. Unlinked Loan auto-projected on Dec 12 (-$300) -> balance drops to -$400
    # 4. Paycheck deposit $2,000 on Dec 15 (bi_weekly) -> balance recovers to +$1,600
    client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Rent",
            "flow_type": "debit",
            "amount": 1200.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    )
    client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": linked_debt["id"],
            "title": "Linked Visa Autopay",
            "flow_type": "debit",
            "amount": 400.00,
            "frequency": "monthly",
            "next_date": "2026-12-10",
        },
    )
    client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Paycheck",
            "flow_type": "deposit",
            "amount": 2000.00,
            "frequency": "bi_weekly",
            "next_date": "2026-12-15",
        },
    )

    # Check 30 / 60 / 90 day windows
    for days in (30, 60, 90):
        fc_resp = client.get(
            f"/api/analytics/cashflow-forecast?days={days}&start_date=2026-12-01&low_balance_threshold=500"
        )
        assert fc_resp.status_code == 200
        fc = fc_resp.json()
        assert len(fc["points"]) == days + 1
        assert fc["starting_liquid_balance"] == 1500.00  # Excludes $20k 401k investment!

    fc30 = client.get(
        "/api/analytics/cashflow-forecast?days=30&start_date=2026-12-01&low_balance_threshold=500"
    ).json()
    points_by_date = {p["projection_date"]: p for p in fc30["points"]}

    # Dec 5: 1500 - 1200 = 300 (low balance < 500, not negative)
    assert points_by_date["2026-12-05"]["projected_balance"] == 300.00
    assert points_by_date["2026-12-05"]["is_negative"] is False
    assert points_by_date["2026-12-05"]["is_low_balance"] is True

    # Dec 10: Linked Visa deducted ONCE (-400, NOT -800!) -> 300 - 400 = -100
    assert points_by_date["2026-12-10"]["delta"] == -400.00
    assert points_by_date["2026-12-10"]["projected_balance"] == -100.00
    assert points_by_date["2026-12-10"]["is_negative"] is True
    assert len(points_by_date["2026-12-10"]["events"]) == 1

    # Dec 12: Unlinked Loan projected (-300) -> -100 - 300 = -400 (lowest balance!)
    assert points_by_date["2026-12-12"]["delta"] == -300.00
    assert points_by_date["2026-12-12"]["projected_balance"] == -400.00
    assert points_by_date["2026-12-12"]["is_negative"] is True

    # Dec 15: Paycheck (+2000) -> -400 + 2000 = 1600
    assert points_by_date["2026-12-15"]["projected_balance"] == 1600.00
    assert points_by_date["2026-12-15"]["is_negative"] is False

    assert fc30["has_negative_balance_warning"] is True
    assert fc30["has_low_balance_warning"] is True
    assert fc30["lowest_balance"] == -400.00
    assert fc30["lowest_balance_date"] == "2026-12-12"
    assert "2026-12-10" in fc30["negative_balance_dates"]
    assert "2026-12-12" in fc30["negative_balance_dates"]

    # Net Worth KPI via primary /api/analytics/dashboard route:
    # (Checking 1000 + Savings 500) + Investments 20000 - Total Debt 2000 = 19500
    dash = client.get("/api/analytics/dashboard")
    assert dash.status_code == 200
    d = dash.json()
    assert d["liquid_assets"] == 1500.00
    assert d["investment_assets"] == 20000.00
    assert d["total_assets"] == 21500.00
    assert d["total_debt"] == 2000.00
    assert d["net_worth"] == 19500.00
    assert d["asset_account_count"] == 3
    assert d["active_debt_count"] == 2
    assert d["upcoming_14d_obligations_amount"] >= 0.0
    assert d["estimated_debt_free_date"] is not None


def test_assets_and_cashflows_tenant_isolation(client: TestClient) -> None:
    _register(client, "alice_cf", "alice_cf@example.com")
    alice_asset = client.post(
        "/api/assets",
        json={"name": "Alice Checking", "account_type": "checking", "balance": 500.00},
    ).json()
    alice_cf = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": alice_asset["id"],
            "title": "Alice Rent",
            "flow_type": "debit",
            "amount": 100.00,
            "frequency": "monthly",
            "next_date": "2026-12-01",
        },
    ).json()

    client.post("/api/auth/logout")
    _register(client, "bob_cf", "bob_cf@example.com")

    assert client.get("/api/assets").json() == []
    assert client.get("/api/cashflows").json() == []
    assert client.get("/api/cashflows/ledger").json() == []
    assert client.get(f"/api/assets/{alice_asset['id']}").status_code == 404
    assert client.patch(f"/api/assets/{alice_asset['id']}/balance", json={"balance": 0}).status_code == 404
    assert client.post(f"/api/cashflows/{alice_cf['id']}/execute").status_code == 404
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": alice_asset["id"],
                "title": "Cross-tenant debit",
                "flow_type": "debit",
                "amount": 50.0,
                "frequency": "one_time",
                "next_date": "2026-12-01",
            },
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/analytics/cashflow-forecast?asset_account_id={alice_asset['id']}").status_code
        == 404
    )
