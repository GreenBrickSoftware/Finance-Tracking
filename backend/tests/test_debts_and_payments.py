from fastapi.testclient import TestClient


def _register_and_login(client: TestClient, username: str, email: str) -> None:
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 201


def test_debts_require_authentication(client: TestClient) -> None:
    assert client.get("/api/debts").status_code == 401
    assert client.post("/api/debts", json={}).status_code == 401
    assert client.get("/api/payments").status_code == 401


def test_debt_crud_all_categories_and_validation_refusals(client: TestClient) -> None:
    _register_and_login(client, "debt_owner", "debt_owner@example.com")

    categories = [
        ("credit_card", 5000.0),
        ("personal_loan", None),
        ("auto_loan", None),
        ("student_loan", None),
        ("line_of_credit", 10000.0),
        ("mortgage", None),
    ]
    created_ids: list[int] = []
    for idx, (cat, limit_val) in enumerate(categories, start=1):
        resp = client.post(
            "/api/debts",
            json={
                "name": f"  Account {idx}  ",
                "category": cat,
                "balance": 1000.55,
                "apr": 19.995,
                "min_payment": 45.25,
                "due_day": min(idx * 5, 28),
                "credit_limit": limit_val,
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == f"Account {idx}"
        assert data["category"] == cat
        assert data["balance"] == 1000.55
        assert data["apr"] == 19.995
        assert data["credit_limit"] == limit_val
        assert data["is_active"] is True
        created_ids.append(data["id"])

    # List all and filter by category
    all_debts = client.get("/api/debts").json()
    assert len(all_debts) == 6

    cc_only = client.get("/api/debts?category=credit_card").json()
    assert len(cc_only) == 1
    assert cc_only[0]["category"] == "credit_card"

    mortgage_only = client.get("/api/debts?category=mortgage").json()
    assert len(mortgage_only) == 1
    assert mortgage_only[0]["category"] == "mortgage"

    # Refusal tests with zero side effects
    bad_payloads = [
        {"name": "   ", "category": "credit_card", "balance": 100, "apr": 10, "min_payment": 10, "due_day": 1},
        {"name": "Bad Cat", "category": "payday_loan", "balance": 100, "apr": 10, "min_payment": 10, "due_day": 1},
        {"name": "Neg Bal", "category": "credit_card", "balance": -1, "apr": 10, "min_payment": 10, "due_day": 1},
        {"name": "Bad Due 0", "category": "credit_card", "balance": 100, "apr": 10, "min_payment": 10, "due_day": 0},
        {"name": "Bad Due 32", "category": "credit_card", "balance": 100, "apr": 10, "min_payment": 10, "due_day": 32},
    ]
    for bad in bad_payloads:
        assert client.post("/api/debts", json=bad).status_code == 422
    assert len(client.get("/api/debts").json()) == 6

    # Update debt via PATCH (primary) & explicitly clear nullable credit_limit
    first_id = created_ids[0]
    assert client.patch(f"/api/debts/{first_id}", json={"balance": None}).status_code == 422
    assert client.get(f"/api/debts/{first_id}").json()["balance"] == 1000.55

    upd = client.patch(
        f"/api/debts/{first_id}",
        json={"name": "Updated Card", "balance": 1234.56, "credit_limit": None, "is_active": False},
    )
    assert upd.status_code == 200
    assert upd.json()["name"] == "Updated Card"
    assert upd.json()["balance"] == 1234.56
    assert upd.json()["credit_limit"] is None
    assert upd.json()["is_active"] is False

    # Verify include_inactive query parameter
    assert len(client.get("/api/debts?include_inactive=true").json()) == 6
    assert len(client.get("/api/debts?include_inactive=false").json()) == 5

    # Also verify PUT still works cleanly
    put_upd = client.put(f"/api/debts/{first_id}", json={"is_active": True})
    assert put_upd.status_code == 200
    assert put_upd.json()["is_active"] is True

    # Delete debt
    del_resp = client.delete(f"/api/debts/{first_id}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/debts/{first_id}").status_code == 404
    assert len(client.get("/api/debts").json()) == 5


def test_atomic_payment_logging_edit_delete_flooring_and_deactivation(client: TestClient) -> None:
    _register_and_login(client, "payer", "payer@example.com")

    debt = client.post(
        "/api/debts",
        json={
            "name": "Chase Sapphire",
            "category": "credit_card",
            "balance": 1000.00,
            "apr": 22.99,
            "min_payment": 35.00,
            "due_day": 15,
            "credit_limit": 5000.00,
        },
    ).json()
    debt_id = debt["id"]

    # Reject zero/negative payment with zero balance change
    assert (
        client.post(
            f"/api/debts/{debt_id}/payments",
            json={"amount": 0, "payment_date": "2026-11-01"},
        ).status_code
        == 422
    )
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 1000.00

    # Partial payment: exact Decimal arithmetic (1000.00 - 333.33 = 666.67)
    p1 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={"amount": 333.33, "payment_date": "2026-11-01", "note": "First payment"},
    )
    assert p1.status_code == 201
    p1_id = p1.json()["id"]
    debt_after_p1 = client.get(f"/api/debts/{debt_id}").json()
    assert debt_after_p1["balance"] == 666.67
    assert debt_after_p1["is_active"] is True

    # Edit payment upward via PATCH (primary): 333.33 -> 400.00 (delta +66.67 -> balance 600.00)
    p1_edit = client.patch(
        f"/api/payments/{p1_id}",
        json={"amount": 400.00, "note": "Adjusted payment"},
    )
    assert p1_edit.status_code == 200
    assert p1_edit.json()["amount"] == 400.00
    assert p1_edit.json()["note"] == "Adjusted payment"
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 600.00

    # Reject null amount on payment PUT with zero side effects
    assert client.put(f"/api/payments/{p1_id}", json={"amount": None}).status_code == 422
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 600.00

    # Overpayment floors balance at 0.00 and keeps debt active (deactivation is strictly manual)
    p2 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={"amount": 750.00, "payment_date": "2026-11-15", "note": "Payoff"},
    )
    assert p2.status_code == 201
    p2_id = p2.json()["id"]
    debt_after_payoff = client.get(f"/api/debts/{debt_id}").json()
    assert debt_after_payoff["balance"] == 0.00
    assert debt_after_payoff["is_active"] is True

    # Edit p2 downward: 750.00 -> 500.00 (delta -250.00 -> balance restored to 250.00, stays active)
    p2_edit = client.put(f"/api/payments/{p2_id}", json={"amount": 500.00, "note": None})
    assert p2_edit.status_code == 200
    assert p2_edit.json()["note"] is None
    debt_restored = client.get(f"/api/debts/{debt_id}").json()
    assert debt_restored["balance"] == 250.00
    assert debt_restored["is_active"] is True

    # Pay off exact remaining 250.00 -> balance 0.00, is_active stays True
    p3 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={"amount": 250.00, "payment_date": "2026-11-20"},
    )
    assert p3.status_code == 201
    p3_id = p3.json()["id"]
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 0.00
    assert client.get(f"/api/debts/{debt_id}").json()["is_active"] is True

    # Delete p3 -> atomically restores 250.00 and keeps is_active=True
    del_p3 = client.delete(f"/api/payments/{p3_id}")
    assert del_p3.status_code == 200
    debt_after_del = client.get(f"/api/debts/{debt_id}").json()
    assert debt_after_del["balance"] == 250.00
    assert debt_after_del["is_active"] is True

    # List payments for debt shows remaining 2 payments
    payments = client.get(f"/api/debts/{debt_id}/payments").json()
    assert len(payments) == 2
    assert len(client.get("/api/payments").json()) == 2


def test_debts_and_payments_tenant_isolation(client: TestClient) -> None:
    _register_and_login(client, "alice_debt", "alice_debt@example.com")
    alice_debt = client.post(
        "/api/debts",
        json={
            "name": "Alice Card",
            "category": "credit_card",
            "balance": 800.00,
            "apr": 18.5,
            "min_payment": 30.00,
            "due_day": 10,
        },
    ).json()
    alice_payment = client.post(
        f"/api/debts/{alice_debt['id']}/payments",
        json={"amount": 100.00, "payment_date": "2026-11-10"},
    ).json()

    client.post("/api/auth/logout")
    _register_and_login(client, "bob_debt", "bob_debt@example.com")

    assert client.get("/api/debts").json() == []
    assert client.get("/api/payments").json() == []
    assert client.get(f"/api/debts/{alice_debt['id']}").status_code == 404
    assert client.patch(f"/api/debts/{alice_debt['id']}", json={"name": "Hacked Patch"}).status_code == 404
    assert client.put(f"/api/debts/{alice_debt['id']}", json={"name": "Hacked"}).status_code == 404
    assert client.delete(f"/api/debts/{alice_debt['id']}").status_code == 404
    assert client.get(f"/api/debts/{alice_debt['id']}/payments").status_code == 404
    assert (
        client.post(
            f"/api/debts/{alice_debt['id']}/payments",
            json={"amount": 50.0, "payment_date": "2026-11-12"},
        ).status_code
        == 404
    )
    assert client.get(f"/api/payments/{alice_payment['id']}").status_code == 404
    assert client.patch(f"/api/payments/{alice_payment['id']}", json={"amount": 10.0}).status_code == 404
    assert client.put(f"/api/payments/{alice_payment['id']}", json={"amount": 10.0}).status_code == 404
    assert client.delete(f"/api/payments/{alice_payment['id']}").status_code == 404

    # Verify Alice's records are completely untouched
    client.post("/api/auth/logout")
    client.post(
        "/api/auth/login",
        json={"username": "alice_debt", "password": "StrongPassword123!"},
    )
    alice_check = client.get(f"/api/debts/{alice_debt['id']}").json()
    assert alice_check["name"] == "Alice Card"
    assert alice_check["balance"] == 700.00
    assert len(client.get(f"/api/debts/{alice_debt['id']}/payments").json()) == 1


def test_payment_edit_upward_flooring_note_only_edit_and_debt_delete_cascade(
    client: TestClient,
) -> None:
    _register_and_login(client, "edge_payer", "edge_payer@example.com")

    debt = client.post(
        "/api/debts",
        json={
            "name": "Penny Loan",
            "category": "personal_loan",
            "balance": 100.00,
            "apr": 9.5,
            "min_payment": 25.00,
            "due_day": 12,
        },
    ).json()
    debt_id = debt["id"]

    # Log $0.01 payment -> exact penny balance 99.99
    p1 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={"amount": 0.01, "payment_date": "2026-11-01", "note": "Penny test"},
    ).json()
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 99.99

    # Edit note & payment_date only (no amount) -> balance stays 99.99
    meta_edit = client.patch(
        f"/api/payments/{p1['id']}",
        json={"payment_date": "2026-11-02", "note": "Updated note"},
    )
    assert meta_edit.status_code == 200
    assert meta_edit.json()["payment_date"] == "2026-11-02"
    assert meta_edit.json()["note"] == "Updated note"
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 99.99

    # Log a second partial payment ($40.00 -> balance 59.99), then delete it -> restores 99.99
    p2 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={"amount": 40.00, "payment_date": "2026-11-05"},
    ).json()
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 59.99
    assert client.delete(f"/api/payments/{p2['id']}").status_code == 200
    restored = client.get(f"/api/debts/{debt_id}").json()
    assert restored["balance"] == 99.99
    assert restored["is_active"] is True

    # Edit p1 upward past remaining balance (0.01 -> 200.00) -> floors at 0.00 without auto-deactivating
    up_edit = client.patch(f"/api/payments/{p1['id']}", json={"amount": 200.00})
    assert up_edit.status_code == 200
    floored = client.get(f"/api/debts/{debt_id}").json()
    assert floored["balance"] == 0.00
    assert floored["is_active"] is True

    # Deleting the debt cascades and removes its payment history
    assert client.delete(f"/api/debts/{debt_id}").status_code == 200
    assert client.get("/api/payments").json() == []
    assert client.get(f"/api/payments/{p1['id']}").status_code == 404


def test_debt_account_last4_and_notes_crud_and_validation(client: TestClient) -> None:
    _register_and_login(client, "debt_info_user", "debt_info@example.com")

    # Create with leading-zero last4 and trimmed notes
    created = client.post(
        "/api/debts",
        json={
            "name": "Chase Sapphire",
            "category": "credit_card",
            "account_last4": " 0429 ",
            "notes": "  0% intro APR until Nov 2026  ",
            "balance": 1200.00,
            "apr": 21.99,
            "min_payment": 40.00,
            "due_day": 15,
            "credit_limit": 8000.00,
        },
    )
    assert created.status_code == 201
    debt = created.json()
    assert debt["account_last4"] == "0429"
    assert debt["notes"] == "0% intro APR until Nov 2026"

    # Blank/whitespace last4 and notes normalize to None on create
    blank = client.post(
        "/api/debts",
        json={
            "name": "Chase Sapphire",
            "category": "credit_card",
            "account_last4": "   ",
            "notes": "   ",
            "balance": 500.00,
            "apr": 19.99,
            "min_payment": 25.00,
            "due_day": 20,
        },
    )
    assert blank.status_code == 201
    assert blank.json()["account_last4"] is None
    assert blank.json()["notes"] is None

    # Invalid account_last4 & overly long notes rejected with 422 and zero DB side effects
    bad_last4_values: list[object] = ["12", "123", "12345", "abcd", "12a4", "١٢٣٤", 1234]
    for bad_last4 in bad_last4_values:
        resp = client.post(
            "/api/debts",
            json={
                "name": "Invalid Last4 Card",
                "category": "credit_card",
                "account_last4": bad_last4,
                "balance": 100.00,
                "apr": 15.0,
                "min_payment": 10.00,
                "due_day": 10,
            },
        )
        assert resp.status_code == 422, f"Expected 422 for account_last4={bad_last4!r}"

    too_long_note = client.post(
        "/api/debts",
        json={
            "name": "Long Note Card",
            "category": "credit_card",
            "notes": "x" * 1001,
            "balance": 100.00,
            "apr": 15.0,
            "min_payment": 10.00,
            "due_day": 10,
        },
    )
    assert too_long_note.status_code == 422
    assert len(client.get("/api/debts").json()) == 2

    # Partial PATCH omitting account_last4 & notes preserves existing values
    debt_id = debt["id"]
    keep_resp = client.patch(f"/api/debts/{debt_id}", json={"balance": 1100.00})
    assert keep_resp.status_code == 200
    assert keep_resp.json()["account_last4"] == "0429"
    assert keep_resp.json()["notes"] == "0% intro APR until Nov 2026"

    # Update via PATCH & PUT
    upd = client.patch(
        f"/api/debts/{debt_id}",
        json={"account_last4": "9876", "notes": "Autopay from Checking"},
    )
    assert upd.status_code == 200
    assert upd.json()["account_last4"] == "9876"
    assert upd.json()["notes"] == "Autopay from Checking"

    # Clear via empty string and via explicit None
    cleared_empty = client.patch(
        f"/api/debts/{debt_id}",
        json={"account_last4": "", "notes": "   "},
    )
    assert cleared_empty.status_code == 200
    assert cleared_empty.json()["account_last4"] is None
    assert cleared_empty.json()["notes"] is None

    re_set = client.put(
        f"/api/debts/{debt_id}",
        json={"account_last4": "0001", "notes": "Updated via PUT"},
    )
    assert re_set.status_code == 200
    assert re_set.json()["account_last4"] == "0001"
    assert re_set.json()["notes"] == "Updated via PUT"

    cleared_none = client.patch(
        f"/api/debts/{debt_id}",
        json={"account_last4": None, "notes": None},
    )
    assert cleared_none.status_code == 200
    assert cleared_none.json()["account_last4"] is None
    assert cleared_none.json()["notes"] is None

    # Rejected PATCH produces zero DB side effects
    bad_patch = client.patch(f"/api/debts/{debt_id}", json={"account_last4": "99"})
    assert bad_patch.status_code == 422
    assert client.get(f"/api/debts/{debt_id}").json()["account_last4"] is None


def test_mortgage_original_balance_crud_and_validation(client: TestClient) -> None:
    _register_and_login(client, "mortgage_orig", "mortgage_orig@example.com")

    created = client.post(
        "/api/debts",
        json={
            "name": "Primary Home Mortgage",
            "category": "mortgage",
            "balance": 325000.00,
            "original_balance": 400000.00,
            "apr": 6.125,
            "min_payment": 2450.00,
            "due_day": 1,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    debt_id = body["id"]
    assert body["category"] == "mortgage"
    assert body["balance"] == 325000.00
    assert body["original_balance"] == 400000.00

    # Update original_balance
    updated = client.patch(f"/api/debts/{debt_id}", json={"original_balance": 410000.00})
    assert updated.status_code == 200
    assert updated.json()["original_balance"] == 410000.00

    # Reject negative original_balance with zero DB side effects
    bad_create = client.post(
        "/api/debts",
        json={
            "name": "Bad Mortgage",
            "category": "mortgage",
            "balance": 100000.00,
            "original_balance": -5000.00,
            "apr": 6.0,
            "min_payment": 800.00,
            "due_day": 1,
        },
    )
    assert bad_create.status_code == 422
    assert len(client.get("/api/debts").json()) == 1

    bad_patch = client.patch(f"/api/debts/{debt_id}", json={"original_balance": -1.00})
    assert bad_patch.status_code == 422
    assert client.get(f"/api/debts/{debt_id}").json()["original_balance"] == 410000.00

    # Clear original_balance to null
    cleared = client.patch(f"/api/debts/{debt_id}", json={"original_balance": None})
    assert cleared.status_code == 200
    assert cleared.json()["original_balance"] is None


def test_mortgage_payment_pie_breakdown_create_edit_delete_and_validation(
    client: TestClient,
) -> None:
    _register_and_login(client, "mortgage_pie", "mortgage_pie@example.com")

    mortgage = client.post(
        "/api/debts",
        json={
            "name": "Main Home Mortgage",
            "category": "mortgage",
            "balance": 350000.00,
            "original_balance": 400000.00,
            "apr": 6.25,
            "min_payment": 2200.00,
            "due_day": 1,
        },
    ).json()
    debt_id = mortgage["id"]

    # 1. Log full P/I/E payment -> only principal reduces mortgage balance
    p1 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "amount": 2200.00,
            "principal_amount": 650.00,
            "interest_amount": 1150.00,
            "escrow_amount": 400.00,
            "payment_date": "2026-10-01",
            "note": "October mortgage payment",
        },
    )
    assert p1.status_code == 201, p1.text
    p1_body = p1.json()
    assert p1_body["amount"] == 2200.00
    assert p1_body["principal_amount"] == 650.00
    assert p1_body["interest_amount"] == 1150.00
    assert p1_body["escrow_amount"] == 400.00
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 349350.00

    # 2. Omit `amount` when P/I/E provided -> amount computed automatically; omitted escrow defaults to 0.00
    p2 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "principal_amount": 700.00,
            "interest_amount": 1100.00,
            "payment_date": "2026-11-01",
        },
    )
    assert p2.status_code == 201, p2.text
    p2_body = p2.json()
    assert p2_body["amount"] == 1800.00
    assert p2_body["principal_amount"] == 700.00
    assert p2_body["interest_amount"] == 1100.00
    assert p2_body["escrow_amount"] == 0.00
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 348650.00

    # 3. $0.01 rounding tolerance is accepted; > $0.01 mismatch is rejected with zero DB side effects
    p3 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "amount": 2200.01,
            "principal_amount": 650.00,
            "interest_amount": 1150.00,
            "escrow_amount": 400.00,
            "payment_date": "2026-11-15",
        },
    )
    assert p3.status_code == 201, p3.text
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 348000.00

    bad_mismatch = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "amount": 2200.02,
            "principal_amount": 650.00,
            "interest_amount": 1150.00,
            "escrow_amount": 400.00,
            "payment_date": "2026-11-20",
        },
    )
    assert bad_mismatch.status_code == 422
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 348000.00
    assert len(client.get(f"/api/debts/{debt_id}/payments").json()) == 3

    # Reject negative breakdown values or zero total
    bad_neg = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "amount": 1000.00,
            "principal_amount": -100.00,
            "interest_amount": 1100.00,
            "escrow_amount": 0.00,
            "payment_date": "2026-11-21",
        },
    )
    assert bad_neg.status_code == 422
    bad_zero = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "principal_amount": 0.00,
            "interest_amount": 0.00,
            "escrow_amount": 0.00,
            "payment_date": "2026-11-21",
        },
    )
    assert bad_zero.status_code == 422
    assert len(client.get(f"/api/debts/{debt_id}/payments").json()) == 3

    # 4. Interest-only payment (principal=0) keeps mortgage balance unchanged
    p_io = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "amount": 1500.00,
            "principal_amount": 0.00,
            "interest_amount": 1200.00,
            "escrow_amount": 300.00,
            "payment_date": "2026-11-25",
        },
    )
    assert p_io.status_code == 201
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 348000.00

    # 5. Edit payment P/I/E -> only principal delta adjusts balance (650 -> 800 = -150 balance)
    edit_ok = client.patch(
        f"/api/payments/{p1_body['id']}",
        json={
            "amount": 2200.00,
            "principal_amount": 800.00,
            "interest_amount": 1000.00,
            "escrow_amount": 400.00,
        },
    )
    assert edit_ok.status_code == 200, edit_ok.text
    assert edit_ok.json()["principal_amount"] == 800.00
    assert edit_ok.json()["interest_amount"] == 1000.00
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 347850.00

    # 6. Edit rejecting mismatched P+I+E != amount produces zero DB side effects
    edit_bad = client.patch(
        f"/api/payments/{p1_body['id']}",
        json={"amount": 2500.00},
    )
    assert edit_bad.status_code == 422
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 347850.00
    assert client.get(f"/api/payments/{p1_body['id']}").json()["amount"] == 2200.00

    # 7. Delete payment with breakdown -> restores principal_amount (800) only, NOT full amount (2200)
    del_resp = client.delete(f"/api/payments/{p1_body['id']}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 348650.00

    # 8. Legacy/unsplit mortgage payment still deducts full amount, and adding breakdown later reconciles balance
    p_unsplit = client.post(
        f"/api/debts/{debt_id}/payments",
        json={"amount": 2000.00, "payment_date": "2026-12-01"},
    )
    assert p_unsplit.status_code == 201
    assert p_unsplit.json()["principal_amount"] is None
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 346650.00

    # Splitting that legacy payment into P=600, I=1000, E=400 restores the $1400 non-principal portion
    split_resp = client.patch(
        f"/api/payments/{p_unsplit.json()['id']}",
        json={
            "principal_amount": 600.00,
            "interest_amount": 1000.00,
            "escrow_amount": 400.00,
        },
    )
    assert split_resp.status_code == 200
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 348050.00

    # 9. Payoff via principal floors balance at 0.00 without auto-deactivating; deleting restores balance
    payoff_mortgage = client.post(
        "/api/debts",
        json={
            "name": "Final Payment Mortgage",
            "category": "mortgage",
            "balance": 1000.00,
            "original_balance": 200000.00,
            "apr": 5.5,
            "min_payment": 1500.00,
            "due_day": 1,
        },
    ).json()
    final_pmt = client.post(
        f"/api/debts/{payoff_mortgage['id']}/payments",
        json={
            "amount": 1350.00,
            "principal_amount": 1000.00,
            "interest_amount": 150.00,
            "escrow_amount": 200.00,
            "payment_date": "2026-12-01",
        },
    )
    assert final_pmt.status_code == 201
    after_payoff = client.get(f"/api/debts/{payoff_mortgage['id']}").json()
    assert after_payoff["balance"] == 0.00
    assert after_payoff["is_active"] is True

    assert client.delete(f"/api/payments/{final_pmt.json()['id']}").status_code == 200
    restored = client.get(f"/api/debts/{payoff_mortgage['id']}").json()
    assert restored["balance"] == 1000.00
    assert restored["is_active"] is True


def test_debt_account_note_edit_roundtrip_list_get_update_clear_and_no_store(
    client: TestClient,
) -> None:
    """Regression test: saving, fetching, updating, and clearing notes on a debt account."""
    _register_and_login(client, "debt_note_rt", "debt_note_rt@example.com")

    created = client.post(
        "/api/debts",
        json={
            "name": "Primary Mortgage",
            "category": "mortgage",
            "account_last4": None,
            "notes": None,
            "balance": 250000.00,
            "apr": 6.125,
            "min_payment": 1850.00,
            "due_day": 1,
            "credit_limit": None,
            "is_active": True,
        },
    )
    assert created.status_code == 201
    debt = created.json()
    debt_id = debt["id"]
    assert debt["notes"] is None

    # Simulate Edit modal saving a note via full PATCH payload
    patched = client.patch(
        f"/api/debts/{debt_id}",
        json={
            "name": "Primary Mortgage",
            "category": "mortgage",
            "account_last4": "4821",
            "notes": "Escrow includes taxes and insurance\nAutopay on the 1st",
            "balance": 250000.00,
            "apr": 6.125,
            "min_payment": 1850.00,
            "due_day": 1,
            "credit_limit": None,
            "is_active": True,
        },
    )
    assert patched.status_code == 200
    assert patched.headers.get("cache-control") == "no-store"
    assert patched.json()["account_last4"] == "4821"
    assert patched.json()["notes"] == "Escrow includes taxes and insurance\nAutopay on the 1st"

    # Fetch back via both list and detail endpoints (simulating reopening Edit & page reload)
    listed = client.get("/api/debts?include_inactive=false")
    assert listed.status_code == 200
    assert listed.headers.get("cache-control") == "no-store"
    matched = [item for item in listed.json() if item["id"] == debt_id]
    assert len(matched) == 1
    assert matched[0]["account_last4"] == "4821"
    assert matched[0]["notes"] == "Escrow includes taxes and insurance\nAutopay on the 1st"

    fetched = client.get(f"/api/debts/{debt_id}")
    assert fetched.status_code == 200
    assert fetched.headers.get("cache-control") == "no-store"
    assert fetched.json()["notes"] == "Escrow includes taxes and insurance\nAutopay on the 1st"

    # Update note, then clear it and verify persistence on list & detail endpoints
    updated = client.patch(
        f"/api/debts/{debt_id}",
        json={"notes": "Refinance review in Q3"},
    )
    assert updated.status_code == 200
    assert updated.json()["notes"] == "Refinance review in Q3"
    assert client.get(f"/api/debts/{debt_id}").json()["notes"] == "Refinance review in Q3"

    cleared = client.patch(f"/api/debts/{debt_id}", json={"notes": None})
    assert cleared.status_code == 200
    assert cleared.json()["notes"] is None
    assert client.get("/api/debts?include_inactive=false").json()[0]["notes"] is None
    assert client.get(f"/api/debts/{debt_id}").json()["notes"] is None


def test_non_mortgage_debt_payment_pi_split_create_edit_clear_and_delete(
    client: TestClient,
) -> None:
    """GRE-28: Principal/Interest breakdown works on credit cards & loans (not only mortgages)."""
    _register_and_login(client, "non_mtg_pi", "non_mtg_pi@example.com")

    auto_loan = client.post(
        "/api/debts",
        json={
            "name": "Civic Auto Loan",
            "category": "auto_loan",
            "balance": 12000.00,
            "apr": 6.000,
            "min_payment": 350.00,
            "due_day": 15,
        },
    ).json()
    debt_id = auto_loan["id"]

    # 1. Log P/I split payment without escrow -> reduces balance by principal only ($290), not full $350
    p1 = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "amount": 350.00,
            "principal_amount": 290.00,
            "interest_amount": 60.00,
            "payment_date": "2026-10-15",
            "note": "Oct auto payment with P/I split",
        },
    )
    assert p1.status_code == 201, p1.text
    p1_body = p1.json()
    assert p1_body["entry_type"] == "payment"
    assert p1_body["amount"] == 350.00
    assert p1_body["principal_amount"] == 290.00
    assert p1_body["interest_amount"] == 60.00
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 11710.00

    # 2. Mismatched P + I != amount rejected with 422 and zero DB side effects
    bad_split = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "amount": 350.00,
            "principal_amount": 250.00,
            "interest_amount": 50.00,
            "payment_date": "2026-10-20",
        },
    )
    assert bad_split.status_code == 422
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 11710.00
    assert len(client.get(f"/api/debts/{debt_id}/payments").json()) == 1

    # 3. Edit P/I split -> only principal delta adjusts balance (290 -> 300 = -10 balance)
    edit_p1 = client.patch(
        f"/api/payments/{p1_body['id']}",
        json={
            "amount": 350.00,
            "principal_amount": 300.00,
            "interest_amount": 50.00,
        },
    )
    assert edit_p1.status_code == 200, edit_p1.text
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 11700.00

    # 4. Clear breakdown -> full $350 now applies to principal (extra -$50 balance)
    clear_p1 = client.patch(
        f"/api/payments/{p1_body['id']}",
        json={
            "principal_amount": None,
            "interest_amount": None,
            "escrow_amount": None,
        },
    )
    assert clear_p1.status_code == 200, clear_p1.text
    assert clear_p1.json()["principal_amount"] is None
    assert clear_p1.json()["interest_amount"] is None
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 11650.00

    # 5. Re-apply split (P=310, I=40 -> balance +40 = 11690) then delete -> restores principal only (+310 = 12000)
    resplit = client.patch(
        f"/api/payments/{p1_body['id']}",
        json={"principal_amount": 310.00, "interest_amount": 40.00},
    )
    assert resplit.status_code == 200
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 11690.00

    assert client.delete(f"/api/payments/{p1_body['id']}").status_code == 200
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 12000.00


def test_debt_interest_charge_fee_and_adjustment_lifecycle_and_validation(
    client: TestClient,
) -> None:
    """GRE-28: Log, edit, filter, and delete interest_charge, fee, and adjustment entries."""
    _register_and_login(client, "charge_user", "charge_user@example.com")

    card = client.post(
        "/api/debts",
        json={
            "name": "Rewards Card",
            "category": "credit_card",
            "balance": 1000.00,
            "apr": 24.000,
            "min_payment": 35.00,
            "due_day": 10,
            "credit_limit": 5000.00,
        },
    ).json()
    debt_id = card["id"]

    # 1. Log interest_charge -> increases balance (1000.00 -> 1020.00)
    c_int = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "entry_type": "interest_charge",
            "amount": 20.00,
            "payment_date": "2026-10-01",
            "note": "Monthly statement interest",
        },
    )
    assert c_int.status_code == 201, c_int.text
    c_int_body = c_int.json()
    assert c_int_body["entry_type"] == "interest_charge"
    assert c_int_body["amount"] == 20.00
    assert c_int_body["principal_amount"] is None
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 1020.00

    # 2. Log fee -> increases balance (1020.00 -> 1055.00)
    c_fee = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "entry_type": "fee",
            "amount": 35.00,
            "payment_date": "2026-10-05",
            "note": "Annual fee",
        },
    )
    assert c_fee.status_code == 201, c_fee.text
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 1055.00

    # 3. Log positive adjustment (+10.50 -> 1065.50) and negative adjustment (-15.50 -> 1050.00)
    adj_pos = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "entry_type": "adjustment",
            "amount": 10.50,
            "payment_date": "2026-10-10",
            "note": "Reconcile up",
        },
    )
    assert adj_pos.status_code == 201, adj_pos.text
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 1065.50

    adj_neg = client.post(
        f"/api/debts/{debt_id}/payments",
        json={
            "entry_type": "adjustment",
            "amount": -15.50,
            "payment_date": "2026-10-12",
            "note": "Statement credit",
        },
    )
    assert adj_neg.status_code == 201, adj_neg.text
    assert adj_neg.json()["amount"] == -15.50
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 1050.00

    # 4. Filter by entry_type works on both /api/debts/{id}/payments and /api/payments
    only_int = client.get(f"/api/debts/{debt_id}/payments?entry_type=interest_charge").json()
    assert len(only_int) == 1
    assert only_int[0]["id"] == c_int_body["id"]
    assert len(client.get("/api/payments?entry_type=adjustment").json()) == 2

    # 5. Refusal tests produce zero DB side effects
    bad_entries = [
        {"entry_type": "interest_charge", "amount": 0.0, "payment_date": "2026-10-15"},
        {"entry_type": "interest_charge", "amount": -5.0, "payment_date": "2026-10-15"},
        {"entry_type": "fee", "amount": -10.0, "payment_date": "2026-10-15"},
        {"entry_type": "adjustment", "amount": 0.0, "payment_date": "2026-10-15"},
        {
            "entry_type": "interest_charge",
            "amount": 20.0,
            "principal_amount": 0.0,
            "interest_amount": 20.0,
            "payment_date": "2026-10-15",
        },
    ]
    for bad in bad_entries:
        assert client.post(f"/api/debts/{debt_id}/payments", json=bad).status_code == 422
    assert client.patch(f"/api/payments/{c_int_body['id']}", json={"entry_type": None}).status_code == 422
    assert client.patch(
        f"/api/payments/{c_int_body['id']}",
        json={"principal_amount": 10.0, "interest_amount": 10.0},
    ).status_code == 422
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 1050.00
    assert len(client.get(f"/api/debts/{debt_id}/payments").json()) == 4

    # 6. Edit interest_charge upward (20 -> 30 => +10 => 1060.00) and downward (30 -> 12 => -18 => 1042.00)
    assert client.patch(f"/api/payments/{c_int_body['id']}", json={"amount": 30.00}).status_code == 200
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 1060.00
    assert client.patch(f"/api/payments/{c_int_body['id']}", json={"amount": 12.00}).status_code == 200
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 1042.00

    # 7. Switch entry_type from fee (+35) to payment (-35) => net -70 => 972.00
    switched = client.patch(
        f"/api/payments/{c_fee.json()['id']}",
        json={"entry_type": "payment", "amount": 35.00},
    )
    assert switched.status_code == 200
    assert switched.json()["entry_type"] == "payment"
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 972.00

    # 8. Delete interest_charge (+12 -> -12 = 960.00) and negative adjustment (-15.50 -> +15.50 = 975.50)
    assert client.delete(f"/api/payments/{c_int_body['id']}").status_code == 200
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 960.00
    assert client.delete(f"/api/payments/{adj_neg.json()['id']}").status_code == 200
    assert client.get(f"/api/debts/{debt_id}").json()["balance"] == 975.50

    # 9. Logging interest_charge on an inactive $0.00 debt reactivates it; deleting returns balance
    # to $0.00 without auto-deactivating (deactivation is strictly manual)
    paid_off_card = client.post(
        "/api/debts",
        json={
            "name": "Zero Card",
            "category": "credit_card",
            "balance": 0.00,
            "apr": 19.99,
            "min_payment": 25.00,
            "due_day": 5,
            "is_active": False,
        },
    ).json()
    trailing_int = client.post(
        f"/api/debts/{paid_off_card['id']}/payments",
        json={
            "entry_type": "interest_charge",
            "amount": 14.25,
            "payment_date": "2026-11-01",
            "note": "Trailing interest",
        },
    )
    assert trailing_int.status_code == 201
    reactivated = client.get(f"/api/debts/{paid_off_card['id']}").json()
    assert reactivated["balance"] == 14.25
    assert reactivated["is_active"] is True

    assert client.delete(f"/api/payments/{trailing_int.json()['id']}").status_code == 200
    back_to_zero = client.get(f"/api/debts/{paid_off_card['id']}").json()
    assert back_to_zero["balance"] == 0.00
    assert back_to_zero["is_active"] is True


def test_debt_has_scheduled_payment_flag_lifecycle_and_isolation(client: TestClient) -> None:
    _register_and_login(client, "sched_badge_alice", "sched_badge_alice@example.com")

    checking = client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 5000.00},
    ).json()

    card_a = client.post(
        "/api/debts",
        json={
            "name": "Card A",
            "category": "credit_card",
            "balance": 1200.00,
            "apr": 21.99,
            "min_payment": 45.00,
            "due_day": 15,
        },
    ).json()
    card_b = client.post(
        "/api/debts",
        json={
            "name": "Card B",
            "category": "credit_card",
            "balance": 800.00,
            "apr": 18.50,
            "min_payment": 30.00,
            "due_day": 20,
        },
    ).json()

    # Newly created debts have has_scheduled_payment = False
    assert card_a["has_scheduled_payment"] is False
    assert card_b["has_scheduled_payment"] is False
    assert client.get(f"/api/debts/{card_a['id']}").json()["has_scheduled_payment"] is False

    # Inactive scheduled payment does NOT set has_scheduled_payment
    inactive_cf = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": card_a["id"],
            "title": "Paused Auto-Pay A",
            "flow_type": "transfer",
            "amount": 100.00,
            "frequency": "monthly",
            "next_date": "2026-12-15",
            "is_active": False,
        },
    )
    assert inactive_cf.status_code == 201
    assert client.get(f"/api/debts/{card_a['id']}").json()["has_scheduled_payment"] is False

    # Active transfer linked to Card A flips Card A to True while Card B stays False
    active_transfer = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": card_a["id"],
            "title": "Auto-Pay Card A",
            "flow_type": "transfer",
            "amount": 125.00,
            "frequency": "monthly",
            "next_date": "2026-12-15",
            "is_active": True,
        },
    )
    assert active_transfer.status_code == 201
    active_transfer_id = active_transfer.json()["id"]

    by_id = {d["id"]: d for d in client.get("/api/debts").json()}
    assert by_id[card_a["id"]]["has_scheduled_payment"] is True
    assert by_id[card_b["id"]]["has_scheduled_payment"] is False
    assert client.get(f"/api/debts/{card_a['id']}").json()["has_scheduled_payment"] is True
    assert (
        client.patch(f"/api/debts/{card_a['id']}", json={"notes": "Auto-pay enabled"}).json()[
            "has_scheduled_payment"
        ]
        is True
    )

    # Active debit linked to Card B also sets has_scheduled_payment = True
    active_debit = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": card_b["id"],
            "title": "Monthly Debit Card B",
            "flow_type": "debit",
            "amount": 75.00,
            "frequency": "monthly",
            "next_date": "2026-12-20",
            "is_active": True,
        },
    )
    assert active_debit.status_code == 201
    assert client.get(f"/api/debts/{card_b['id']}").json()["has_scheduled_payment"] is True

    # Deactivating Card A's schedule flips it back to False; deleting Card B's flips it to False
    assert (
        client.patch(f"/api/cashflows/{active_transfer_id}", json={"is_active": False}).status_code
        == 200
    )
    assert client.get(f"/api/debts/{card_a['id']}").json()["has_scheduled_payment"] is False

    assert client.delete(f"/api/cashflows/{active_debit.json()['id']}").status_code == 200
    assert client.get(f"/api/debts/{card_b['id']}").json()["has_scheduled_payment"] is False

    # Re-enable Card A's schedule and confirm tenant isolation for a second user
    assert (
        client.patch(f"/api/cashflows/{active_transfer_id}", json={"is_active": True}).status_code
        == 200
    )
    assert client.get(f"/api/debts/{card_a['id']}").json()["has_scheduled_payment"] is True

    client.post("/api/auth/logout")
    _register_and_login(client, "sched_badge_bob", "sched_badge_bob@example.com")
    bob_card = client.post(
        "/api/debts",
        json={
            "name": "Bob Card",
            "category": "credit_card",
            "balance": 500.00,
            "apr": 15.00,
            "min_payment": 25.00,
            "due_day": 10,
        },
    ).json()
    assert bob_card["has_scheduled_payment"] is False
    assert client.get("/api/debts").json()[0]["has_scheduled_payment"] is False


def test_zero_balance_never_auto_deactivates_debt_accounts(client: TestClient) -> None:
    """Regression: reaching $0 via manual payment, scheduled execution, or reconciliation keeps is_active=True."""
    _register_and_login(client, "no_autodeact", "no_autodeact@example.com")

    checking = client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 5000.00},
    ).json()

    # 1. Manual payment bringing balance to $0 keeps is_active == True
    manual_card = client.post(
        "/api/debts",
        json={
            "name": "Manual Payoff Card",
            "category": "credit_card",
            "balance": 350.00,
            "apr": 19.99,
            "min_payment": 35.00,
            "due_day": 15,
            "credit_limit": 5000.00,
        },
    ).json()
    pmt_res = client.post(
        f"/api/debts/{manual_card['id']}/payments",
        json={"amount": 350.00, "payment_date": "2026-12-01", "note": "Paid in full"},
    )
    assert pmt_res.status_code == 201
    manual_after = client.get(f"/api/debts/{manual_card['id']}").json()
    assert manual_after["balance"] == 0.00
    assert manual_after["is_active"] is True

    # 2. Scheduled payment execution bringing balance to $0 keeps is_active == True
    sched_loan = client.post(
        "/api/debts",
        json={
            "name": "Scheduled Payoff Loan",
            "category": "auto_loan",
            "balance": 425.00,
            "apr": 6.25,
            "min_payment": 200.00,
            "due_day": 20,
        },
    ).json()
    sched_cf = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": sched_loan["id"],
            "title": "Final Auto Payment",
            "flow_type": "transfer",
            "amount": 425.00,
            "frequency": "monthly",
            "next_date": "2026-12-05",
        },
    ).json()
    exec_res = client.post(
        f"/api/cashflows/{sched_cf['id']}/execute",
        json={"posted_date": "2026-12-05"},
    )
    assert exec_res.status_code == 200
    exec_body = exec_res.json()
    assert exec_body["debt_account"]["balance"] == 0.00
    assert exec_body["debt_account"]["is_active"] is True
    assert client.get(f"/api/debts/{sched_loan['id']}").json()["is_active"] is True

    # 3. Reconciling balance to $0 via negative adjustment keeps is_active == True
    reconcile_card = client.post(
        "/api/debts",
        json={
            "name": "Reconciled Card",
            "category": "credit_card",
            "balance": 120.00,
            "apr": 22.00,
            "min_payment": 25.00,
            "due_day": 10,
            "credit_limit": 2000.00,
        },
    ).json()
    adj_res = client.post(
        f"/api/debts/{reconcile_card['id']}/payments",
        json={
            "entry_type": "adjustment",
            "amount": -120.00,
            "payment_date": "2026-12-06",
            "note": "Statement balance reconciliation",
        },
    )
    assert adj_res.status_code == 201
    reconcile_after = client.get(f"/api/debts/{reconcile_card['id']}").json()
    assert reconcile_after["balance"] == 0.00
    assert reconcile_after["is_active"] is True

    # 4. Reconciling/editing balance directly to $0 via PATCH keeps is_active == True
    patch_card = client.post(
        "/api/debts",
        json={
            "name": "Direct Patch Card",
            "category": "credit_card",
            "balance": 75.00,
            "apr": 18.00,
            "min_payment": 25.00,
            "due_day": 12,
        },
    ).json()
    patch_bal = client.patch(f"/api/debts/{patch_card['id']}", json={"balance": 0.00})
    assert patch_bal.status_code == 200
    assert patch_bal.json()["balance"] == 0.00
    assert patch_bal.json()["is_active"] is True

    # All 4 active $0 debts remain visible in the default active-only list
    active_list = client.get("/api/debts?include_inactive=false").json()
    assert len(active_list) == 4
    assert all(d["balance"] == 0.00 and d["is_active"] is True for d in active_list)

    # 5. Downstream analytics/projections handle all-zero active debts cleanly (no div-by-zero)
    summary = client.get("/api/analytics/debt-summary").json()
    assert summary["total_debt"] == 0.00
    assert summary["weighted_avg_apr"] == 0.000
    assert summary["total_monthly_minimums"] == 0.00
    assert summary["total_credit_limit"] == 7000.00
    assert summary["credit_utilization_pct"] == 0.00
    assert summary["active_debt_count"] == 4

    sim = client.post("/api/analytics/payoff-simulation", json={"extra_monthly_payment": 100.00})
    assert sim.status_code == 200
    sim_body = sim.json()
    assert sim_body["avalanche"]["months_to_debt_free"] == 0
    assert sim_body["avalanche"]["accounts"] == []

    forecast = client.get("/api/analytics/cashflow-forecast?days=30&start_date=2026-12-01")
    assert forecast.status_code == 200
    # Unlinked active $0 debts must not project phantom minimum-payment outflows
    all_events = [evt for pt in forecast.json()["points"] for evt in pt["events"]]
    assert not any("min payment due" in evt for evt in all_events)

    dashboard = client.get("/api/analytics/dashboard")
    assert dashboard.status_code == 200
    assert dashboard.json()["total_debt"] == 0.00
    assert dashboard.json()["total_min_monthly_debt_payment"] == 0.00
    assert dashboard.json()["active_debt_count"] == 4

    # 6. Manual deactivation via PATCH still sets is_active == False (and reactivation still works)
    deact = client.patch(f"/api/debts/{manual_card['id']}", json={"is_active": False})
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False
    assert deact.json()["balance"] == 0.00
    assert len(client.get("/api/debts?include_inactive=false").json()) == 3

    react = client.patch(f"/api/debts/{manual_card['id']}", json={"is_active": True})
    assert react.status_code == 200
    assert react.json()["is_active"] is True
    assert react.json()["balance"] == 0.00
    assert len(client.get("/api/debts?include_inactive=false").json()) == 4


def test_debt_last_transaction_date_lifecycle_bulk_and_isolation(client: TestClient) -> None:
    """FT-30: last_transaction_date aggregates max payment_date across all debt transaction types."""
    _register_and_login(client, "last_tx_alice", "last_tx_alice@example.com")

    checking = client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 5000.00},
    ).json()

    card_a = client.post(
        "/api/debts",
        json={
            "name": "Card A",
            "category": "credit_card",
            "balance": 1500.00,
            "apr": 21.99,
            "min_payment": 45.00,
            "due_day": 15,
        },
    ).json()
    card_b = client.post(
        "/api/debts",
        json={
            "name": "Card B",
            "category": "personal_loan",
            "balance": 800.00,
            "apr": 11.50,
            "min_payment": 50.00,
            "due_day": 20,
        },
    ).json()
    card_a_id = card_a["id"]
    card_b_id = card_b["id"]

    # 1. Newly created debts with no transactions return last_transaction_date == None
    assert card_a["last_transaction_date"] is None
    assert card_b["last_transaction_date"] is None
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] is None
    assert (
        client.patch(f"/api/debts/{card_a_id}", json={"notes": "No tx yet"}).json()[
            "last_transaction_date"
        ]
        is None
    )
    by_id = {d["id"]: d for d in client.get("/api/debts").json()}
    assert by_id[card_a_id]["last_transaction_date"] is None
    assert by_id[card_b_id]["last_transaction_date"] is None

    # 2. Recording a payment sets last_transaction_date
    p1 = client.post(
        f"/api/debts/{card_a_id}/payments",
        json={
            "entry_type": "payment",
            "amount": 100.00,
            "payment_date": "2026-10-10",
            "note": "October payment",
        },
    )
    assert p1.status_code == 201
    p1_id = p1.json()["id"]
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] == "2026-10-10"

    # 3. Recording an interest_charge with a newer date advances last_transaction_date
    c_int = client.post(
        f"/api/debts/{card_a_id}/payments",
        json={
            "entry_type": "interest_charge",
            "amount": 22.50,
            "payment_date": "2026-10-25",
            "note": "Monthly interest",
        },
    )
    assert c_int.status_code == 201
    c_int_id = c_int.json()["id"]
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] == "2026-10-25"

    # 4. Adding an older backdated fee keeps last_transaction_date at the max date (2026-10-25)
    c_fee = client.post(
        f"/api/debts/{card_a_id}/payments",
        json={
            "entry_type": "fee",
            "amount": 15.00,
            "payment_date": "2026-10-05",
            "note": "Backdated fee",
        },
    )
    assert c_fee.status_code == 201
    c_fee_id = c_fee.json()["id"]
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] == "2026-10-25"

    # 5. Recording a reconciliation adjustment with an even newer date advances last_transaction_date
    adj = client.post(
        f"/api/debts/{card_a_id}/payments",
        json={
            "entry_type": "adjustment",
            "amount": -12.50,
            "payment_date": "2026-11-03",
            "note": "Statement balance reconciliation",
        },
    )
    assert adj.status_code == 201
    adj_id = adj.json()["id"]

    # Bulk GET /api/debts and single-debt GET / PATCH / PUT all agree (while Card B stays None)
    by_id = {d["id"]: d for d in client.get("/api/debts").json()}
    assert by_id[card_a_id]["last_transaction_date"] == "2026-11-03"
    assert by_id[card_b_id]["last_transaction_date"] is None
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] == "2026-11-03"
    assert (
        client.patch(f"/api/debts/{card_a_id}", json={"notes": "Reconciled"}).json()[
            "last_transaction_date"
        ]
        == "2026-11-03"
    )
    assert (
        client.put(f"/api/debts/{card_a_id}", json={"notes": "Reconciled via PUT"}).json()[
            "last_transaction_date"
        ]
        == "2026-11-03"
    )

    # 6. Editing the newest transaction's date updates last_transaction_date accurately
    assert (
        client.patch(f"/api/payments/{adj_id}", json={"payment_date": "2026-10-20"}).status_code
        == 200
    )
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] == "2026-10-25"

    # 7. Deleting the newest transaction reverts last_transaction_date step-by-step down to None
    assert client.delete(f"/api/payments/{c_int_id}").status_code == 200
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] == "2026-10-20"

    assert client.delete(f"/api/payments/{adj_id}").status_code == 200
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] == "2026-10-10"

    assert client.delete(f"/api/payments/{p1_id}").status_code == 200
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] == "2026-10-05"

    assert client.delete(f"/api/payments/{c_fee_id}").status_code == 200
    assert client.get(f"/api/debts/{card_a_id}").json()["last_transaction_date"] is None
    by_id = {d["id"]: d for d in client.get("/api/debts").json()}
    assert by_id[card_a_id]["last_transaction_date"] is None

    # 8. Executing a linked scheduled payment updates last_transaction_date; reversing reverts it
    sched = client.post(
        "/api/cashflows",
        json={
            "asset_account_id": checking["id"],
            "linked_debt_id": card_b_id,
            "title": "Loan Autopay",
            "flow_type": "transfer",
            "amount": 100.00,
            "frequency": "monthly",
            "next_date": "2026-11-15",
        },
    ).json()
    exec_resp = client.post(
        f"/api/cashflows/{sched['id']}/execute",
        json={"posted_date": "2026-11-15"},
    )
    assert exec_resp.status_code == 200
    exec_body = exec_resp.json()
    assert exec_body["debt_account"]["last_transaction_date"] == "2026-11-15"
    assert client.get(f"/api/debts/{card_b_id}").json()["last_transaction_date"] == "2026-11-15"

    rev_resp = client.post(
        f"/api/cashflows/ledger/{exec_body['ledger_entry']['id']}/reverse",
        json={"posted_date": "2026-11-16"},
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["debt_account"]["last_transaction_date"] is None
    assert client.get(f"/api/debts/{card_b_id}").json()["last_transaction_date"] is None

    # 9. Tenant isolation: a second user's debt transactions do not leak across users
    client.post(
        f"/api/debts/{card_b_id}/payments",
        json={"entry_type": "payment", "amount": 50.00, "payment_date": "2026-12-01"},
    )
    assert client.get(f"/api/debts/{card_b_id}").json()["last_transaction_date"] == "2026-12-01"

    client.post("/api/auth/logout")
    _register_and_login(client, "last_tx_bob", "last_tx_bob@example.com")
    bob_debt = client.post(
        "/api/debts",
        json={
            "name": "Bob Card",
            "category": "credit_card",
            "balance": 300.00,
            "apr": 19.00,
            "min_payment": 25.00,
            "due_day": 10,
        },
    ).json()
    assert bob_debt["last_transaction_date"] is None
    assert client.get("/api/debts").json()[0]["last_transaction_date"] is None
