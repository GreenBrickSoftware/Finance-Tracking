from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DebtAccount, PayoffPlan
from app.schemas.common import PayoffStrategy
from app.services.payoff_engine import simulate_payoff, solve_goal_date_payoff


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
        "estimated_monthly_debt_charges": 0.0,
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


def test_goal_date_solver_precision_formats_and_validation(client: TestClient) -> None:
    _register(client, "goal_solver", "goal_solver@example.com")

    client.post(
        "/api/debts",
        json={
            "name": "High APR Card",
            "category": "credit_card",
            "balance": 4000.00,
            "apr": 24.0,
            "min_payment": 100.00,
            "due_day": 10,
        },
    )
    client.post(
        "/api/debts",
        json={
            "name": "Small Loan",
            "category": "personal_loan",
            "balance": 1500.00,
            "apr": 8.0,
            "min_payment": 60.00,
            "due_day": 20,
        },
    )

    # 1. Solve for exact 12-month goal date (YYYY-MM-DD) under Avalanche
    resp_aval = client.post(
        "/api/analytics/payoff-simulation",
        json={
            "strategy": "avalanche",
            "start_date": "2026-12-01",
            "goal_date": "2027-12-01",
        },
    )
    assert resp_aval.status_code == 200
    data_aval = resp_aval.json()
    sol = data_aval["goal_solution"]
    assert sol is not None
    assert sol["strategy"] == "avalanche"
    assert sol["is_feasible"] is True
    assert sol["already_achievable_with_minimums"] is False
    assert sol["target_months"] == 12
    assert sol["total_monthly_minimums"] == 160.0
    assert sol["required_extra_monthly_payment"] > 0
    assert sol["required_monthly_payment"] == round(
        sol["total_monthly_minimums"] + sol["required_extra_monthly_payment"], 2
    )
    assert data_aval["avalanche"]["months_to_debt_free"] <= 12
    assert data_aval["avalanche"]["debt_free_date"] <= "2027-12-01"

    # Cent-level optimality: 1 cent less extra payment takes > 12 months
    one_cent_less = round(sol["required_extra_monthly_payment"] - 0.01, 2)
    check_less = client.post(
        "/api/analytics/payoff-simulation",
        json={
            "strategy": "avalanche",
            "start_date": "2026-12-01",
            "extra_monthly_payment": one_cent_less,
        },
    ).json()
    assert check_less["avalanche"]["months_to_debt_free"] > 12

    # 2. Solve with YYYY-MM goal_date format under Snowball (should require >= Avalanche payment)
    resp_snow = client.post(
        "/api/analytics/payoff-simulation",
        json={
            "strategy": "snowball",
            "start_date": "2026-12-01",
            "goal_date": "2027-12",
        },
    )
    assert resp_snow.status_code == 200
    snow_sol = resp_snow.json()["goal_solution"]
    assert snow_sol["strategy"] == "snowball"
    assert snow_sol["goal_date"] == "2027-12-31"
    assert snow_sol["target_months"] == 12
    assert snow_sol["required_monthly_payment"] >= sol["required_monthly_payment"]
    assert resp_snow.json()["snowball"]["months_to_debt_free"] <= 12

    # 3. Far-out goal date already achievable with minimums + rollover ($0 extra)
    resp_far = client.post(
        "/api/analytics/payoff-simulation",
        json={
            "strategy": "avalanche",
            "start_date": "2026-12-01",
            "goal_date": "2036-12-01",
        },
    )
    assert resp_far.status_code == 200
    far_sol = resp_far.json()["goal_solution"]
    assert far_sol["already_achievable_with_minimums"] is True
    assert far_sol["required_extra_monthly_payment"] == 0.0
    assert far_sol["required_monthly_payment"] == 160.0

    # 4. Negative amortization debt solved cleanly by unit solver
    neg_debt = DebtAccount(
        id=99,
        user_id=1,
        name="NegAm Card",
        category="credit_card",
        balance=Decimal("10000.00"),
        apr=Decimal("30.000"),
        min_payment=Decimal("50.00"),
        due_day=15,
        is_active=True,
    )
    neg_sol, neg_sim = solve_goal_date_payoff(
        [neg_debt],
        strategy=PayoffStrategy.avalanche,
        goal_date=date(2027, 12, 1),
        start_date=date(2026, 12, 1),
    )
    assert neg_sol.is_feasible is True
    assert neg_sol.required_extra_monthly_payment > Decimal("800.00")
    assert neg_sim.capped_at_max_months is False
    assert neg_sim.months_to_debt_free == 12

    # 5. Unreachable past, same-day, too-short, malformed, or minimums_only rejected with 422
    for bad_payload in (
        {"strategy": "avalanche", "start_date": "2026-12-01", "goal_date": "2026-11-01"},
        {"strategy": "avalanche", "start_date": "2026-12-01", "goal_date": "2026-12-01"},
        {"strategy": "avalanche", "start_date": "2026-12-01", "goal_date": "2026-12-15"},
        {"strategy": "avalanche", "start_date": "2026-12-01", "goal_date": "not-a-date"},
        {"strategy": "minimums_only", "start_date": "2026-12-01", "goal_date": "2027-12-01"},
    ):
        bad_resp = client.post("/api/analytics/payoff-simulation", json=bad_payload)
        assert bad_resp.status_code == 422, f"Expected 422 for {bad_payload}, got {bad_resp.status_code}"


def test_ordered_payoff_plan_priority_and_rollover(client: TestClient) -> None:
    _register(client, "order_user", "order_user@example.com")

    d_mid = client.post(
        "/api/debts",
        json={
            "name": "Mid APR Auto",
            "category": "auto_loan",
            "balance": 3000.00,
            "apr": 14.0,
            "min_payment": 120.00,
            "due_day": 10,
        },
    ).json()
    d_high = client.post(
        "/api/debts",
        json={
            "name": "High APR Card",
            "category": "credit_card",
            "balance": 2000.00,
            "apr": 26.0,
            "min_payment": 80.00,
            "due_day": 15,
        },
    ).json()
    d_small = client.post(
        "/api/debts",
        json={
            "name": "Small Low APR",
            "category": "personal_loan",
            "balance": 600.00,
            "apr": 6.0,
            "min_payment": 50.00,
            "due_day": 20,
        },
    ).json()
    client.post(
        "/api/debts",
        json={
            "name": "Inactive Card",
            "category": "credit_card",
            "balance": 5000.00,
            "apr": 29.99,
            "min_payment": 150.00,
            "due_day": 5,
            "is_active": False,
        },
    )

    sim = client.post(
        "/api/analytics/payoff-simulation",
        json={"extra_monthly_payment": 250.00, "start_date": "2026-12-01"},
    ).json()

    aval_order = sim["avalanche"]["payoff_order"]
    assert len(aval_order) == 3
    assert [step["priority"] for step in aval_order] == [1, 2, 3]
    assert [step["debt_account_id"] for step in aval_order] == [
        d_high["id"],
        d_mid["id"],
        d_small["id"],
    ]
    assert aval_order[0]["initial_balance"] == 2000.0
    assert aval_order[0]["apr"] == 26.0
    assert aval_order[0]["min_payment"] == 80.0
    assert aval_order[0]["rollover_amount"] == 0.0
    assert aval_order[0]["focused_monthly_payment"] == 330.0  # 80 min + 250 extra
    assert aval_order[1]["rollover_amount"] == 80.0
    assert aval_order[1]["focused_monthly_payment"] == 450.0  # 120 + 250 + 80
    assert aval_order[2]["rollover_amount"] == 200.0  # 80 + 120
    assert aval_order[2]["focused_monthly_payment"] == 500.0  # 50 + 250 + 200
    assert all(step["target_payoff_date"] is not None for step in aval_order)

    snow_order = sim["snowball"]["payoff_order"]
    assert len(snow_order) == 3
    assert [step["priority"] for step in snow_order] == [1, 2, 3]
    assert [step["debt_account_id"] for step in snow_order] == [
        d_small["id"],
        d_high["id"],
        d_mid["id"],
    ]
    assert snow_order[0]["focused_monthly_payment"] == 300.0  # 50 min + 250 extra
    assert snow_order[1]["rollover_amount"] == 50.0


def test_payoff_plan_persistence_crud_cascade_and_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    _register(client, "plan_alice", "plan_alice@example.com")

    # Initially no active plan
    empty_plan = client.get("/api/analytics/payoff-plan")
    assert empty_plan.status_code == 200
    assert empty_plan.json() is None

    # Refusal when no active debts exist (zero DB side effects)
    no_debt_resp = client.put(
        "/api/analytics/payoff-plan",
        json={"strategy": "avalanche", "extra_monthly_payment": 150.0},
    )
    assert no_debt_resp.status_code == 422
    assert db_session.scalar(select(func.count(PayoffPlan.id))) == 0

    client.post(
        "/api/debts",
        json={
            "name": "Alice Visa",
            "category": "credit_card",
            "balance": 3000.00,
            "apr": 22.0,
            "min_payment": 90.00,
            "due_day": 15,
        },
    )

    # Refusal for past goal_date (zero DB side effects)
    bad_goal = client.put(
        "/api/analytics/payoff-plan",
        json={
            "strategy": "avalanche",
            "plan_start_date": "2026-12-01",
            "goal_date": "2026-10-01",
        },
    )
    assert bad_goal.status_code == 422
    assert db_session.scalar(select(func.count(PayoffPlan.id))) == 0

    # Create active plan via goal_date
    created = client.put(
        "/api/analytics/payoff-plan",
        json={
            "strategy": "avalanche",
            "plan_start_date": "2026-12-01",
            "goal_date": "2027-12",
        },
    )
    assert created.status_code == 200
    plan = created.json()
    assert plan["strategy"] == "avalanche"
    assert plan["goal_date"] == "2027-12-31"
    assert plan["baseline_total_debt"] == 3000.0
    assert plan["target_monthly_payment"] == round(90.0 + plan["extra_monthly_payment"], 2)
    assert plan["projected_months_to_debt_free"] == 12
    assert len(plan["payoff_order"]) == 1
    assert len(plan["monthly_schedule"]) == 13  # month 0 .. month 12

    # GET returns persisted plan
    fetched = client.get("/api/analytics/payoff-plan")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == plan["id"]
    assert fetched.json()["target_monthly_payment"] == plan["target_monthly_payment"]

    # PUT replaces existing plan in-place (still 1 row for Alice)
    updated = client.put(
        "/api/analytics/payoff-plan",
        json={
            "strategy": "snowball",
            "plan_start_date": "2026-12-01",
            "extra_monthly_payment": 310.0,
        },
    )
    assert updated.status_code == 200
    updated_plan = updated.json()
    assert updated_plan["id"] == plan["id"]
    assert updated_plan["strategy"] == "snowball"
    assert updated_plan["goal_date"] is None
    assert updated_plan["extra_monthly_payment"] == 310.0
    assert updated_plan["target_monthly_payment"] == 400.0
    assert db_session.scalar(select(func.count(PayoffPlan.id))) == 1

    # Tenant isolation: Bob sees null plan and 404 comparison; Bob's plan does not affect Alice
    client.post("/api/auth/logout")
    _register(client, "plan_bob", "plan_bob@example.com")
    assert client.get("/api/analytics/payoff-plan").json() is None
    assert client.get("/api/analytics/payoff-plan/comparison").status_code == 404

    client.post(
        "/api/debts",
        json={
            "name": "Bob Loan",
            "category": "personal_loan",
            "balance": 1000.00,
            "apr": 10.0,
            "min_payment": 100.00,
            "due_day": 5,
        },
    )
    bob_plan = client.put(
        "/api/analytics/payoff-plan",
        json={"strategy": "avalanche", "extra_monthly_payment": 100.0},
    ).json()
    assert bob_plan["baseline_total_debt"] == 1000.0
    assert db_session.scalar(select(func.count(PayoffPlan.id))) == 2

    # DELETE clears Bob's plan only
    del_resp = client.delete("/api/analytics/payoff-plan")
    assert del_resp.status_code == 200
    assert client.get("/api/analytics/payoff-plan").json() is None
    assert db_session.scalar(select(func.count(PayoffPlan.id))) == 1

    # Re-create Bob's plan, then delete Alice's account -> verify ON DELETE CASCADE removes Alice's plan only
    client.put(
        "/api/analytics/payoff-plan",
        json={"strategy": "avalanche", "extra_monthly_payment": 50.0},
    )
    assert db_session.scalar(select(func.count(PayoffPlan.id))) == 2

    client.post("/api/auth/logout")
    login_a = client.post(
        "/api/auth/login",
        json={"username": "plan_alice", "password": "StrongPassword123!"},
    )
    assert login_a.status_code == 200
    assert client.delete("/api/users/me").status_code == 200
    assert db_session.scalar(select(func.count(PayoffPlan.id))) == 1


def test_plan_vs_actual_historical_analytics_statuses_and_series(client: TestClient) -> None:
    _register(client, "pva_user", "pva_user@example.com")

    # 404 when no plan exists
    assert client.get("/api/analytics/payoff-plan/comparison").status_code == 404

    debt_a = client.post(
        "/api/debts",
        json={
            "name": "Card A",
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
            "name": "Loan B",
            "category": "personal_loan",
            "balance": 500.00,
            "apr": 12.0,
            "min_payment": 100.00,
            "due_day": 20,
        },
    ).json()

    # Save plan starting 2026-09-01 with extra $200 => $400/mo target ($200 mins + $200 extra)
    # Schedule: 2026-09 (M0: paid 0, bal 1500), 2026-10 (M1: paid 400), 2026-11 (M2: paid 800), ...
    saved = client.put(
        "/api/analytics/payoff-plan",
        json={
            "strategy": "avalanche",
            "extra_monthly_payment": 200.0,
            "plan_start_date": "2026-09-01",
        },
    )
    assert saved.status_code == 200
    plan = saved.json()
    assert plan["target_monthly_payment"] == 400.0

    # 1. Behind scenario: log $150 in Oct and $100 in Nov ($250 actual vs $800 planned as of 2026-11-29)
    client.post(
        f"/api/debts/{debt_a['id']}/payments",
        json={"amount": 150.0, "payment_date": "2026-10-10", "note": "Oct partial"},
    )
    client.post(
        f"/api/debts/{debt_b['id']}/payments",
        json={"amount": 100.0, "payment_date": "2026-11-12", "note": "Nov min"},
    )

    behind = client.get("/api/analytics/payoff-plan/comparison?as_of_date=2026-11-29")
    assert behind.status_code == 200
    b_data = behind.json()
    assert b_data["planned_paid_to_date"] == 800.0
    assert b_data["actual_paid_to_date"] == 250.0
    assert b_data["payment_variance"] == -550.0
    assert b_data["actual_remaining_balance"] == 1250.0  # 1500 - 250
    assert b_data["status"] == "behind"
    assert [pt["month"] for pt in b_data["series"]] == ["2026-09", "2026-10", "2026-11"]
    assert b_data["series"][0]["actual_monthly_paid"] == 0.0
    assert b_data["series"][1]["actual_monthly_paid"] == 150.0
    assert b_data["series"][1]["actual_cumulative_paid"] == 150.0
    assert b_data["series"][2]["actual_monthly_paid"] == 100.0
    assert b_data["series"][2]["actual_cumulative_paid"] == 250.0
    assert b_data["series"][2]["actual_balance"] == 1250.0
    assert b_data["series"][1]["actual_balance"] == 1350.0  # 1250 + 100
    assert b_data["series"][0]["actual_balance"] == 1500.0  # 1350 + 150

    # 2. On-track scenario: add $550 more in Nov -> total $800 actual vs $800 planned
    client.post(
        f"/api/debts/{debt_a['id']}/payments",
        json={"amount": 550.0, "payment_date": "2026-11-20", "note": "Catch up"},
    )
    on_track = client.get("/api/analytics/payoff-plan/comparison?as_of_date=2026-11-29").json()
    assert on_track["actual_paid_to_date"] == 800.0
    assert on_track["payment_variance"] == 0.0
    assert on_track["status"] == "on_track"
    assert on_track["actual_remaining_balance"] == 700.0

    # 3. Ahead scenario: pay an extra $300 in Nov -> total $1100 actual vs $800 planned
    client.post(
        f"/api/debts/{debt_a['id']}/payments",
        json={"amount": 300.0, "payment_date": "2026-11-25", "note": "Bonus payoff"},
    )
    ahead = client.get("/api/analytics/payoff-plan/comparison?as_of_date=2026-11-29").json()
    assert ahead["actual_paid_to_date"] == 1100.0
    assert ahead["payment_variance"] == 300.0
    assert ahead["status"] == "ahead"
    assert ahead["actual_remaining_balance"] == 400.0
    assert ahead["actual_remaining_balance"] < ahead["planned_remaining_balance"]

    # 4. Pre-plan historical payment appears in series without inflating plan actual_paid_to_date
    client.post(
        f"/api/debts/{debt_b['id']}/payments",
        json={"amount": 75.0, "payment_date": "2026-07-15", "note": "Pre-plan payment"},
    )
    with_pre = client.get("/api/analytics/payoff-plan/comparison?as_of_date=2026-11-29").json()
    assert [pt["month"] for pt in with_pre["series"]] == [
        "2026-07",
        "2026-08",
        "2026-09",
        "2026-10",
        "2026-11",
    ]
    assert with_pre["series"][0]["actual_monthly_paid"] == 75.0
    assert with_pre["series"][0]["planned_balance"] is None
    assert with_pre["series"][0]["planned_cumulative_paid"] is None
    assert with_pre["actual_paid_to_date"] == 1100.0

    # 5. Post-goal-date month clamps planned_balance to 0.0 and planned_paid_to_date to projected_total_paid
    post_plan = client.get("/api/analytics/payoff-plan/comparison?as_of_date=2027-06-15").json()
    assert post_plan["planned_remaining_balance"] == 0.0
    assert post_plan["planned_paid_to_date"] == plan["projected_total_paid"]


def test_plan_vs_actual_excludes_charges_from_actual_paid_and_reconstructs_balances(
    client: TestClient,
) -> None:
    """GRE-28: interest_charge/fee/adjustment are excluded from actual_paid while accurately reconstructing balances."""
    _register(client, "pva_charges", "pva_charges@example.com")

    card = client.post(
        "/api/debts",
        json={
            "name": "Chase Freedom",
            "category": "credit_card",
            "balance": 1000.00,
            "apr": 24.0,
            "min_payment": 100.00,
            "due_day": 15,
        },
    ).json()
    debt_id = card["id"]

    # Save plan starting 2026-09-01
    saved = client.put(
        "/api/analytics/payoff-plan",
        json={
            "strategy": "avalanche",
            "extra_monthly_payment": 100.0,
            "plan_start_date": "2026-09-01",
        },
    )
    assert saved.status_code == 200

    # Oct 2026: +$20 interest_charge, +$10 fee, -$200 payment with P/I split (P=$170, I=$30)
    # Net balance delta in Oct = +20 + 10 - 170 = -140 -> end-of-Oct balance = $860
    assert (
        client.post(
            f"/api/debts/{debt_id}/payments",
            json={
                "entry_type": "interest_charge",
                "amount": 20.00,
                "payment_date": "2026-10-01",
                "note": "Oct interest",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/debts/{debt_id}/payments",
            json={
                "entry_type": "fee",
                "amount": 10.00,
                "payment_date": "2026-10-02",
                "note": "Oct fee",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/debts/{debt_id}/payments",
            json={
                "entry_type": "payment",
                "amount": 200.00,
                "principal_amount": 170.00,
                "interest_amount": 30.00,
                "payment_date": "2026-10-15",
                "note": "Oct payment",
            },
        ).status_code
        == 201
    )
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 860.00

    # Nov 2026: +$15 interest_charge, -$25 adjustment (statement credit), -$150 unsplit payment
    # Net balance delta in Nov = +15 - 25 - 150 = -160 -> end-of-Nov live balance = $700
    assert (
        client.post(
            f"/api/debts/{debt_id}/payments",
            json={
                "entry_type": "interest_charge",
                "amount": 15.00,
                "payment_date": "2026-11-01",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/debts/{debt_id}/payments",
            json={
                "entry_type": "adjustment",
                "amount": -25.00,
                "payment_date": "2026-11-05",
                "note": "Statement credit",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/debts/{debt_id}/payments",
            json={
                "entry_type": "payment",
                "amount": 150.00,
                "payment_date": "2026-11-15",
            },
        ).status_code
        == 201
    )
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 700.00

    comp = client.get("/api/analytics/payoff-plan/comparison?as_of_date=2026-11-29")
    assert comp.status_code == 200, comp.text
    data = comp.json()

    # Only the two payment entries ($200 + $150 = $350) count toward actual_paid_to_date!
    assert data["actual_paid_to_date"] == 350.0
    assert data["actual_remaining_balance"] == 700.0

    by_month = {pt["month"]: pt for pt in data["series"]}
    assert by_month["2026-09"]["actual_monthly_paid"] == 0.0
    assert by_month["2026-09"]["actual_balance"] == 1000.0
    assert by_month["2026-10"]["actual_monthly_paid"] == 200.0
    assert by_month["2026-10"]["actual_balance"] == 860.0
    assert by_month["2026-11"]["actual_monthly_paid"] == 150.0
    assert by_month["2026-11"]["actual_balance"] == 700.0

