from fastapi.testclient import TestClient


def _register_owner(client: TestClient, username: str = "owner1", email: str = "owner1@example.com"):
    res = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": "strong-password-1"},
    )
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["role"] == "owner"
    assert data["workspace_owner_id"] is None
    return data


def _login(client: TestClient, username: str, password: str):
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


def test_direct_member_creation_and_role_enforcement(client: TestClient) -> None:
    owner = _register_owner(client)

    # Owner creates a debt account in the shared workspace
    debt_res = client.post(
        "/api/debts",
        json={
            "name": "Household Visa",
            "category": "credit_card",
            "balance": 1200.00,
            "apr": 19.99,
            "min_payment": 50.00,
            "due_day": 15,
        },
    )
    assert debt_res.status_code == 201, debt_res.text
    debt_id = debt_res.json()["id"]

    # Owner directly creates Full and Read Only members
    full_res = client.post(
        "/api/users/members",
        json={
            "username": "partner_full",
            "email": "full@example.com",
            "password": "full-password-1",
            "role": "full",
        },
    )
    assert full_res.status_code == 201, full_res.text
    assert full_res.json()["role"] == "full"
    assert full_res.json()["workspace_owner_id"] == owner["id"]

    ro_res = client.post(
        "/api/users/members",
        json={
            "username": "viewer_ro",
            "email": "ro@example.com",
            "password": "ro-password-1",
            "role": "read_only",
        },
    )
    assert ro_res.status_code == 201, ro_res.text
    ro_id = ro_res.json()["id"]
    assert ro_res.json()["role"] == "read_only"

    # Full member can view and update shared workspace data, but cannot manage members or notifications
    _login(client, "partner_full", "full-password-1")
    debts = client.get("/api/debts").json()
    assert len(debts) == 1
    assert debts[0]["id"] == debt_id

    patch_res = client.patch(f"/api/debts/{debt_id}", json={"balance": 1100.00})
    assert patch_res.status_code == 200, patch_res.text
    assert patch_res.json()["balance"] == 1100.0

    assert client.get("/api/users/members").status_code == 403
    assert client.get("/api/notifications/settings").status_code == 403

    # Read Only member can view & export (without SMTP settings), but cannot mutate financial data
    _login(client, "viewer_ro", "ro-password-1")
    assert len(client.get("/api/debts").json()) == 1
    assert client.post("/api/analytics/payoff-simulation", json={}).status_code == 200

    export_res = client.get("/api/users/export?format=json")
    assert export_res.status_code == 200
    assert export_res.json()["email_notification_settings"] is None
    assert len(export_res.json()["debt_accounts"]) == 1

    assert client.patch(f"/api/debts/{debt_id}", json={"balance": 500.00}).status_code == 403
    assert client.delete(f"/api/debts/{debt_id}").status_code == 403
    assert client.post(
        "/api/assets",
        json={"name": "Checking", "account_type": "checking", "balance": 100.00},
    ).status_code == 403
    assert client.get("/api/users/members").status_code == 403
    assert client.get("/api/notifications/settings").status_code == 403

    # Owner promotes Read Only member to Full and verifies write succeeds
    _login(client, "owner1", "strong-password-1")
    promote_res = client.patch(f"/api/users/members/{ro_id}", json={"role": "full"})
    assert promote_res.status_code == 200
    assert promote_res.json()["role"] == "full"

    _login(client, "viewer_ro", "ro-password-1")
    assert client.patch(f"/api/debts/{debt_id}", json={"balance": 1050.00}).status_code == 200

    # Member deleting own account leaves Owner's workspace data intact
    assert client.delete("/api/users/me").status_code == 200
    _login(client, "owner1", "strong-password-1")
    owner_debts = client.get("/api/debts").json()
    assert len(owner_debts) == 1
    assert owner_debts[0]["balance"] == 1050.0


def test_invite_link_lifecycle_and_revoke(client: TestClient) -> None:
    _register_owner(client)

    invite_res = client.post(
        "/api/users/invites",
        json={
            "email": "invitee@example.com",
            "role": "read_only",
            "expires_in_days": 5,
            "send_email": False,
        },
    )
    assert invite_res.status_code == 201, invite_res.text
    created = invite_res.json()
    raw_token = created["invite_token"]
    assert raw_token
    assert f"#/invite/{raw_token}" in created["invite_url"]
    assert created["status"] == "pending"

    # List endpoint never exposes raw token
    listed = client.get("/api/users/invites").json()
    assert len(listed) == 1
    assert "invite_token" not in listed[0]

    # Public lookup succeeds
    info_res = client.get(f"/api/auth/invites/{raw_token}")
    assert info_res.status_code == 200
    assert info_res.json()["email"] == "invitee@example.com"
    assert info_res.json()["role"] == "read_only"
    assert info_res.json()["workspace_owner_username"] == "owner1"

    # Accept invite creates member account with invited role and signs them in
    accept_res = client.post(
        f"/api/auth/invites/{raw_token}/accept",
        json={"username": "invited_member", "password": "invite-password-1"},
    )
    assert accept_res.status_code == 201, accept_res.text
    assert accept_res.json()["role"] == "read_only"
    assert accept_res.json()["email"] == "invitee@example.com"

    # Re-using accepted invite returns 410 Gone
    assert client.get(f"/api/auth/invites/{raw_token}").status_code == 410

    # Revoking a new pending invite blocks acceptance
    _login(client, "owner1", "strong-password-1")
    invite2 = client.post(
        "/api/users/invites",
        json={"email": "revoked@example.com", "role": "full", "send_email": False},
    ).json()
    assert client.delete(f"/api/users/invites/{invite2['id']}").status_code == 200
    assert client.get(f"/api/auth/invites/{invite2['invite_token']}").status_code == 410
