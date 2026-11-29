from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from app.models import DebtAccount
from app.schemas.common import PayoffStrategy
from app.services.payoff_engine import simulate_payoff


def _register(client: TestClient, username: str, email: str) -> None:
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 201


def test_debt_summary_zero_and_populated_portfolio(client: TestClient) -> None:
    _register(client, "summary_user", "summary_user@example.com")

    # Zero-debt edge case
    empty = client.get("/api/analytics/debt-summary")
    assert empty.status_code == 200
    assert empty.json() == {
        "total_debt": 0.0,
        "weighted_avg_apr": 0.0,
        "total_monthly_minimums": 0.0,
        "total_credit_balance": 0.0,
        "total_credit_limit": 0.0,
        "credit_utilization_pct": 0.0,
        "active_debt_count": 0,
        "total_debt_count": 0,
    }

    # Add two active revolving cards, one active auto loan (no credit limit), and one inactive paid-off card
    client.post(
        "/api/debts",
        json={
            "name": "Card A",
            "category": "credit_card",
            "balance": 2000.00,
            "apr": 24.0,
            "min_payment": 60.00,
            "due_day": 10,
            "credit_limit": 5000.00,
        },
    )
    client.post(
        "/api/debts",
        json={
            "name": "Card B",
            "category": "line_of_credit",
            "balance": 1000.00,
            "apr": 12.0,
            "min_payment": 40.00,
            "due_day": 20,
            "credit_limit": 5000.00,
        },
    )
    client.post(
        "/api/debts",
        json={
            "name": "Auto Loan",
            "category": "auto_loan",
            "balance": 7000.00,
            "apr": 6.0,
            "min_payment": 250.00,
            "due_day": 15,
            "credit_limit": None,
        },
    )
    client.post(
        "/api/debts",
        json={
            "name": "Paid Off Card",
            "category": "credit_card",
            "balance": 0.00,
            "apr": 29.99,
            "min_payment": 25.00,
            "due_day": 5,
            "credit_limit": 10000.00,
            "is_active": False,
        },
    )

    resp = client.get("/api/analytics/debt-summary")
    assert resp.status_code == 200
    summary = resp.json()

    # Total active debt: 2000 + 1000 + 7000 = 10000
    assert summary["total_debt"] == 10000.0
    # Weighted APR: (2000*24 + 1000*12 + 7000*6) / 10000 = (48000 + 12000 + 42000) / 10000 = 10.2%
    assert summary["weighted_avg_apr"] == 10.2
    # Monthly minimums: 60 + 40 + 250 = 350
    assert summary["total_monthly_minimums"] == 350.0
    # Revolving utilization: (2000 + 1000) / (5000 + 5000) = 30.0%
    assert summary["total_credit_balance"] == 3000.0
    assert summary["total_credit_limit"] == 10000.0
    assert summary["credit_utilization_pct"] == 30.0
    assert summary["active_debt_count"] == 3
    assert summary["total_debt_count"] == 4


def test_payoff_simulation_zero_debt_and_zero_apr_and_mid_month_cascade(client: TestClient) -> None:
    _register(client, "sim_edge", "sim_edge@example.com")

    # 1. Zero-debt edge case
    zero_resp = client.post(
        "/api/analytics/payoff-simulation",
        json={"extra_monthly_payment": 200.0, "start_date": "2026-12-01"},
    )
    assert zero_resp.status_code == 200
    zero_data = zero_resp.json()
    for key in ("minimums_only", "avalanche", "snowball"):
        assert zero_data[key]["months_to_debt_free"] == 0
        assert zero_data[key]["debt_free_date"] is None
        assert zero_data[key]["total_interest"] == 0.0
        assert zero_data[key]["total_paid"] == 0.0
        assert zero_data[key]["timeline"] == []
        assert zero_data[key]["accounts"] == []

    # 2. Zero-APR + paid-off-mid-month cascade edge case:
    # Debt 1: $150 @ 0% APR, min $100 -> pays $100 in month 1, only $50 in month 2 (mid-month surplus $50 cascades!)
    # Debt 2: $350 @ 0% APR, min $100 -> pays $100 in month 1, $150 in month 2 ($100 min + $50 surplus), $100 in month 3 -> paid off in 3 months!
    # Minimums-only (no rollover): Debt 2 takes 4 months ($100, $100, $100, $50).
    client.post(
        "/api/debts",
        json={
            "name": "0% Promo A",
            "category": "credit_card",
            "balance": 150.00,
            "apr": 0.0,
            "min_payment": 100.00,
            "due_day": 1,
        },
    )
    client.post(
        "/api/debts",
        json={
            "name": "0% Promo B",
            "category": "personal_loan",
            "balance": 350.00,
            "apr": 0.0,
            "min_payment": 100.00,
            "due_day": 15,
        },
    )

    sim = client.post(
        "/api/analytics/payoff-simulation",
        json={"extra_monthly_payment": 0.0, "start_date": "2026-12-01"},
    ).json()

    assert sim["minimums_only"]["total_interest"] == 0.0
    assert sim["minimums_only"]["total_paid"] == 500.0
    assert sim["minimums_only"]["months_to_debt_free"] == 4
    assert sim["minimums_only"]["debt_free_date"] == "2027-04-01"

    # Avalanche/Snowball cascade the $50 mid-month surplus in month 2 into Debt B, finishing in 3 months!
    assert sim["avalanche"]["total_interest"] == 0.0
    assert sim["avalanche"]["total_paid"] == 500.0
    assert sim["avalanche"]["months_to_debt_free"] == 3
    assert sim["avalanche"]["debt_free_date"] == "2027-03-01"
    assert sim["months_saved_avalanche_vs_minimums"] == 1
    assert sim["avalanche"]["timeline"][0]["total_balance"] == 500.0
    assert sim["avalanche"]["timeline"][-1]["total_balance"] == 0.0


def test_payoff_simulation_avalanche_beats_snowball_beats_minimums(client: TestClient) -> None:
    _register(client, "sim_compare", "sim_compare@example.com")

    # Large high-APR debt vs small low-APR debt -> Avalanche strictly saves more interest than Snowball
    high_apr = client.post(
        "/api/debts",
        json={
            "name": "High APR Card",
            "category": "credit_card",
            "balance": 4000.00,
            "apr": 26.0,
            "min_payment": 120.00,
            "due_day": 10,
        },
    ).json()
    low_bal = client.post(
        "/api/debts",
        json={
            "name": "Small Low APR Loan",
            "category": "personal_loan",
            "balance": 1200.00,
            "apr": 8.0,
            "min_payment": 60.00,
            "due_day": 20,
        },
    ).json()

    resp = client.post(
        "/api/analytics/payoff-simulation",
        json={"extra_monthly_payment": 200.00, "start_date": "2026-12-01"},
    )
    assert resp.status_code == 200
    data = resp.json()

    mins = data["minimums_only"]
    aval = data["avalanche"]
    snow = data["snowball"]

    assert aval["total_interest"] < snow["total_interest"] < mins["total_interest"]
    assert aval["months_to_debt_free"] <= snow["months_to_debt_free"] < mins["months_to_debt_free"]

    # Avalanche pays off High APR Card first; Snowball pays off Small Low APR Loan first
    assert aval["accounts"][0]["debt_account_id"] == high_apr["id"]
    assert snow["accounts"][0]["debt_account_id"] == low_bal["id"]

    # Interest savings fields match exact differences
    assert data["interest_saved_by_avalanche"] == round(
        snow["total_interest"] - aval["total_interest"], 2
    )
    assert data["interest_saved_by_avalanche"] > 0
    assert data["interest_saved_avalanche_vs_minimums"] == round(
        mins["total_interest"] - aval["total_interest"], 2
    )
    assert data["interest_saved_snowball_vs_minimums"] == round(
        mins["total_interest"] - snow["total_interest"], 2
    )
    assert aval["interest_saved_vs_minimums"] == data["interest_saved_avalanche_vs_minimums"]
    assert snow["interest_saved_vs_minimums"] == data["interest_saved_snowball_vs_minimums"]

    # Lump sum large enough to clear everything immediately pays off at month 0
    lump = client.post(
        "/api/analytics/payoff-simulation",
        json={"lump_sum_payment": 6000.00, "start_date": "2026-12-01"},
    ).json()
    assert lump["avalanche"]["months_to_debt_free"] == 0
    assert lump["avalanche"]["debt_free_date"] == "2026-12-01"
    assert lump["avalanche"]["total_interest"] == 0.0
    assert lump["avalanche"]["total_paid"] == 5200.0


def test_payoff_engine_negative_amortization_terminates_cleanly() -> None:
    debt = DebtAccount(
        id=1,
        user_id=1,
        name="Underpaid Card",
        category="credit_card",
        balance=Decimal("10000.00"),
        apr=Decimal("30.000"),
        min_payment=Decimal("50.00"),  # Monthly interest is $250 > $50 min payment
        due_day=15,
        is_active=True,
    )
    result = simulate_payoff(
        [debt],
        strategy=PayoffStrategy.minimums_only,
        start_date=date(2026, 12, 1),
        max_months=24,
    )
    assert result.capped_at_max_months is True
    assert result.debt_free_date is None
    assert result.months_to_debt_free == 24
    assert result.timeline[-1].total_balance > Decimal("10000.00")


def test_payoff_exact_decimal_interest_accuracy_and_tiebreakers(client: TestClient) -> None:
    _register(client, "exact_sim", "exact_sim@example.com")

    # Hand-verified 2-debt scenario:
    # Debt A: $1000 @ 24% APR (2%/mo), min $100
    # Debt B: $500 @ 12% APR (1%/mo), min $100
    # Inactive Debt C: $9000 @ 29.99% APR (must be completely excluded!)
    debt_a = client.post(
        "/api/debts",
        json={
            "name": "High APR Card",
            "category": "credit_card",
            "balance": 1000.00,
            "apr": 24.0,
            "min_payment": 100.00,
            "due_day": 10,
        },
    ).json()
    debt_b = client.post(
        "/api/debts",
        json={
            "name": "Small Low APR Loan",
            "category": "personal_loan",
            "balance": 500.00,
            "apr": 12.0,
            "min_payment": 100.00,
            "due_day": 20,
        },
    ).json()
    client.post(
        "/api/debts",
        json={
            "name": "Closed High APR",
            "category": "credit_card",
            "balance": 9000.00,
            "apr": 29.99,
            "min_payment": 200.00,
            "due_day": 5,
            "is_active": False,
        },
    )

    resp = client.post(
        "/api/analytics/payoff-simulation",
        json={"extra_monthly_payment": 300.00, "start_date": "2026-12-01"},
    )
    assert resp.status_code == 200
    sim = resp.json()

    # Exact hand-calculated totals:
    # Avalanche: M1 int=25.00, M2 int=16.45, M3 int=7.74 (A paid off), M4 int=0.49 (B paid off) -> 49.68
    assert sim["avalanche"]["months_to_debt_free"] == 4
    assert sim["avalanche"]["total_interest"] == 49.68
    assert sim["avalanche"]["total_paid"] == 1549.68
    assert sim["avalanche"]["accounts"][0]["debt_account_id"] == debt_a["id"]
    assert sim["avalanche"]["accounts"][0]["months_to_payoff"] == 3
    assert sim["avalanche"]["accounts"][1]["debt_account_id"] == debt_b["id"]
    assert sim["avalanche"]["accounts"][1]["months_to_payoff"] == 4

    # Snowball: M1 int=25.00, M2 int=19.45 (B paid off), M3 int=10.89, M4 int=1.11 (A paid off) -> 56.45
    assert sim["snowball"]["months_to_debt_free"] == 4
    assert sim["snowball"]["total_interest"] == 56.45
    assert sim["snowball"]["total_paid"] == 1556.45
    assert sim["snowball"]["accounts"][0]["debt_account_id"] == debt_b["id"]
    assert sim["snowball"]["accounts"][0]["months_to_payoff"] == 2
    assert sim["snowball"]["accounts"][1]["debt_account_id"] == debt_a["id"]
    assert sim["snowball"]["accounts"][1]["months_to_payoff"] == 4

    # Exact Avalanche vs. Snowball interest savings: 56.45 - 49.68 = 6.77
    assert sim["interest_saved_by_avalanche"] == 6.77
    assert sim["minimums_only"]["total_interest"] > sim["snowball"]["total_interest"]
    assert sim["minimums_only"]["months_to_debt_free"] > 4

    # Even with $0 extra payment, freed minimum rollover saves interest & months vs minimums-only
    zero_extra = client.post(
        "/api/analytics/payoff-simulation",
        json={"extra_monthly_payment": 0.0, "start_date": "2026-12-01"},
    ).json()
    assert zero_extra["avalanche"]["total_interest"] < zero_extra["minimums_only"]["total_interest"]
    assert zero_extra["snowball"]["total_interest"] < zero_extra["minimums_only"]["total_interest"]
    assert zero_extra["avalanche"]["months_to_debt_free"] < zero_extra["minimums_only"]["months_to_debt_free"]

    # Negative extra/lump-sum rejected with 422
    assert (
        client.post(
            "/api/analytics/payoff-simulation",
            json={"extra_monthly_payment": -50.0},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/analytics/payoff-simulation",
            json={"lump_sum_payment": -100.0},
        ).status_code
        == 422
    )

    # Partial lump sum targets highest APR in Avalanche vs lowest balance in Snowball
    partial_lump = client.post(
        "/api/analytics/payoff-simulation",
        json={"lump_sum_payment": 500.00, "extra_monthly_payment": 0.0, "start_date": "2026-12-01"},
    ).json()
    assert partial_lump["snowball"]["accounts"][0]["debt_account_id"] == debt_b["id"]
    assert partial_lump["snowball"]["accounts"][0]["months_to_payoff"] == 0
    assert partial_lump["avalanche"]["total_interest"] < partial_lump["snowball"]["total_interest"]


def test_analytics_endpoints_tenant_isolation(client: TestClient) -> None:
    _register(client, "analytics_alice", "analytics_alice@example.com")
    client.post(
        "/api/debts",
        json={
            "name": "Alice Visa",
            "category": "credit_card",
            "balance": 3000.00,
            "apr": 22.0,
            "min_payment": 90.00,
            "due_day": 15,
            "credit_limit": 6000.00,
        },
    )
    client.post(
        "/api/assets",
        json={"name": "Alice Bank", "account_type": "checking", "balance": 5000.00},
    )

    client.post("/api/auth/logout")
    _register(client, "analytics_bob", "analytics_bob@example.com")

    bob_summary = client.get("/api/analytics/debt-summary").json()
    assert bob_summary["total_debt"] == 0.0
    assert bob_summary["active_debt_count"] == 0

    bob_sim = client.post("/api/analytics/payoff-simulation", json={"extra_monthly_payment": 100.0}).json()
    assert bob_sim["avalanche"]["total_paid"] == 0.0
    assert bob_sim["avalanche"]["accounts"] == []

    bob_dash = client.get("/api/analytics/dashboard").json()
    assert bob_dash["total_debt"] == 0.0
    assert bob_dash["total_assets"] == 0.0
    assert bob_dash["net_worth"] == 0.0

    bob_fc = client.get("/api/analytics/cashflow-forecast?days=30&start_date=2026-12-01").json()
    assert bob_fc["starting_liquid_balance"] == 0.0
    assert all(p["delta"] == 0.0 for p in bob_fc["points"])
