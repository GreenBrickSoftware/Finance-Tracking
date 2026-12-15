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


def test_asset_account_last4_and_notes_crud_and_validation(client: TestClient) -> None:
    _register(client, "asset_info_user", "asset_info@example.com")

    # Create with leading-zero last4 and notes
    created = client.post(
        "/api/assets",
        json={
            "name": "Chase Checking",
            "account_type": "checking",
            "account_last4": " 0429 ",
            "notes": "  Joint household operating account  ",
            "balance": 3500.00,
        },
    )
    assert created.status_code == 201
    acc = created.json()
    assert acc["account_last4"] == "0429"
    assert acc["notes"] == "Joint household operating account"

    # Second account with identical name differentiated by different last4, plus blank normalization
    second = client.post(
        "/api/assets",
        json={
            "name": "Chase Checking",
            "account_type": "checking",
            "account_last4": "",
            "notes": "   ",
            "balance": 800.00,
        },
    )
    assert second.status_code == 201
    assert second.json()["account_last4"] is None
    assert second.json()["notes"] is None

    # Invalid account_last4 & overly long notes rejected with 422 and zero DB side effects
    for bad_last4 in ("12", "abcd", "12345", "12-4", "٠٤٢٩", 429):
        resp = client.post(
            "/api/assets",
            json={
                "name": "Invalid Asset",
                "account_type": "savings",
                "account_last4": bad_last4,
                "balance": 100.00,
            },
        )
        assert resp.status_code == 422, f"Expected 422 for account_last4={bad_last4!r}"

    too_long = client.post(
        "/api/assets",
        json={
            "name": "Long Note Asset",
            "account_type": "property",
            "subtype": "primary_home",
            "notes": "n" * 1001,
            "balance": 450000.00,
        },
    )
    assert too_long.status_code == 422
    assert len(client.get("/api/assets").json()) == 2

    # Omitting account_last4 & notes on PATCH preserves existing values
    acc_id = acc["id"]
    bal_upd = client.patch(f"/api/assets/{acc_id}", json={"balance": 3600.00})
    assert bal_upd.status_code == 200
    assert bal_upd.json()["account_last4"] == "0429"
    assert bal_upd.json()["notes"] == "Joint household operating account"

    # Update & clear via PATCH and PUT
    upd = client.patch(
        f"/api/assets/{acc_id}",
        json={"account_last4": "7741", "notes": "Direct deposit account"},
    )
    assert upd.status_code == 200
    assert upd.json()["account_last4"] == "7741"
    assert upd.json()["notes"] == "Direct deposit account"

    cleared_empty = client.put(
        f"/api/assets/{acc_id}",
        json={"account_last4": "", "notes": ""},
    )
    assert cleared_empty.status_code == 200
    assert cleared_empty.json()["account_last4"] is None
    assert cleared_empty.json()["notes"] is None

    re_set = client.patch(
        f"/api/assets/{acc_id}",
        json={"account_last4": "0010", "notes": "Restored note"},
    )
    assert re_set.status_code == 200
    assert re_set.json()["account_last4"] == "0010"
    assert re_set.json()["notes"] == "Restored note"

    cleared_none = client.patch(
        f"/api/assets/{acc_id}",
        json={"account_last4": None, "notes": None},
    )
    assert cleared_none.status_code == 200
    assert cleared_none.json()["account_last4"] is None
    assert cleared_none.json()["notes"] is None

    # Rejected PATCH produces zero DB side effects
    bad_patch = client.patch(f"/api/assets/{acc_id}", json={"account_last4": "abcd"})
    assert bad_patch.status_code == 422
    assert client.get(f"/api/assets/{acc_id}").json()["account_last4"] is None


def test_asset_account_note_edit_roundtrip_list_get_update_clear_and_no_store(
    client: TestClient,
) -> None:
    """Regression test: saving, fetching, updating, and clearing notes on an asset account."""
    _register(client, "asset_note_rt", "asset_note_rt@example.com")

    created = client.post(
        "/api/assets",
        json={
            "name": "Ally High-Yield Savings",
            "account_type": "savings",
            "subtype": None,
            "account_last4": None,
            "notes": None,
            "balance": 12500.00,
        },
    )
    assert created.status_code == 201
    asset = created.json()
    asset_id = asset["id"]
    assert asset["notes"] is None

    # Simulate Edit modal saving a note via full PATCH payload
    patched = client.patch(
        f"/api/assets/{asset_id}",
        json={
            "name": "Ally High-Yield Savings",
            "account_type": "savings",
            "subtype": None,
            "account_last4": "0194",
            "notes": "Emergency fund\n4.20% APY",
            "balance": 12500.00,
        },
    )
    assert patched.status_code == 200
    assert patched.headers.get("cache-control") == "no-store"
    assert patched.json()["account_last4"] == "0194"
    assert patched.json()["notes"] == "Emergency fund\n4.20% APY"

    # Fetch back via both list and detail endpoints (simulating reopening Edit & page reload)
    listed = client.get("/api/assets")
    assert listed.status_code == 200
    assert listed.headers.get("cache-control") == "no-store"
    matched = [item for item in listed.json() if item["id"] == asset_id]
    assert len(matched) == 1
    assert matched[0]["account_last4"] == "0194"
    assert matched[0]["notes"] == "Emergency fund\n4.20% APY"

    fetched = client.get(f"/api/assets/{asset_id}")
    assert fetched.status_code == 200
    assert fetched.headers.get("cache-control") == "no-store"
    assert fetched.json()["notes"] == "Emergency fund\n4.20% APY"

    # Inline balance update must preserve saved notes & account_last4
    bal_updated = client.patch(f"/api/assets/{asset_id}", json={"balance": 13000.00})
    assert bal_updated.status_code == 200
    assert bal_updated.json()["notes"] == "Emergency fund\n4.20% APY"
    assert bal_updated.json()["account_last4"] == "0194"

    # Update note, then clear it via empty string and verify persistence on list & detail endpoints
    updated = client.patch(f"/api/assets/{asset_id}", json={"notes": "6-month reserve target"})
    assert updated.status_code == 200
    assert updated.json()["notes"] == "6-month reserve target"
    assert client.get(f"/api/assets/{asset_id}").json()["notes"] == "6-month reserve target"

    cleared = client.patch(f"/api/assets/{asset_id}", json={"notes": ""})
    assert cleared.status_code == 200
    assert cleared.json()["notes"] is None
    assert client.get("/api/assets").json()[0]["notes"] is None
    assert client.get(f"/api/assets/{asset_id}").json()["notes"] is None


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
    assert debit_body["debt_account"]["is_active"] is True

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

    # Additional strict cross-tenant isolation checks (linked_debt_id, ledger, CRUD verbs)
    client.post("/api/auth/logout")
    client.post(
        "/api/auth/login",
        json={"username": "alice_cf", "password": "StrongPassword123!"},
    )
    alice_debt = client.post(
        "/api/debts",
        json={
            "name": "Alice Loan",
            "category": "personal_loan",
            "balance": 1000.00,
            "apr": 10.0,
            "min_payment": 100.00,
            "due_day": 15,
        },
    ).json()

    client.post("/api/auth/logout")
    client.post(
        "/api/auth/login",
        json={"username": "bob_cf", "password": "StrongPassword123!"},
    )
    bob_asset = client.post(
        "/api/assets",
        json={"name": "Bob Checking", "account_type": "checking", "balance": 1000.00},
    ).json()

    # Bob cannot link a cashflow to Alice's debt
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": bob_asset["id"],
                "linked_debt_id": alice_debt["id"],
                "title": "Cross-tenant linked debt",
                "flow_type": "debit",
                "amount": 100.0,
                "frequency": "monthly",
                "next_date": "2026-12-15",
            },
        ).status_code
        == 404
    )
    # Bob cannot post manual ledger entry against Alice's asset or scheduled cashflow
    assert (
        client.post(
            "/api/cashflows/ledger",
            json={
                "asset_account_id": alice_asset["id"],
                "title": "Hacked Ledger",
                "flow_type": "debit",
                "amount": 50.0,
                "posted_date": "2026-12-01",
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/cashflows/ledger",
            json={
                "asset_account_id": bob_asset["id"],
                "scheduled_id": alice_cf["id"],
                "title": "Hacked Scheduled Ref",
                "flow_type": "debit",
                "amount": 50.0,
                "posted_date": "2026-12-01",
            },
        ).status_code
        == 404
    )
    # Bob cannot read/update/delete Alice's cashflow or asset
    assert client.get(f"/api/cashflows/{alice_cf['id']}").status_code == 404
    assert client.patch(f"/api/cashflows/{alice_cf['id']}", json={"title": "Hacked"}).status_code == 404
    assert client.delete(f"/api/cashflows/{alice_cf['id']}").status_code == 404
    assert client.patch(f"/api/assets/{alice_asset['id']}", json={"name": "Hacked"}).status_code == 404
    assert client.delete(f"/api/assets/{alice_asset['id']}").status_code == 404


def test_biweekly_semimonthly_rollover_and_end_date_boundaries(client: TestClient) -> None:
    _register(client, "rollover_user", "rollover_user@example.com")

    # Unit check: bi_weekly exact 14-day cadence across Dec -> Jan -> Feb -> Mar
    biweekly_occs = iter_cashflow_occurrences(
        anchor_date=date(2026, 12, 4),
        frequency=CashflowFrequency.bi_weekly,
        end_date=None,
        window_start=date(2026, 12, 1),
        window_end=date(2027, 3, 1),
    )
    assert biweekly_occs == [
        date(2026, 12, 4),
        date(2026, 12, 18),
        date(2027, 1, 1),
        date(2027, 1, 15),
        date(2027, 1, 29),
        date(2027, 2, 12),
        date(2027, 2, 26),
    ]

    # Unit check: semi_monthly 1st/15th cadence across year boundary & February + end_date cap
    semi_occs = iter_cashflow_occurrences(
        anchor_date=date(2026, 12, 1),
        frequency=CashflowFrequency.semi_monthly,
        end_date=date(2027, 2, 15),
        window_start=date(2026, 12, 1),
        window_end=date(2027, 3, 15),
    )
    assert semi_occs == [
        date(2026, 12, 1),
        date(2026, 12, 15),
        date(2027, 1, 1),
        date(2027, 1, 15),
        date(2027, 2, 1),
        date(2027, 2, 15),
    ]

    # Unit check: semi_monthly February end-of-month clamping (14th + 15 -> Feb 28)
    assert advance_cashflow_date(date(2027, 2, 14), CashflowFrequency.semi_monthly) == date(2027, 2, 28)
    # Unit check: one_time inside vs outside window
    assert iter_cashflow_occurrences(
        anchor_date=date(2026, 12, 15),
        frequency=CashflowFrequency.one_time,
        end_date=None,
        window_start=date(2026, 12, 1),
        window_end=date(2026, 12, 31),
    ) == [date(2026, 12, 15)]
    assert iter_cashflow_occurrences(
        anchor_date=date(2027, 1, 5),
        frequency=CashflowFrequency.one_time,
        end_date=None,
        window_start=date(2026, 12, 1),
        window_end=date(2026, 12, 31),
    ) == []

    # API integration check: sequential execute rollover for bi_weekly and semi_monthly with exact end_date
    checking = client.post(
        "/api/assets",
        json={"name": "Rollover Checking", "account_type": "checking", "balance": 1000.00},
    ).json()

    # Semi-monthly schedule starting Dec 1 with end_date Jan 1:
    # Exec 1: Dec 1 -> Dec 15 (active, since Dec 15 <= Jan 1)
    # Exec 2: Dec 15 -> Jan 1 (active, since Jan 1 == end_date!)
    # Exec 3: Jan 1 -> Jan 15 (inactive, since Jan 15 > Jan 1!)
    semi_cf = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Semi-Monthly Salary",
            "flow_type": "deposit",
            "amount": 2000.00,
            "frequency": "semi_monthly",
            "next_date": "2026-12-01",
            "end_date": "2027-01-01",
        },
    ).json()

    e1 = client.post(f"/api/cashflows/{semi_cf['id']}/execute", json={"posted_date": "2026-12-01"}).json()
    assert e1["scheduled_cashflow"]["next_date"] == "2026-12-15"
    assert e1["scheduled_cashflow"]["is_active"] is True

    e2 = client.post(f"/api/cashflows/{semi_cf['id']}/execute", json={"posted_date": "2026-12-15"}).json()
    assert e2["scheduled_cashflow"]["next_date"] == "2027-01-01"
    assert e2["scheduled_cashflow"]["is_active"] is True

    e3 = client.post(f"/api/cashflows/{semi_cf['id']}/execute", json={"posted_date": "2027-01-01"}).json()
    assert e3["scheduled_cashflow"]["next_date"] == "2027-01-15"
    assert e3["scheduled_cashflow"]["is_active"] is False

    # Bi-weekly schedule crossing year boundary (Dec 20 -> Jan 3 -> Jan 17)
    bw_cf = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Bi-Weekly Gym",
            "flow_type": "debit",
            "amount": 50.00,
            "frequency": "bi_weekly",
            "next_date": "2026-12-20",
        },
    ).json()
    b1 = client.post(f"/api/cashflows/{bw_cf['id']}/execute", json={"posted_date": "2026-12-20"}).json()
    assert b1["scheduled_cashflow"]["next_date"] == "2027-01-03"
    assert b1["scheduled_cashflow"]["is_active"] is True
    b2 = client.post(f"/api/cashflows/{bw_cf['id']}/execute", json={"posted_date": "2027-01-03"}).json()
    assert b2["scheduled_cashflow"]["next_date"] == "2027-01-17"
    assert b2["scheduled_cashflow"]["is_active"] is True


def test_forecast_no_double_counting_different_due_day_and_inactive_link_fallback(
    client: TestClient,
) -> None:
    _register(client, "nodbl_user", "nodbl_user@example.com")

    checking = client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 5000.00},
    ).json()
    savings = client.post(
        "/api/assets",
        json={"name": "Savings", "account_type": "savings", "balance": 1000.00},
    ).json()

    # Debt A has due_day=20, but its active linked scheduled cashflow runs on day 10!
    linked_debt = client.post(
        "/api/debts",
        json={
            "name": "Autopay Card",
            "category": "credit_card",
            "balance": 3000.00,
            "apr": 19.99,
            "min_payment": 250.00,
            "due_day": 20,
        },
    ).json()
    # Debt B is unlinked with balance ($150) < min_payment ($200) -> only deducted once ($150) over 90 days!
    small_unlinked = client.post(
        "/api/debts",
        json={
            "name": "Small Unlinked",
            "category": "personal_loan",
            "balance": 150.00,
            "apr": 8.0,
            "min_payment": 200.00,
            "due_day": 25,
        },
    ).json()

    linked_cf = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": linked_debt["id"],
            "title": "Autopay Card Scheduled",
            "flow_type": "debit",
            "amount": 250.00,
            "frequency": "monthly",
            "next_date": "2026-12-10",
        },
    ).json()

    # Over 90 days (Dec 1, 2026 -> Mar 1, 2027):
    # - Autopay Card Scheduled runs 3x (Dec 10, Jan 10, Feb 10) = -750
    # - Autopay Card due_day (Dec 20, Jan 20, Feb 20) MUST have ZERO events (no double-counting!)
    # - Small Unlinked runs ONCE on Dec 25 (-150), NOT on Jan 25 or Feb 25!
    # Starting liquid = 6000 -> Ending balance = 6000 - 750 - 150 = 5100
    fc90 = client.get(
        "/api/analytics/cashflow-forecast?days=90&start_date=2026-12-01"
    ).json()
    pts = {p["projection_date"]: p for p in fc90["points"]}

    for scheduled_day in ("2026-12-10", "2027-01-10", "2027-02-10"):
        assert pts[scheduled_day]["delta"] == -250.00
    for due_day_str in ("2026-12-20", "2027-01-20", "2027-02-20"):
        assert pts[due_day_str]["delta"] == 0.00
        assert pts[due_day_str]["events"] == []

    assert pts["2026-12-25"]["delta"] == -150.00
    assert pts["2027-01-25"]["delta"] == 0.00
    assert pts["2027-02-25"]["delta"] == 0.00
    assert fc90["points"][-1]["projected_balance"] == 5100.00

    # Single-account filter on Savings (no cashflows attached) stays flat at $1,000
    fc_savings = client.get(
        f"/api/analytics/cashflow-forecast?days=30&start_date=2026-12-01&asset_account_id={savings['id']}"
    ).json()
    assert fc_savings["starting_liquid_balance"] == 1000.00
    assert fc_savings["points"][-1]["projected_balance"] == 1000.00

    # Deactivating the linked cashflow falls back to projecting the active debt on due_day (Dec 20)
    assert client.patch(f"/api/cashflows/{linked_cf['id']}", json={"is_active": False}).status_code == 200
    fc30_after = client.get(
        "/api/analytics/cashflow-forecast?days=30&start_date=2026-12-01"
    ).json()
    pts_after = {p["projection_date"]: p for p in fc30_after["points"]}
    assert pts_after["2026-12-10"]["delta"] == 0.00
    assert pts_after["2026-12-20"]["delta"] == -250.00
    assert small_unlinked["id"] > 0


def test_property_assets_mortgage_net_worth_and_home_equity(client: TestClient) -> None:
    _register(client, "homeowner", "homeowner@example.com")

    # Reject incompatible subtypes with zero DB side effects
    assert (
        client.post(
            "/api/assets",
            json={"name": "Bad Prop", "account_type": "property", "subtype": "401k", "balance": 300000},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/assets",
            json={
                "name": "Bad Inv",
                "account_type": "investment",
                "subtype": "primary_home",
                "balance": 10000,
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/assets",
            json={
                "name": "Bad Check",
                "account_type": "checking",
                "subtype": "real_estate",
                "balance": 1000,
            },
        ).status_code
        == 422
    )
    assert client.get("/api/assets").json() == []

    # Create Checking ($5,000), Savings ($10,000), Investment ($50,000), and Property assets ($400,000 + $150,000)
    client.post("/api/assets", json={"name": "Checking", "account_type": "checking", "balance": 5000.00})
    client.post("/api/assets", json={"name": "Savings", "account_type": "savings", "balance": 10000.00})
    client.post(
        "/api/assets",
        json={"name": "401k", "account_type": "investment", "subtype": "401k", "balance": 50000.00},
    )
    home = client.post(
        "/api/assets",
        json={
            "name": "Primary Residence",
            "account_type": "property",
            "subtype": "primary_home",
            "balance": 400000.00,
        },
    )
    assert home.status_code == 201
    home_data = home.json()
    assert home_data["account_type"] == "property"
    assert home_data["subtype"] == "primary_home"

    rental = client.post(
        "/api/assets",
        json={
            "name": "Duplex Rental",
            "account_type": "property",
            "subtype": "rental_property",
            "balance": 150000.00,
        },
    )
    assert rental.status_code == 201

    # Inline value edit on property works via PATCH /api/assets/{id}
    patched = client.patch(f"/api/assets/{home_data['id']}", json={"balance": 420000.00})
    assert patched.status_code == 200
    assert patched.json()["balance"] == 420000.00

    # Add a Mortgage ($300,000) and a Credit Card ($5,000)
    mortgage = client.post(
        "/api/debts",
        json={
            "name": "Primary Mortgage",
            "category": "mortgage",
            "balance": 300000.00,
            "apr": 6.25,
            "min_payment": 2100.00,
            "due_day": 1,
        },
    )
    assert mortgage.status_code == 201
    assert mortgage.json()["category"] == "mortgage"

    client.post(
        "/api/debts",
        json={
            "name": "Sapphire Card",
            "category": "credit_card",
            "balance": 5000.00,
            "apr": 21.99,
            "min_payment": 150.00,
            "due_day": 15,
            "credit_limit": 20000.00,
        },
    )

    # Verify Dashboard Summary Net Worth math:
    # Liquid = 15,000 | Investments = 50,000 | Property = 420,000 + 150,000 = 570,000
    # Total Assets = 635,000 | Total Debt = 305,000 | Mortgage Debt = 300,000
    # Home Equity = 570,000 - 300,000 = 270,000 | Net Worth = 635,000 - 305,000 = 330,000
    dash = client.get("/api/analytics/dashboard").json()
    assert dash["liquid_assets"] == 15000.00
    assert dash["investment_assets"] == 50000.00
    assert dash["property_total"] == 570000.00
    assert dash["mortgage_debt"] == 300000.00
    assert dash["home_equity"] == 270000.00
    assert dash["total_assets"] == 635000.00
    assert dash["total_debt"] == 305000.00
    assert dash["net_worth"] == 330000.00

    # Verify liquid cashflow forecast strictly uses Checking + Savings ($15,000), NOT property/investments!
    fc = client.get("/api/analytics/cashflow-forecast?days=30&start_date=2026-12-02").json()
    assert fc["starting_liquid_balance"] == 15000.00

    # Verify payoff simulation includes mortgage cleanly
    sim = client.post(
        "/api/analytics/payoff-simulation",
        json={"strategy": "avalanche", "extra_monthly_payment": 500.00},
    )
    assert sim.status_code == 200
    assert len(sim.json()["avalanche"]["accounts"]) == 2


def test_transfer_validation_execute_asset_to_asset_and_asset_to_debt(client: TestClient) -> None:
    _register(client, "xfer_user", "xfer_user@example.com")

    checking = client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 5000.00},
    ).json()
    savings = client.post(
        "/api/assets",
        json={"name": "Savings", "account_type": "savings", "balance": 2000.00},
    ).json()
    mortgage = client.post(
        "/api/debts",
        json={
            "name": "Home Mortgage",
            "category": "mortgage",
            "balance": 1500.00,
            "apr": 6.0,
            "min_payment": 1500.00,
            "due_day": 1,
        },
    ).json()

    # Refusals with zero DB side effects:
    # 1. Transfer missing both destination asset and linked debt -> 422
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": checking["id"],
                "title": "No Target",
                "flow_type": "transfer",
                "amount": 100.00,
                "frequency": "monthly",
                "next_date": "2026-12-01",
            },
        ).status_code
        == 422
    )
    # 2. Transfer specifying BOTH destination asset and linked debt -> 422
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": checking["id"],
                "to_asset_account_id": savings["id"],
                "linked_debt_id": mortgage["id"],
                "title": "Both Targets",
                "flow_type": "transfer",
                "amount": 100.00,
                "frequency": "monthly",
                "next_date": "2026-12-01",
            },
        ).status_code
        == 422
    )
    # 3. Transfer to same source account -> 422
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": checking["id"],
                "to_asset_account_id": checking["id"],
                "title": "Self Transfer",
                "flow_type": "transfer",
                "amount": 100.00,
                "frequency": "monthly",
                "next_date": "2026-12-01",
            },
        ).status_code
        == 422
    )
    # 4. Non-transfer with to_asset_account_id -> 422
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": checking["id"],
                "to_asset_account_id": savings["id"],
                "title": "Debit with dest",
                "flow_type": "debit",
                "amount": 100.00,
                "frequency": "monthly",
                "next_date": "2026-12-01",
            },
        ).status_code
        == 422
    )
    assert client.get("/api/cashflows").json() == []

    # A. Asset -> Asset Transfer (Checking -> Savings, $500 monthly)
    a2a = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": "Savings Auto-Transfer",
            "flow_type": "transfer",
            "amount": 500.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    )
    assert a2a.status_code == 201
    a2a_id = a2a.json()["id"]

    exec_a2a = client.post(
        f"/api/cashflows/{a2a_id}/execute",
        json={"posted_date": "2026-12-05"},
    )
    assert exec_a2a.status_code == 200
    a2a_res = exec_a2a.json()
    assert a2a_res["asset_account"]["balance"] == 4500.00
    assert a2a_res["destination_asset_account"]["id"] == savings["id"]
    assert a2a_res["destination_asset_account"]["balance"] == 2500.00
    assert a2a_res["ledger_entry"]["flow_type"] == "transfer"
    assert a2a_res["ledger_entry"]["to_asset_account_id"] == savings["id"]
    assert a2a_res["ledger_entry"]["linked_debt_id"] is None
    assert a2a_res["scheduled_cashflow"]["next_date"] == "2027-01-05"
    assert a2a_res["scheduled_cashflow"]["is_active"] is True

    # Filtering ledger by destination account (Savings) includes incoming transfer!
    savings_ledger = client.get(f"/api/cashflows/ledger?asset_account_id={savings['id']}").json()
    assert len(savings_ledger) == 1
    assert savings_ledger[0]["to_asset_account_id"] == savings["id"]

    # B. Asset -> Debt/Mortgage Transfer (Checking -> Mortgage, $1600 one_time overpayment)
    # Deducts Checking (4500 - 1600 = 2900), floors Mortgage at 0.00 while keeping it active,
    # inserts DebtPayment ($1600), logs CashflowLedger with linked_debt_id, deactivates one_time schedule!
    a2d = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": mortgage["id"],
            "title": "Final Mortgage Payoff",
            "flow_type": "transfer",
            "amount": 1600.00,
            "frequency": "one_time",
            "next_date": "2026-12-10",
        },
    )
    assert a2d.status_code == 201
    a2d_id = a2d.json()["id"]

    exec_a2d = client.post(
        f"/api/cashflows/{a2d_id}/execute",
        json={"posted_date": "2026-12-10"},
    )
    assert exec_a2d.status_code == 200
    a2d_res = exec_a2d.json()
    assert a2d_res["asset_account"]["balance"] == 2900.00
    assert a2d_res["destination_asset_account"] is None
    assert a2d_res["debt_account"]["id"] == mortgage["id"]
    assert a2d_res["debt_account"]["balance"] == 0.00
    assert a2d_res["debt_account"]["is_active"] is True
    assert a2d_res["debt_payment"]["amount"] == 1600.00
    assert a2d_res["debt_payment"]["debt_account_id"] == mortgage["id"]
    assert a2d_res["ledger_entry"]["flow_type"] == "transfer"
    assert a2d_res["ledger_entry"]["linked_debt_id"] == mortgage["id"]
    assert a2d_res["scheduled_cashflow"]["is_active"] is False

    # Verify payment persisted on debt payments endpoint
    payments = client.get(f"/api/debts/{mortgage['id']}/payments").json()
    assert len(payments) == 1
    assert payments[0]["amount"] == 1600.00

    # C. Deleting destination asset sets to_asset_account_id=NULL; executing orphaned transfer fails cleanly (400)
    assert client.delete(f"/api/assets/{savings['id']}").status_code == 200
    orphan = client.get(f"/api/cashflows/{a2a_id}").json()
    assert orphan["to_asset_account_id"] is None
    assert client.post(f"/api/cashflows/{a2a_id}/execute").status_code == 400
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2900.00


def test_forecast_transfer_handling_liquid_vs_investment_and_debt(client: TestClient) -> None:
    _register(client, "fc_xfer", "fc_xfer@example.com")

    checking = client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 4000.00},
    ).json()
    savings = client.post(
        "/api/assets",
        json={"name": "Savings", "account_type": "savings", "balance": 1000.00},
    ).json()
    brokerage = client.post(
        "/api/assets",
        json={"name": "Brokerage", "account_type": "investment", "subtype": "brokerage", "balance": 10000.00},
    ).json()
    mortgage = client.post(
        "/api/debts",
        json={
            "name": "Primary Mortgage",
            "category": "mortgage",
            "balance": 250000.00,
            "apr": 6.0,
            "min_payment": 1800.00,
            "due_day": 15,
        },
    ).json()

    # 1. Internal Liquid Transfer: Checking -> Savings ($600 on Dec 5)
    #    - Aggregate liquid cash: NET ZERO ($0.00 delta)
    #    - Checking-only filter: -$600
    #    - Savings-only filter: +$600
    client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": "Move to Savings",
            "flow_type": "transfer",
            "amount": 600.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    )

    # 2. Liquid -> Investment Transfer: Checking -> Brokerage ($400 on Dec 10)
    #    - Aggregate liquid cash: -$400
    client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": brokerage["id"],
            "title": "Monthly Brokerage Contribution",
            "flow_type": "transfer",
            "amount": 400.00,
            "frequency": "monthly",
            "next_date": "2026-12-10",
        },
    )

    # 3. Liquid -> Linked Debt Transfer: Checking -> Primary Mortgage ($1,800 on Dec 12)
    #    - Aggregate liquid cash: -$1,800 on Dec 12, and $0.00 on Dec 15 (NO double-counting of due_day!)
    client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": mortgage["id"],
            "title": "Mortgage Autopay Transfer",
            "flow_type": "transfer",
            "amount": 1800.00,
            "frequency": "monthly",
            "next_date": "2026-12-12",
        },
    )

    # Aggregate 30-day forecast: starting liquid = 4000 + 1000 = 5000
    fc_agg = client.get("/api/analytics/cashflow-forecast?days=30&start_date=2026-12-01").json()
    assert fc_agg["starting_liquid_balance"] == 5000.00
    agg_pts = {p["projection_date"]: p for p in fc_agg["points"]}

    # Dec 5: internal checking -> savings is net-zero!
    assert agg_pts["2026-12-05"]["delta"] == 0.00
    assert agg_pts["2026-12-05"]["projected_balance"] == 5000.00

    # Dec 10: checking -> brokerage reduces liquid cash by $400 -> 4600
    assert agg_pts["2026-12-10"]["delta"] == -400.00
    assert agg_pts["2026-12-10"]["projected_balance"] == 4600.00

    # Dec 12: checking -> mortgage reduces liquid cash by $1800 -> 2800
    assert agg_pts["2026-12-12"]["delta"] == -1800.00
    assert agg_pts["2026-12-12"]["projected_balance"] == 2800.00

    # Dec 15: mortgage due_day MUST NOT be double-counted!
    assert agg_pts["2026-12-15"]["delta"] == 0.00
    assert agg_pts["2026-12-15"]["events"] == []
    assert agg_pts["2026-12-15"]["projected_balance"] == 2800.00

    # Per-account filter: Checking reflects -$600 (Dec 5), -$400 (Dec 10), -$1800 (Dec 12) -> 4000 - 2800 = 1200
    fc_chk = client.get(
        f"/api/analytics/cashflow-forecast?days=30&start_date=2026-12-01&asset_account_id={checking['id']}"
    ).json()
    chk_pts = {p["projection_date"]: p for p in fc_chk["points"]}
    assert chk_pts["2026-12-05"]["delta"] == -600.00
    assert chk_pts["2026-12-05"]["projected_balance"] == 3400.00
    assert chk_pts["2026-12-10"]["projected_balance"] == 3000.00
    assert chk_pts["2026-12-12"]["projected_balance"] == 1200.00

    # Per-account filter: Savings reflects +$600 incoming transfer on Dec 5 -> 1000 + 600 = 1600
    fc_sav = client.get(
        f"/api/analytics/cashflow-forecast?days=30&start_date=2026-12-01&asset_account_id={savings['id']}"
    ).json()
    sav_pts = {p["projection_date"]: p for p in fc_sav["points"]}
    assert sav_pts["2026-12-05"]["delta"] == 600.00
    assert sav_pts["2026-12-05"]["projected_balance"] == 1600.00

    # Cross-tenant refusal on to_asset_account_id
    client.post("/api/auth/logout")
    _register(client, "fc_xfer_other", "fc_xfer_other@example.com")
    other_chk = client.post(
        "/api/assets",
        json={"name": "Other Checking", "account_type": "checking", "balance": 1000.00},
    ).json()
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": other_chk["id"],
                "to_asset_account_id": savings["id"],
                "title": "Cross-tenant transfer",
                "flow_type": "transfer",
                "amount": 50.00,
                "frequency": "one_time",
                "next_date": "2026-12-05",
            },
        ).status_code
        == 404
    )
