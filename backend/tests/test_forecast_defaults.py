from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import _table_needs_migration
from app.models import AuditLog, User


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
    name: str,
    account_type: str,
    balance: float,
    subtype: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "account_type": account_type,
        "balance": balance,
    }
    if subtype is not None:
        payload["subtype"] = subtype
    resp = client.post("/api/assets", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_forecast_defaults_crud_validation_persistence_and_audit(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "fc_def_owner", "fc_def_owner@example.com")

    # Initial default is None (meaning all checking & savings accounts)
    initial = client.get("/api/analytics/cashflow-forecast/defaults")
    assert initial.status_code == 200, initial.text
    assert initial.json() == {"asset_ids": None}

    chk_main = _create_asset(client, "Main Checking", "checking", 3000.00)
    sav_house = _create_asset(client, "Household Savings", "savings", 2000.00)
    sav_emerg = _create_asset(client, "Emergency Fund", "savings", 10000.00)

    # Empty list, non-positive IDs, and booleans are rejected with 422
    for invalid_ids in ([], [0], [-5], [True]):
        bad = client.put(
            "/api/analytics/cashflow-forecast/defaults",
            json={"asset_ids": invalid_ids},
        )
        assert bad.status_code == 422, f"Expected 422 for {invalid_ids!r}, got {bad.status_code}"

    # Verify zero DB side effects after rejected writes
    assert client.get("/api/analytics/cashflow-forecast/defaults").json() == {"asset_ids": None}

    # Unknown asset ID rejected with 404
    missing = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": [chk_main["id"], 999999]},
    )
    assert missing.status_code == 404, missing.text
    assert client.get("/api/analytics/cashflow-forecast/defaults").json() == {"asset_ids": None}

    # Save custom subset with duplicates -> deduplicates preserving order
    saved = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": [sav_house["id"], chk_main["id"], sav_house["id"]]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"asset_ids": [sav_house["id"], chk_main["id"]]}

    # Persists across reads and on workspace owner's User row
    fetched = client.get("/api/analytics/cashflow-forecast/defaults")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json() == {"asset_ids": [sav_house["id"], chk_main["id"]]}

    db_session.expire_all()
    owner_row = db_session.scalar(select(User).where(User.id == owner["id"]))
    assert owner_row is not None
    assert owner_row.default_forecast_asset_ids_json is not None

    # Forecast with no query params uses saved defaults (Main Checking + Household Savings = $5,000, excluding Emergency Fund)
    fc_saved = client.get("/api/analytics/cashflow-forecast?days=10&start_date=2026-12-01")
    assert fc_saved.status_code == 200, fc_saved.text
    assert fc_saved.json()["starting_liquid_balance"] == 5000.00

    # Audit log recorded forecast.defaults_updated
    audits = list(
        db_session.scalars(
            select(AuditLog)
            .where(
                AuditLog.workspace_owner_id == owner["id"],
                AuditLog.action == "forecast.defaults_updated",
            )
            .order_by(AuditLog.id.asc())
        )
    )
    assert len(audits) == 1
    assert audits[0].entity_type == "user"
    assert audits[0].entity_id == owner["id"]

    # Reset defaults to None -> forecast returns to all checking & savings ($15,000)
    reset = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": None},
    )
    assert reset.status_code == 200, reset.text
    assert reset.json() == {"asset_ids": None}
    assert client.get("/api/analytics/cashflow-forecast/defaults").json() == {"asset_ids": None}

    fc_reset = client.get("/api/analytics/cashflow-forecast?days=10&start_date=2026-12-01")
    assert fc_reset.status_code == 200, fc_reset.text
    assert fc_reset.json()["starting_liquid_balance"] == 15000.00
    assert sav_emerg["id"] > 0


def test_forecast_defaults_deleted_account_cleanup(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = _register(client, "fc_del_owner", "fc_del_owner@example.com")

    sav2 = _create_asset(client, "Backup Savings", "savings", 5000.00)
    chk1 = _create_asset(client, "Checking 1", "checking", 1200.00)
    sav1 = _create_asset(client, "Savings 1", "savings", 800.00)

    put_resp = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": [chk1["id"], sav1["id"]]},
    )
    assert put_resp.status_code == 200, put_resp.text
    assert put_resp.json() == {"asset_ids": [chk1["id"], sav1["id"]]}

    # Deleting one saved account eagerly prunes it so a newly created asset (even if SQLite
    # reuses the deleted rowid) is NOT resurrected into saved defaults.
    del_resp = client.delete(f"/api/assets/{sav1['id']}")
    assert del_resp.status_code == 200, del_resp.text

    new_after_sav1 = _create_asset(client, "New Savings After Sav1", "savings", 300.00)

    after_one = client.get("/api/analytics/cashflow-forecast/defaults")
    assert after_one.status_code == 200, after_one.text
    assert after_one.json() == {"asset_ids": [chk1["id"]]}
    assert new_after_sav1["id"] not in (after_one.json()["asset_ids"] or [])

    db_session.expire_all()
    owner_row = db_session.scalar(select(User).where(User.id == owner["id"]))
    assert owner_row is not None
    assert owner_row.default_forecast_asset_ids_json == f"[{chk1['id']}]"

    fc_after_one = client.get("/api/analytics/cashflow-forecast?days=7&start_date=2026-12-01")
    assert fc_after_one.status_code == 200, fc_after_one.text
    assert fc_after_one.json()["starting_liquid_balance"] == 1200.00

    # Deleting the last remaining saved account eagerly clears defaults to None so a newly
    # created asset is NOT resurrected into defaults, and forecast uses all remaining liquid accounts.
    del_resp2 = client.delete(f"/api/assets/{chk1['id']}")
    assert del_resp2.status_code == 200, del_resp2.text

    new_after_chk1 = _create_asset(client, "New Checking After Chk1", "checking", 400.00)

    after_all = client.get("/api/analytics/cashflow-forecast/defaults")
    assert after_all.status_code == 200, after_all.text
    assert after_all.json() == {"asset_ids": None}
    assert new_after_chk1["id"] > 0

    db_session.expire_all()
    owner_row = db_session.scalar(select(User).where(User.id == owner["id"]))
    assert owner_row is not None
    assert owner_row.default_forecast_asset_ids_json is None

    fc_after_all = client.get("/api/analytics/cashflow-forecast?days=7&start_date=2026-12-01")
    assert fc_after_all.status_code == 200, fc_after_all.text
    assert fc_after_all.json()["starting_liquid_balance"] == 5700.00
    assert sav2["id"] > 0


def test_forecast_defaults_update_requires_asset_ids_key(client: TestClient) -> None:
    _register(client, "fc_req_owner", "fc_req_owner@example.com")
    chk = _create_asset(client, "Primary Checking", "checking", 1500.00)

    # Save a valid default first to verify rejected payloads do not reset it to None
    saved = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": [chk["id"]]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"asset_ids": [chk["id"]]}

    # Empty object {} and typo keys must be rejected with 422
    for bad_payload in ({}, {"assetIds": [chk["id"]]}):
        resp = client.put(
            "/api/analytics/cashflow-forecast/defaults",
            json=bad_payload,
        )
        assert (
            resp.status_code == 422
        ), f"Expected 422 for {bad_payload!r}, got {resp.status_code}"

    # Saved defaults remain untouched
    assert client.get("/api/analytics/cashflow-forecast/defaults").json() == {
        "asset_ids": [chk["id"]]
    }

    # Explicit null still resets defaults to None
    reset = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": None},
    )
    assert reset.status_code == 200, reset.text
    assert reset.json() == {"asset_ids": None}


def test_forecast_defaults_roles_bearer_token_and_cross_tenant_isolation(
    client: TestClient,
) -> None:
    # Workspace A
    _register(client, "ws_a_owner", "ws_a_owner@example.com")
    a_chk = _create_asset(client, "A Checking", "checking", 2500.00)
    a_sav = _create_asset(client, "A Savings", "savings", 4500.00)

    # Create full and read_only workspace members
    full_res = client.post(
        "/api/users/members",
        json={
            "username": "ws_a_full",
            "email": "ws_a_full@example.com",
            "password": "FullPassword123!",
            "role": "full",
        },
    )
    assert full_res.status_code == 201, full_res.text

    ro_res = client.post(
        "/api/users/members",
        json={
            "username": "ws_a_ro",
            "email": "ws_a_ro@example.com",
            "password": "RoPassword123!",
            "role": "read_only",
        },
    )
    assert ro_res.status_code == 201, ro_res.text

    # Owner creates a Bearer API token with read:analytics
    tok_res = client.post(
        "/api/users/tokens",
        json={"name": "Forecast Reader", "scopes": ["read:analytics"]},
    )
    assert tok_res.status_code == 201, tok_res.text
    raw_token = tok_res.json()["token"]

    # Full member can update workspace defaults (saved on workspace owner's row)
    _login(client, "ws_a_full", "FullPassword123!")
    full_put = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": [a_chk["id"]]},
    )
    assert full_put.status_code == 200, full_put.text
    assert full_put.json() == {"asset_ids": [a_chk["id"]]}

    # Read-only member can read defaults & forecast, but PUT is refused with 403
    _login(client, "ws_a_ro", "RoPassword123!")
    ro_get = client.get("/api/analytics/cashflow-forecast/defaults")
    assert ro_get.status_code == 200, ro_get.text
    assert ro_get.json() == {"asset_ids": [a_chk["id"]]}

    ro_fc = client.get("/api/analytics/cashflow-forecast?days=7&start_date=2026-12-01")
    assert ro_fc.status_code == 200, ro_fc.text
    assert ro_fc.json()["starting_liquid_balance"] == 2500.00

    ro_put = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": [a_sav["id"]]},
    )
    assert ro_put.status_code == 403, ro_put.text

    # Unchanged after read_only refusal
    assert client.get("/api/analytics/cashflow-forecast/defaults").json() == {
        "asset_ids": [a_chk["id"]]
    }

    # Bearer token can GET /defaults and /cashflow-forecast, but PUT /defaults is blocked with 403
    _logout(client)
    bearer_headers = {"Authorization": f"Bearer {raw_token}"}
    tok_get = client.get(
        "/api/analytics/cashflow-forecast/defaults",
        headers=bearer_headers,
    )
    assert tok_get.status_code == 200, tok_get.text
    assert tok_get.json() == {"asset_ids": [a_chk["id"]]}

    tok_put = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": [a_sav["id"]]},
        headers=bearer_headers,
    )
    assert tok_put.status_code == 403, tok_put.text

    # Cross-tenant isolation: Workspace B cannot reference Workspace A's asset IDs
    _register(client, "ws_b_owner", "ws_b_owner@example.com")
    b_chk = _create_asset(client, "B Checking", "checking", 900.00)

    cross_put = client.put(
        "/api/analytics/cashflow-forecast/defaults",
        json={"asset_ids": [b_chk["id"], a_chk["id"]]},
    )
    assert cross_put.status_code == 404, cross_put.text
    assert client.get("/api/analytics/cashflow-forecast/defaults").json() == {"asset_ids": None}

    cross_fc = client.get(
        f"/api/analytics/cashflow-forecast?days=7&start_date=2026-12-01&asset_ids={b_chk['id']}&asset_ids={a_chk['id']}"
    )
    assert cross_fc.status_code == 404, cross_fc.text


def test_multi_account_forecast_math_internal_transfers_and_precedence(
    client: TestClient,
) -> None:
    _register(client, "fc_math_owner", "fc_math_owner@example.com")

    chk_main = _create_asset(client, "Main Checking", "checking", 4000.00)
    sav_joint = _create_asset(client, "Joint Savings", "savings", 1500.00)
    sav_other = _create_asset(client, "Separate Savings", "savings", 3000.00)
    brokerage = _create_asset(
        client,
        "Brokerage",
        "investment",
        8000.00,
        subtype="brokerage",
    )

    # 1. Transfer BETWEEN two selected accounts (Main Checking -> Joint Savings, $600 on Dec 5)
    #    Should net to $0.00 when {chk_main, sav_joint} are selected!
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": chk_main["id"],
                "to_asset_account_id": sav_joint["id"],
                "title": "Internal Savings Sweep",
                "flow_type": "transfer",
                "amount": 600.00,
                "frequency": "one_time",
                "next_date": "2026-12-05",
            },
        ).status_code
        == 201
    )

    # 2. Transfer LEAVING selected set (Main Checking -> Separate Savings, $400 on Dec 8)
    #    Should count as -$400 outflow when {chk_main, sav_joint} are selected,
    #    even though Separate Savings is also a savings account!
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": chk_main["id"],
                "to_asset_account_id": sav_other["id"],
                "title": "Fund Separate Savings",
                "flow_type": "transfer",
                "amount": 400.00,
                "frequency": "one_time",
                "next_date": "2026-12-08",
            },
        ).status_code
        == 201
    )

    # 3. Transfer ENTERING selected set (Separate Savings -> Joint Savings, $250 on Dec 10)
    #    Should count as +$250 inflow when {chk_main, sav_joint} are selected!
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": sav_other["id"],
                "to_asset_account_id": sav_joint["id"],
                "title": "Reimburse Joint Savings",
                "flow_type": "transfer",
                "amount": 250.00,
                "frequency": "one_time",
                "next_date": "2026-12-10",
            },
        ).status_code
        == 201
    )

    # 4. Transfer completely OUTSIDE selected set (Separate Savings -> Brokerage, $500 on Dec 12)
    #    Should be ignored when {chk_main, sav_joint} are selected!
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": sav_other["id"],
                "to_asset_account_id": brokerage["id"],
                "title": "Invest From Separate Savings",
                "flow_type": "transfer",
                "amount": 500.00,
                "frequency": "one_time",
                "next_date": "2026-12-12",
            },
        ).status_code
        == 201
    )

    # 5. Deposit to Main Checking ($1,000 on Dec 15)
    assert (
        client.post(
            "/api/cashflows",
            json={
                "asset_account_id": chk_main["id"],
                "title": "Paycheck",
                "flow_type": "deposit",
                "amount": 1000.00,
                "frequency": "one_time",
                "next_date": "2026-12-15",
            },
        ).status_code
        == 201
    )

    # Save defaults = [chk_main, sav_joint] (starting balance = 4000 + 1500 = 5500)
    assert (
        client.put(
            "/api/analytics/cashflow-forecast/defaults",
            json={"asset_ids": [chk_main["id"], sav_joint["id"]]},
        ).status_code
        == 200
    )

    # Resolution step 3: no query params -> uses saved defaults {chk_main, sav_joint}
    fc_def = client.get(
        "/api/analytics/cashflow-forecast?days=20&start_date=2026-12-01"
    ).json()
    assert fc_def["starting_liquid_balance"] == 5500.00
    pts = {p["projection_date"]: p for p in fc_def["points"]}

    # Dec 5: internal transfer between chk_main and sav_joint nets to $0.00
    assert pts["2026-12-05"]["delta"] == 0.00
    assert pts["2026-12-05"]["projected_balance"] == 5500.00
    assert any("internal transfer" in ev for ev in pts["2026-12-05"]["events"])

    # Dec 8: transfer leaving selected set -> -$400 -> 5100.00
    assert pts["2026-12-08"]["delta"] == -400.00
    assert pts["2026-12-08"]["projected_balance"] == 5100.00

    # Dec 10: transfer entering selected set -> +$250 -> 5350.00
    assert pts["2026-12-10"]["delta"] == 250.00
    assert pts["2026-12-10"]["projected_balance"] == 5350.00

    # Dec 12: transfer outside selected set -> ignored ($0.00, no events)
    assert pts["2026-12-12"]["delta"] == 0.00
    assert pts["2026-12-12"]["events"] == []
    assert pts["2026-12-12"]["projected_balance"] == 5350.00

    # Dec 15: deposit into selected set -> +$1,000 -> 6350.00
    assert pts["2026-12-15"]["delta"] == 1000.00
    assert pts["2026-12-15"]["projected_balance"] == 6350.00

    # Resolution step 2: explicit asset_ids query param overrides saved defaults
    # Selecting {sav_other, brokerage} -> starting balance = 3000 + 8000 = 11000
    # Dec 8: +$400 (entering from chk_main) -> 11400
    # Dec 10: -$250 (leaving to sav_joint) -> 11150
    # Dec 12: $0.00 (internal transfer sav_other -> brokerage) -> 11150
    fc_override = client.get(
        f"/api/analytics/cashflow-forecast?days=20&start_date=2026-12-01"
        f"&asset_ids={sav_other['id']}&asset_ids={brokerage['id']}"
    ).json()
    assert fc_override["starting_liquid_balance"] == 11000.00
    ov_pts = {p["projection_date"]: p for p in fc_override["points"]}
    assert ov_pts["2026-12-05"]["delta"] == 0.00
    assert ov_pts["2026-12-05"]["events"] == []
    assert ov_pts["2026-12-08"]["delta"] == 400.00
    assert ov_pts["2026-12-08"]["projected_balance"] == 11400.00
    assert ov_pts["2026-12-10"]["delta"] == -250.00
    assert ov_pts["2026-12-10"]["projected_balance"] == 11150.00
    assert ov_pts["2026-12-12"]["delta"] == 0.00
    assert ov_pts["2026-12-12"]["projected_balance"] == 11150.00
    assert any("internal transfer" in ev for ev in ov_pts["2026-12-12"]["events"])

    # Resolution step 1: asset_account_id takes precedence over BOTH asset_ids and saved defaults
    fc_single = client.get(
        f"/api/analytics/cashflow-forecast?days=20&start_date=2026-12-01"
        f"&asset_account_id={chk_main['id']}&asset_ids={sav_other['id']}&asset_ids={brokerage['id']}"
    ).json()
    assert fc_single["starting_liquid_balance"] == 4000.00
    single_pts = {p["projection_date"]: p for p in fc_single["points"]}
    assert single_pts["2026-12-05"]["asset_account_id"] == chk_main["id"]
    assert single_pts["2026-12-05"]["delta"] == -600.00
    assert single_pts["2026-12-05"]["projected_balance"] == 3400.00
    assert single_pts["2026-12-08"]["delta"] == -400.00
    assert single_pts["2026-12-08"]["projected_balance"] == 3000.00
    assert single_pts["2026-12-15"]["delta"] == 1000.00
    assert single_pts["2026-12-15"]["projected_balance"] == 4000.00


def test_users_table_migration_detector_requires_default_forecast_column() -> None:
    assert (
        _table_needs_migration(
            "users",
            "role IN ('owner', 'full', 'read_only')",
            {"id", "username", "email", "password_hash", "role", "workspace_owner_id", "token_version", "created_at"},
        )
        is True
    )
    assert (
        _table_needs_migration(
            "users",
            "role IN ('owner', 'full', 'read_only')",
            {
                "id",
                "username",
                "email",
                "password_hash",
                "role",
                "workspace_owner_id",
                "token_version",
                "default_forecast_asset_ids_json",
                "created_at",
            },
        )
        is False
    )
