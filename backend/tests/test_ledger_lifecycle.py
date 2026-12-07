from fastapi.testclient import TestClient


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
    client: TestClient, name: str, account_type: str, balance: float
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
    balance: float,
    category: str = "credit_card",
    min_payment: float = 100.0,
) -> dict:
    resp = client.post(
        "/api/debts",
        json={
            "name": name,
            "category": category,
            "balance": balance,
            "apr": 15.0,
            "min_payment": min_payment,
            "due_day": 15,
        },
    )
    assert resp.status_code == 201
    return resp.json()


def test_execute_with_edited_overrides_and_schedule_advancement(client: TestClient) -> None:
    _register(client, "exec_override", "exec_override@example.com")

    checking = _create_asset(client, "Checking", "checking", 3000.00)
    savings = _create_asset(client, "Savings", "savings", 1000.00)
    hysa = _create_asset(client, "HYSA", "savings", 500.00)
    card = _create_debt(client, "Visa Card", 600.00)

    # 1. Scheduled deposit overridden with new title, amount, posted_date, and target account
    paycheck = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Biweekly Paycheck",
            "flow_type": "deposit",
            "amount": 2000.00,
            "frequency": "bi_weekly",
            "next_date": "2026-12-01",
        },
    ).json()

    exec_dep = client.post(
        f"/api/cashflows/{paycheck['id']}/execute",
        json={
            "title": "Paycheck + Holiday Bonus",
            "amount": 2350.50,
            "posted_date": "2026-12-02",
            "asset_account_id": savings["id"],
        },
    )
    assert exec_dep.status_code == 200
    dep_data = exec_dep.json()
    assert dep_data["ledger_entry"]["title"] == "Paycheck + Holiday Bonus"
    assert dep_data["ledger_entry"]["amount"] == 2350.50
    assert dep_data["ledger_entry"]["posted_date"] == "2026-12-02"
    assert dep_data["ledger_entry"]["asset_account_id"] == savings["id"]
    assert dep_data["asset_account"]["id"] == savings["id"]
    assert dep_data["asset_account"]["balance"] == 3350.50
    # Checking unchanged; scheduled cashflow advanced next_date without mutating template defaults
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 3000.00
    assert dep_data["scheduled_cashflow"]["next_date"] == "2026-12-15"
    assert dep_data["scheduled_cashflow"]["title"] == "Biweekly Paycheck"
    assert dep_data["scheduled_cashflow"]["amount"] == 2000.00
    assert dep_data["scheduled_cashflow"]["asset_account_id"] == checking["id"]

    # 2. Scheduled asset->asset transfer overridden to a different destination asset (HYSA)
    xfer = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": "Monthly Reserve Transfer",
            "flow_type": "transfer",
            "amount": 400.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    ).json()

    exec_x1 = client.post(
        f"/api/cashflows/{xfer['id']}/execute",
        json={
            "title": "December HYSA Top-Up",
            "amount": 250.00,
            "posted_date": "2026-12-05",
            "to_asset_account_id": hysa["id"],
        },
    )
    assert exec_x1.status_code == 200
    x1 = exec_x1.json()
    assert x1["asset_account"]["balance"] == 2750.00  # 3000 - 250
    assert x1["destination_asset_account"]["id"] == hysa["id"]
    assert x1["destination_asset_account"]["balance"] == 750.00  # 500 + 250
    assert x1["ledger_entry"]["to_asset_account_id"] == hysa["id"]
    assert x1["ledger_entry"]["linked_debt_id"] is None
    assert x1["scheduled_cashflow"]["next_date"] == "2027-01-05"

    # 3. Override the same scheduled transfer to target a debt (Visa Card) instead of an asset!
    exec_x2 = client.post(
        f"/api/cashflows/{xfer['id']}/execute",
        json={
            "title": "Redirected to Visa Card",
            "amount": 300.00,
            "posted_date": "2027-01-05",
            "to_asset_account_id": None,
            "linked_debt_id": card["id"],
        },
    )
    assert exec_x2.status_code == 200
    x2 = exec_x2.json()
    assert x2["asset_account"]["balance"] == 2450.00  # 2750 - 300
    assert x2["destination_asset_account"] is None
    assert x2["debt_account"]["id"] == card["id"]
    assert x2["debt_account"]["balance"] == 300.00  # 600 - 300
    assert x2["debt_payment"]["amount"] == 300.00
    assert x2["ledger_entry"]["linked_debt_id"] == card["id"]
    assert x2["ledger_entry"]["linked_payment_id"] == x2["debt_payment"]["id"]
    assert x2["scheduled_cashflow"]["next_date"] == "2027-02-05"

    # 4. Invalid override (destination == source) rejected with 400 and zero DB side effects
    bad_exec = client.post(
        f"/api/cashflows/{xfer['id']}/execute",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": checking["id"],
            "linked_debt_id": None,
        },
    )
    assert bad_exec.status_code == 400
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2450.00
    assert client.get(f"/api/cashflows/{xfer['id']}").json()["next_date"] == "2027-02-05"


def test_patch_ledger_entry_deposit_debit_asset_transfer_and_debt_transfer(
    client: TestClient,
) -> None:
    _register(client, "patch_ledger", "patch_ledger@example.com")

    checking = _create_asset(client, "Checking", "checking", 2000.00)
    savings = _create_asset(client, "Savings", "savings", 1000.00)
    debt_a = _create_debt(client, "Debt A", 500.00)
    debt_b = _create_debt(client, "Debt B", 800.00)

    # A. DEPOSIT: post $500 into Checking (2500), then edit to $350 into Savings (Checking -> 2000, Savings -> 1350)
    dep = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "title": "Freelance Check",
            "flow_type": "deposit",
            "amount": 500.00,
            "posted_date": "2026-12-01",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2500.00

    dep_patched = client.patch(
        f"/api/cashflows/ledger/{dep['id']}",
        json={
            "title": "Freelance Check (Corrected)",
            "amount": 350.00,
            "posted_date": "2026-12-02",
            "asset_account_id": savings["id"],
        },
    )
    assert dep_patched.status_code == 200
    assert dep_patched.json()["title"] == "Freelance Check (Corrected)"
    assert dep_patched.json()["amount"] == 350.00
    assert dep_patched.json()["posted_date"] == "2026-12-02"
    assert dep_patched.json()["asset_account_id"] == savings["id"]
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00
    assert client.get(f"/api/assets/{savings['id']}").json()["balance"] == 1350.00

    # B. DEBIT: post $150 from Checking (1850), then edit to $200 from Checking (1800)
    deb = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "title": "Electric Bill",
            "flow_type": "debit",
            "amount": 150.00,
            "posted_date": "2026-12-03",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1850.00

    deb_patched = client.patch(
        f"/api/cashflows/ledger/{deb['id']}",
        json={"amount": 200.00, "title": "Electric + Gas Bill"},
    )
    assert deb_patched.status_code == 200
    assert deb_patched.json()["amount"] == 200.00
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1800.00

    # C. ASSET -> ASSET TRANSFER: Checking -> Savings $300 (Chk 1500, Sav 1650),
    #    then swap direction Savings -> Checking $100 (Chk 1900, Sav 1250)!
    a2a = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": "Internal Transfer",
            "flow_type": "transfer",
            "amount": 300.00,
            "posted_date": "2026-12-04",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1500.00
    assert client.get(f"/api/assets/{savings['id']}").json()["balance"] == 1650.00

    a2a_patched = client.patch(
        f"/api/cashflows/ledger/{a2a['id']}",
        json={
            "asset_account_id": savings["id"],
            "to_asset_account_id": checking["id"],
            "amount": 100.00,
        },
    )
    assert a2a_patched.status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1900.00
    assert client.get(f"/api/assets/{savings['id']}").json()["balance"] == 1250.00

    # D. ASSET -> DEBT TRANSFER: Checking -> Debt A $500 (pays off Debt A to 0.00 & is_active=False; Chk 1400)
    a2d = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": debt_a["id"],
            "title": "Debt A Payoff",
            "flow_type": "transfer",
            "amount": 500.00,
            "posted_date": "2026-12-05",
        },
    ).json()
    assert a2d["linked_payment_id"] is not None
    orig_payment_id = a2d["linked_payment_id"]
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1400.00
    debt_a_after = client.get(f"/api/debts/{debt_a['id']}").json()
    assert debt_a_after["balance"] == 0.00
    assert debt_a_after["is_active"] is False

    # Edit same debt transfer amount down from $500 -> $200:
    # Checking -> 1700, Debt A -> 300 & reactivated (is_active=True), same payment updated!
    a2d_edit1 = client.patch(
        f"/api/cashflows/ledger/{a2d['id']}",
        json={"amount": 200.00, "posted_date": "2026-12-06"},
    )
    assert a2d_edit1.status_code == 200
    assert a2d_edit1.json()["linked_payment_id"] == orig_payment_id
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1700.00
    debt_a_reopened = client.get(f"/api/debts/{debt_a['id']}").json()
    assert debt_a_reopened["balance"] == 300.00
    assert debt_a_reopened["is_active"] is True
    assert client.get(f"/api/payments/{orig_payment_id}").json()["amount"] == 200.00
    assert client.get(f"/api/payments/{orig_payment_id}").json()["payment_date"] == "2026-12-06"

    # Retarget debt transfer from Debt A -> Debt B ($250):
    # Debt A restored to 500 (0 payments), Debt B reduced to 550 (1 payment of 250), Checking -> 1650!
    a2d_edit2 = client.patch(
        f"/api/cashflows/ledger/{a2d['id']}",
        json={"linked_debt_id": debt_b["id"], "amount": 250.00},
    )
    assert a2d_edit2.status_code == 200
    new_payment_id = a2d_edit2.json()["linked_payment_id"]
    assert new_payment_id is not None and new_payment_id != orig_payment_id
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1650.00
    assert client.get(f"/api/debts/{debt_a['id']}").json()["balance"] == 500.00
    assert client.get(f"/api/debts/{debt_a['id']}/payments").json() == []
    assert client.get(f"/api/debts/{debt_b['id']}").json()["balance"] == 550.00
    debt_b_pmts = client.get(f"/api/debts/{debt_b['id']}/payments").json()
    assert len(debt_b_pmts) == 1
    assert debt_b_pmts[0]["id"] == new_payment_id
    assert debt_b_pmts[0]["amount"] == 250.00

    # Retarget debt transfer to asset->asset transfer (Checking -> Savings $150):
    # Debt B restored to 800 (0 payments), Checking -> 1750, Savings -> 1400, linked_payment_id -> None!
    a2d_edit3 = client.patch(
        f"/api/cashflows/ledger/{a2d['id']}",
        json={"to_asset_account_id": savings["id"], "linked_debt_id": None, "amount": 150.00},
    )
    assert a2d_edit3.status_code == 200
    assert a2d_edit3.json()["linked_debt_id"] is None
    assert a2d_edit3.json()["linked_payment_id"] is None
    assert a2d_edit3.json()["to_asset_account_id"] == savings["id"]
    assert client.get(f"/api/debts/{debt_b['id']}").json()["balance"] == 800.00
    assert client.get(f"/api/debts/{debt_b['id']}/payments").json() == []
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1750.00
    assert client.get(f"/api/assets/{savings['id']}").json()["balance"] == 1400.00


def test_reverse_ledger_entry_double_reverse_rejection_and_edit_lock(
    client: TestClient,
) -> None:
    _register(client, "rev_user", "rev_user@example.com")

    checking = _create_asset(client, "Checking", "checking", 3000.00)
    savings = _create_asset(client, "Savings", "savings", 1000.00)
    loan = _create_debt(client, "Auto Loan", 400.00, category="auto_loan")

    # 1. Reverse a deposit
    dep = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "title": "Accidental Deposit",
            "flow_type": "deposit",
            "amount": 500.00,
            "posted_date": "2026-12-01",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 3500.00

    rev_dep = client.post(
        f"/api/cashflows/ledger/{dep['id']}/reverse",
        json={"posted_date": "2026-12-02"},
    )
    assert rev_dep.status_code == 200
    rev_dep_body = rev_dep.json()
    assert rev_dep_body["original_entry"]["is_reversed"] is True
    assert rev_dep_body["reversal_entry"]["reversed_entry_id"] == dep["id"]
    assert rev_dep_body["reversal_entry"]["flow_type"] == "debit"
    assert rev_dep_body["reversal_entry"]["amount"] == 500.00
    assert rev_dep_body["reversal_entry"]["posted_date"] == "2026-12-02"
    assert rev_dep_body["asset_account"]["balance"] == 3000.00

    # Double-reverse rejected (409) and editing reversed entry rejected (409), zero DB side effects
    assert client.post(f"/api/cashflows/ledger/{dep['id']}/reverse").status_code == 409
    assert (
        client.patch(f"/api/cashflows/ledger/{dep['id']}", json={"amount": 100.00}).status_code
        == 409
    )
    # Editing or reversing the compensating reversal row itself also rejected (409)
    rev_row_id = rev_dep_body["reversal_entry"]["id"]
    assert client.post(f"/api/cashflows/ledger/{rev_row_id}/reverse").status_code == 409
    assert (
        client.patch(f"/api/cashflows/ledger/{rev_row_id}", json={"amount": 100.00}).status_code
        == 409
    )
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 3000.00

    # 2. Reverse an asset->asset transfer
    a2a = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": "Transfer to Savings",
            "flow_type": "transfer",
            "amount": 250.00,
            "posted_date": "2026-12-03",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2750.00
    assert client.get(f"/api/assets/{savings['id']}").json()["balance"] == 1250.00

    rev_a2a = client.post(f"/api/cashflows/ledger/{a2a['id']}/reverse")
    assert rev_a2a.status_code == 200
    rev_a2a_body = rev_a2a.json()
    assert rev_a2a_body["asset_account"]["balance"] == 3000.00
    assert rev_a2a_body["destination_asset_account"]["balance"] == 1000.00
    assert rev_a2a_body["reversal_entry"]["flow_type"] == "transfer"
    assert rev_a2a_body["reversal_entry"]["asset_account_id"] == savings["id"]
    assert rev_a2a_body["reversal_entry"]["to_asset_account_id"] == checking["id"]

    # 3. Reverse an asset->debt transfer that paid off the debt to $0 (deactivated)
    a2d = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": loan["id"],
            "title": "Auto Loan Payoff",
            "flow_type": "transfer",
            "amount": 400.00,
            "posted_date": "2026-12-04",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2600.00
    assert client.get(f"/api/debts/{loan['id']}").json()["balance"] == 0.00
    assert client.get(f"/api/debts/{loan['id']}").json()["is_active"] is False
    assert len(client.get(f"/api/debts/{loan['id']}/payments").json()) == 1

    rev_a2d = client.post(f"/api/cashflows/ledger/{a2d['id']}/reverse")
    assert rev_a2d.status_code == 200
    rev_a2d_body = rev_a2d.json()
    assert rev_a2d_body["original_entry"]["is_reversed"] is True
    assert rev_a2d_body["asset_account"]["balance"] == 3000.00
    assert rev_a2d_body["debt_account"]["balance"] == 400.00
    assert rev_a2d_body["debt_account"]["is_active"] is True
    assert client.get(f"/api/debts/{loan['id']}/payments").json() == []


def test_delete_ledger_entry_rollback_and_no_double_rollback_when_reversed(
    client: TestClient,
) -> None:
    _register(client, "del_ledger", "del_ledger@example.com")

    checking = _create_asset(client, "Checking", "checking", 2000.00)
    savings = _create_asset(client, "Savings", "savings", 1000.00)
    debt = _create_debt(client, "Personal Loan", 500.00, category="personal_loan")

    # 1. Delete deposit -> rolls back checking balance
    dep = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "title": "Bonus",
            "flow_type": "deposit",
            "amount": 300.00,
            "posted_date": "2026-12-01",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2300.00
    assert client.delete(f"/api/cashflows/ledger/{dep['id']}").status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00

    # 2. Delete asset->asset transfer -> rolls back both checking & savings
    a2a = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "to_asset_account_id": savings["id"],
            "title": "To Savings",
            "flow_type": "transfer",
            "amount": 400.00,
            "posted_date": "2026-12-02",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1600.00
    assert client.get(f"/api/assets/{savings['id']}").json()["balance"] == 1400.00
    assert client.delete(f"/api/cashflows/ledger/{a2a['id']}").status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00
    assert client.get(f"/api/assets/{savings['id']}").json()["balance"] == 1000.00

    # 3. Delete asset->debt transfer -> restores checking & debt balance & removes DebtPayment
    a2d = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": debt["id"],
            "title": "Loan Payment",
            "flow_type": "transfer",
            "amount": 500.00,
            "posted_date": "2026-12-03",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1500.00
    assert client.get(f"/api/debts/{debt['id']}").json()["balance"] == 0.00
    assert client.get(f"/api/debts/{debt['id']}").json()["is_active"] is False

    assert client.delete(f"/api/cashflows/ledger/{a2d['id']}").status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00
    assert client.get(f"/api/debts/{debt['id']}").json()["balance"] == 500.00
    assert client.get(f"/api/debts/{debt['id']}").json()["is_active"] is True
    assert client.get(f"/api/debts/{debt['id']}/payments").json() == []

    # 4. Deleting an ALREADY-REVERSED entry (and its reversal row) must NOT double-rollback!
    deb = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": checking["id"],
            "title": "Duplicate Bill",
            "flow_type": "debit",
            "amount": 250.00,
            "posted_date": "2026-12-04",
        },
    ).json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 1750.00

    rev = client.post(f"/api/cashflows/ledger/{deb['id']}/reverse").json()
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00

    # Delete original reversed entry -> balance MUST stay 2000.00 (no +250 double-rollback!)
    assert client.delete(f"/api/cashflows/ledger/{deb['id']}").status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00

    # Delete compensating reversal entry -> balance MUST still stay 2000.00!
    assert client.delete(f"/api/cashflows/ledger/{rev['reversal_entry']['id']}").status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 2000.00
    assert client.get("/api/cashflows/ledger").json() == []


def test_ledger_edit_reverse_delete_and_execute_override_tenant_isolation(
    client: TestClient,
) -> None:
    _register(client, "alice_iso", "alice_iso@example.com")
    alice_asset = _create_asset(client, "Alice Checking", "checking", 1000.00)
    alice_debt = _create_debt(client, "Alice Card", 500.00)
    alice_entry = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": alice_asset["id"],
            "title": "Alice Grocery",
            "flow_type": "debit",
            "amount": 100.00,
            "posted_date": "2026-12-01",
        },
    ).json()
    assert client.get(f"/api/assets/{alice_asset['id']}").json()["balance"] == 900.00

    client.post("/api/auth/logout")
    _register(client, "bob_iso", "bob_iso@example.com")
    bob_asset = _create_asset(client, "Bob Checking", "checking", 2000.00)
    bob_entry = client.post(
        "/api/cashflows/ledger",
        json={
            "asset_account_id": bob_asset["id"],
            "title": "Bob Expense",
            "flow_type": "debit",
            "amount": 50.00,
            "posted_date": "2026-12-01",
        },
    ).json()
    bob_cf = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": bob_asset["id"],
            "title": "Bob Recurring",
            "flow_type": "debit",
            "amount": 75.00,
            "frequency": "monthly",
            "next_date": "2026-12-10",
        },
    ).json()

    # Bob cannot PATCH, reverse, or DELETE Alice's ledger entry
    assert (
        client.patch(f"/api/cashflows/ledger/{alice_entry['id']}", json={"amount": 1.00}).status_code
        == 404
    )
    assert client.post(f"/api/cashflows/ledger/{alice_entry['id']}/reverse").status_code == 404
    assert client.delete(f"/api/cashflows/ledger/{alice_entry['id']}").status_code == 404

    # Bob cannot PATCH his own ledger entry to point at Alice's asset or debt
    assert (
        client.patch(
            f"/api/cashflows/ledger/{bob_entry['id']}",
            json={"asset_account_id": alice_asset["id"]},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/cashflows/ledger/{bob_entry['id']}",
            json={"linked_debt_id": alice_debt["id"]},
        ).status_code
        == 404
    )
    # Bob cannot execute his own schedule overriding asset_account_id or linked_debt_id to Alice's
    assert (
        client.post(
            f"/api/cashflows/{bob_cf['id']}/execute",
            json={"asset_account_id": alice_asset["id"]},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/cashflows/{bob_cf['id']}/execute",
            json={"linked_debt_id": alice_debt["id"]},
        ).status_code
        == 404
    )

    # Verify zero unintended side effects on Bob and Alice
    assert client.get(f"/api/assets/{bob_asset['id']}").json()["balance"] == 1950.00
    assert client.get(f"/api/cashflows/{bob_cf['id']}").json()["next_date"] == "2026-12-10"

    client.post("/api/auth/logout")
    _login(client, "alice_iso")
    assert client.get(f"/api/assets/{alice_asset['id']}").json()["balance"] == 900.00
    assert client.get(f"/api/debts/{alice_debt['id']}").json()["balance"] == 500.00
    assert len(client.get("/api/cashflows/ledger").json()) == 1


def test_scheduled_mortgage_transfer_execute_edit_reverse_and_delete_pie_accounting(
    client: TestClient,
) -> None:
    """Scheduled mortgage transfer debits checking by full P+I+E and reduces mortgage by principal only."""
    _register(client, "mtg_ledger", "mtg_ledger@example.com")

    checking = _create_asset(client, "Main Checking", "checking", 10000.00)
    mortgage = client.post(
        "/api/debts",
        json={
            "name": "Primary Home Mortgage",
            "category": "mortgage",
            "balance": 300000.00,
            "original_balance": 320000.00,
            "apr": 6.125,
            "min_payment": 2500.00,
            "due_day": 1,
        },
    ).json()

    sched = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": mortgage["id"],
            "title": "Monthly Mortgage Payment",
            "flow_type": "transfer",
            "amount": 2500.00,
            "frequency": "monthly",
            "next_date": "2026-12-01",
        },
    ).json()

    unlinked_debit = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "title": "Electric Utility",
            "flow_type": "debit",
            "amount": 150.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    ).json()

    # 1. Refusal tests: mismatched P+I+E or P/I/E on unlinked cashflow rejected with zero DB side effects
    bad_exec = client.post(
        f"/api/cashflows/{sched['id']}/execute",
        json={
            "posted_date": "2026-12-01",
            "amount": 2500.00,
            "principal_amount": 800.00,
            "interest_amount": 1000.00,
            "escrow_amount": 500.00,
        },
    )
    assert bad_exec.status_code == 422

    bad_unlinked = client.post(
        f"/api/cashflows/{unlinked_debit['id']}/execute",
        json={
            "posted_date": "2026-12-05",
            "principal_amount": 100.00,
            "interest_amount": 50.00,
            "escrow_amount": 0.00,
        },
    )
    assert bad_unlinked.status_code == 422
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 10000.00
    assert client.get(f"/api/debts/{mortgage['id']}").json()["balance"] == 300000.00
    assert client.get(f"/api/cashflows/{sched['id']}").json()["next_date"] == "2026-12-01"

    # 2. Execute scheduled mortgage transfer with P/I/E breakdown
    exec_resp = client.post(
        f"/api/cashflows/{sched['id']}/execute",
        json={
            "posted_date": "2026-12-01",
            "amount": 2500.00,
            "principal_amount": 800.00,
            "interest_amount": 1200.00,
            "escrow_amount": 500.00,
        },
    )
    assert exec_resp.status_code == 200, exec_resp.text
    exec_body = exec_resp.json()
    ledger_id = exec_body["ledger_entry"]["id"]

    # Checking debited by FULL $2,500; Mortgage reduced by PRINCIPAL ONLY $800
    assert exec_body["asset_account"]["balance"] == 7500.00
    assert exec_body["debt_account"]["balance"] == 299200.00
    assert exec_body["debt_payment"]["amount"] == 2500.00
    assert exec_body["debt_payment"]["principal_amount"] == 800.00
    assert exec_body["debt_payment"]["interest_amount"] == 1200.00
    assert exec_body["debt_payment"]["escrow_amount"] == 500.00
    assert exec_body["scheduled_cashflow"]["next_date"] == "2027-01-01"

    # 3. Edit mortgage ledger entry: changing amount without updating breakdown is rejected (422)
    bad_edit = client.patch(
        f"/api/cashflows/ledger/{ledger_id}",
        json={"amount": 2600.00},
    )
    assert bad_edit.status_code == 422
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 7500.00
    assert client.get(f"/api/debts/{mortgage['id']}").json()["balance"] == 299200.00

    # Edit mortgage ledger entry with updated amount + breakdown
    edit_ok = client.patch(
        f"/api/cashflows/ledger/{ledger_id}",
        json={
            "amount": 2600.00,
            "principal_amount": 900.00,
            "interest_amount": 1200.00,
            "escrow_amount": 500.00,
        },
    )
    assert edit_ok.status_code == 200, edit_ok.text
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 7400.00
    assert client.get(f"/api/debts/{mortgage['id']}").json()["balance"] == 299100.00
    linked_pmt = client.get(f"/api/payments/{exec_body['debt_payment']['id']}").json()
    assert linked_pmt["amount"] == 2600.00
    assert linked_pmt["principal_amount"] == 900.00

    # 4. Reverse mortgage ledger entry -> checking +2600, mortgage +900 (principal only)
    rev_resp = client.post(
        f"/api/cashflows/ledger/{ledger_id}/reverse",
        json={"posted_date": "2026-12-02"},
    )
    assert rev_resp.status_code == 200, rev_resp.text
    rev_body = rev_resp.json()
    assert rev_body["original_entry"]["is_reversed"] is True
    assert rev_body["asset_account"]["balance"] == 10000.00
    assert rev_body["debt_account"]["balance"] == 300000.00
    assert client.get(f"/api/debts/{mortgage['id']}/payments").json() == []

    # 5. Execute next scheduled payment, then DELETE ledger entry -> checking +2500, mortgage +820
    exec2 = client.post(
        f"/api/cashflows/{sched['id']}/execute",
        json={
            "posted_date": "2027-01-01",
            "principal_amount": 820.00,
            "interest_amount": 1180.00,
            "escrow_amount": 500.00,
        },
    )
    assert exec2.status_code == 200, exec2.text
    exec2_body = exec2.json()
    assert exec2_body["asset_account"]["balance"] == 7500.00
    assert exec2_body["debt_account"]["balance"] == 299180.00

    del_resp = client.delete(f"/api/cashflows/ledger/{exec2_body['ledger_entry']['id']}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 10000.00
    assert client.get(f"/api/debts/{mortgage['id']}").json()["balance"] == 300000.00
    assert client.get(f"/api/debts/{mortgage['id']}/payments").json() == []


def test_non_mortgage_debt_transfer_execute_edit_reverse_and_delete_pi_split(
    client: TestClient,
) -> None:
    """GRE-28: Debt-linked transfer with P/I split debits full amount from checking & principal only from debt."""
    _register(client, "cc_pi_ledger", "cc_pi_ledger@example.com")

    checking = _create_asset(client, "Main Checking", "checking", 5000.00)
    card = client.post(
        "/api/debts",
        json={
            "name": "Sapphire Visa",
            "category": "credit_card",
            "balance": 3000.00,
            "apr": 24.000,
            "min_payment": 100.00,
            "due_day": 15,
            "credit_limit": 10000.00,
        },
    ).json()

    sched = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": card["id"],
            "title": "Monthly Card Payment",
            "flow_type": "transfer",
            "amount": 500.00,
            "frequency": "monthly",
            "next_date": "2026-12-15",
        },
    ).json()

    # 1. Execute scheduled transfer with P/I split (P=440, I=60, total=500)
    exec1 = client.post(
        f"/api/cashflows/{sched['id']}/execute",
        json={
            "posted_date": "2026-12-15",
            "amount": 500.00,
            "principal_amount": 440.00,
            "interest_amount": 60.00,
        },
    )
    assert exec1.status_code == 200, exec1.text
    body1 = exec1.json()
    ledger_id = body1["ledger_entry"]["id"]

    # Checking debited by FULL $500 -> 4500.00; Card reduced by PRINCIPAL ONLY $440 -> 2560.00
    assert body1["asset_account"]["balance"] == 4500.00
    assert body1["debt_account"]["balance"] == 2560.00
    assert body1["debt_payment"]["entry_type"] == "payment"
    assert body1["debt_payment"]["amount"] == 500.00
    assert body1["debt_payment"]["principal_amount"] == 440.00
    assert body1["debt_payment"]["interest_amount"] == 60.00

    # 2. Edit ledger entry amount & P/I split (550: P=480, I=70)
    edit_resp = client.patch(
        f"/api/cashflows/ledger/{ledger_id}",
        json={
            "amount": 550.00,
            "principal_amount": 480.00,
            "interest_amount": 70.00,
        },
    )
    assert edit_resp.status_code == 200, edit_resp.text
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 4450.00
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 2520.00

    # 3. Clear P/I split via ledger edit -> full $550 reduces card (-$70 more => 2450.00)
    clear_resp = client.patch(
        f"/api/cashflows/ledger/{ledger_id}",
        json={
            "principal_amount": None,
            "interest_amount": None,
            "escrow_amount": None,
        },
    )
    assert clear_resp.status_code == 200, clear_resp.text
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 4450.00
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 2450.00

    # 4. Re-apply P/I split (P=480, I=70 -> card 2520.00), then REVERSE -> checking 5000.00, card 3000.00
    assert (
        client.patch(
            f"/api/cashflows/ledger/{ledger_id}",
            json={"principal_amount": 480.00, "interest_amount": 70.00},
        ).status_code
        == 200
    )
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 2520.00

    rev = client.post(
        f"/api/cashflows/ledger/{ledger_id}/reverse",
        json={"posted_date": "2026-12-16"},
    )
    assert rev.status_code == 200, rev.text
    assert rev.json()["asset_account"]["balance"] == 5000.00
    assert rev.json()["debt_account"]["balance"] == 3000.00
    assert client.get(f"/api/debts/{card['id']}/payments").json() == []

    # 5. Execute next cycle with P/I split, then DELETE ledger entry -> restores checking +500, card +450
    exec2 = client.post(
        f"/api/cashflows/{sched['id']}/execute",
        json={
            "posted_date": "2027-01-15",
            "amount": 500.00,
            "principal_amount": 450.00,
            "interest_amount": 50.00,
        },
    )
    assert exec2.status_code == 200, exec2.text
    assert exec2.json()["asset_account"]["balance"] == 4500.00
    assert exec2.json()["debt_account"]["balance"] == 2550.00

    assert client.delete(f"/api/cashflows/ledger/{exec2.json()['ledger_entry']['id']}").status_code == 200
    assert client.get(f"/api/assets/{checking['id']}").json()["balance"] == 5000.00
    assert client.get(f"/api/debts/{card['id']}").json()["balance"] == 3000.00
    assert client.get(f"/api/debts/{card['id']}/payments").json() == []
