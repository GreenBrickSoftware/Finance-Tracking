#!/usr/bin/env python3
"""Reproducible end-to-end container smoke test & SQLite persistence verifier.

Verifies against a live Debt & Cashflow Tracker container:
1. GET /health returns HTTP 200 with {"status": "ok", "db": "connected"} (with & without X-Forwarded-Proto: https).
2. Zero 3xx redirect loops across /, /debts, /health, /openapi.json, and /api/*.
3. Registration & login behind X-Forwarded-Proto: https emit HttpOnly, SameSite=lax, Secure session cookies.
4. End-to-end CRUD for user, debt account, debt payment, asset account, scheduled cashflow, and analytics.
5. Optional container restart persistence verification (`--with-restart`) proving SQLite data in
   ./data/finance.db (WAL mode) survives `docker compose down && docker compose up -d`.

Usage:
    python backend/tests/smoke_container.py --base-url http://127.0.0.1:8000
    python backend/tests/smoke_container.py --base-url http://127.0.0.1:8000 --with-restart
"""

from __future__ import annotations

import argparse
from http.cookies import SimpleCookie
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
import urllib.request


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Fail immediately on any 3xx redirect to guarantee zero reverse-proxy redirect loops."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise AssertionError(f"Unexpected HTTP {code} redirect from {req.full_url} to {newurl}")


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _request(
    base_url: str,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    cookie_header: str | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], str]:
    url = f"{base_url.rstrip('/')}{path}"
    req_headers: dict[str, str] = {"Accept": "application/json, text/html"}
    if headers:
        req_headers.update(headers)
    if cookie_header:
        req_headers["Cookie"] = cookie_header

    data: bytes | None = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            status_code = resp.status
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            # Preserve multi-header Set-Cookie entries if present
            set_cookies = resp.headers.get_all("Set-Cookie") or []
            if set_cookies:
                resp_headers["set-cookie"] = "\n".join(set_cookies)
            body = resp.read().decode("utf-8", errors="replace")
            return status_code, resp_headers, body
    except HTTPError as exc:
        resp_headers = {k.lower(): v for k, v in exc.headers.items()}
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, resp_headers, body


def wait_for_health(base_url: str, timeout_seconds: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_err: str = ""
    while time.monotonic() < deadline:
        try:
            code, _, body = _request(base_url, "GET", "/health", timeout=3.0)
            if code == 200 and json.loads(body) == {"status": "ok", "db": "connected"}:
                return
            last_err = f"HTTP {code}: {body}"
        except (URLError, OSError, json.JSONDecodeError) as exc:
            last_err = str(exc)
        time.sleep(1.0)
    raise RuntimeError(f"Container did not become healthy within {timeout_seconds}s: {last_err}")


def _extract_cookie(set_cookie_header: str, cookie_name: str = "finance_session") -> str:
    cookie = SimpleCookie()
    for line in set_cookie_header.splitlines():
        cookie.load(line)
    if cookie_name not in cookie:
        raise AssertionError(f"Missing cookie '{cookie_name}' in Set-Cookie: {set_cookie_header!r}")
    return f"{cookie_name}={cookie[cookie_name].value}"


def _assert_secure_cookie_flags(set_cookie_header: str, cookie_name: str = "finance_session") -> None:
    lower = set_cookie_header.lower()
    assert f"{cookie_name.lower()}=" in lower, f"Missing {cookie_name} in {set_cookie_header!r}"
    assert "httponly" in lower, f"Missing HttpOnly flag in {set_cookie_header!r}"
    assert "samesite=lax" in lower, f"Missing SameSite=Lax flag in {set_cookie_header!r}"
    assert "secure" in lower, f"Missing Secure flag under X-Forwarded-Proto: https in {set_cookie_header!r}"


def run_seed_and_smoke(base_url: str, username: str, email: str, password: str) -> dict[str, Any]:
    https_proxy_headers = {
        "X-Forwarded-Proto": "https",
        "X-Forwarded-For": "198.51.100.42, 172.18.0.1",
        "CF-Connecting-IP": "203.0.113.42",
        "CF-Visitor": '{"scheme":"https"}',
    }

    # 1. Health check (plain + HTTPS proxy header, zero redirects)
    code, headers, body = _request(base_url, "GET", "/health")
    assert code == 200, f"Expected 200 on /health, got {code}: {body}"
    assert json.loads(body) == {"status": "ok", "db": "connected"}
    assert headers.get("x-content-type-options") == "nosniff"
    assert headers.get("x-frame-options") == "DENY"

    code, _, body = _request(base_url, "GET", "/health", headers=https_proxy_headers)
    assert code == 200, f"Expected 200 on proxied /health, got {code}: {body}"
    assert json.loads(body) == {"status": "ok", "db": "connected"}

    # 2. SPA routes & OpenAPI contract (zero redirects)
    for spa_path in ("/", "/debts", "/banking", "/settings"):
        code, headers, body = _request(base_url, "GET", spa_path, headers=https_proxy_headers)
        assert code == 200, f"Expected 200 on SPA {spa_path}, got {code}"
        assert "text/html" in headers.get("content-type", ""), f"Expected HTML on {spa_path}"
        assert "<div id=\"root\">" in body or "<!doctype html>" in body.lower()

    code, _, body = _request(base_url, "GET", "/openapi.json", headers=https_proxy_headers)
    assert code == 200, f"Expected 200 on /openapi.json, got {code}"
    assert "paths" in json.loads(body)

    # 3. Register behind X-Forwarded-Proto: https -> Secure, HttpOnly, SameSite=Lax cookie
    code, headers, body = _request(
        base_url,
        "POST",
        "/api/auth/register",
        headers=https_proxy_headers,
        json_body={"username": username, "email": email, "password": password},
    )
    assert code == 201, f"Expected 201 on register, got {code}: {body}"
    user = json.loads(body)
    set_cookie = headers.get("set-cookie", "")
    _assert_secure_cookie_flags(set_cookie)
    cookie_header = _extract_cookie(set_cookie)

    # 4. Verify /api/auth/me with forwarded cookie + HTTPS proxy header
    code, _, body = _request(
        base_url,
        "GET",
        "/api/auth/me",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
    )
    assert code == 200, f"Expected 200 on /api/auth/me, got {code}: {body}"
    assert json.loads(body)["username"] == username

    # 5. Create Debt Account
    code, _, body = _request(
        base_url,
        "POST",
        "/api/debts",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
        json_body={
            "name": "Smoke Sapphire Visa",
            "category": "credit_card",
            "balance": 2500.00,
            "apr": 21.99,
            "min_payment": 75.00,
            "due_day": 15,
            "credit_limit": 10000.00,
        },
    )
    assert code == 201, f"Expected 201 creating debt, got {code}: {body}"
    debt = json.loads(body)

    # 6. Log Debt Payment ($350.25 -> balance becomes $2,149.75)
    code, _, body = _request(
        base_url,
        "POST",
        f"/api/debts/{debt['id']}/payments",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
        json_body={
            "amount": 350.25,
            "payment_date": "2026-11-29",
            "note": "Smoke test initial payment",
        },
    )
    assert code == 201, f"Expected 201 logging payment, got {code}: {body}"
    payment = json.loads(body)

    code, _, body = _request(
        base_url,
        "GET",
        f"/api/debts/{debt['id']}",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
    )
    assert code == 200
    debt_updated = json.loads(body)
    assert debt_updated["balance"] == 2149.75, f"Unexpected post-payment balance: {debt_updated}"

    # 7. Create Asset Account
    code, _, body = _request(
        base_url,
        "POST",
        "/api/assets",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
        json_body={
            "name": "Smoke Primary Checking",
            "account_type": "checking",
            "balance": 4500.00,
        },
    )
    assert code == 201, f"Expected 201 creating asset, got {code}: {body}"
    asset = json.loads(body)

    # 8. Create Scheduled Cashflow linked to the debt
    code, _, body = _request(
        base_url,
        "POST",
        "/api/cashflows",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
        json_body={
            "asset_account_id": asset["id"],
            "linked_debt_id": debt["id"],
            "title": "Smoke Visa Autopay",
            "flow_type": "debit",
            "amount": 150.00,
            "frequency": "monthly",
            "next_date": "2026-12-15",
        },
    )
    assert code == 201, f"Expected 201 creating scheduled cashflow, got {code}: {body}"
    cashflow = json.loads(body)

    # 9. Verify Analytics Endpoints
    code, _, body = _request(
        base_url,
        "GET",
        "/api/analytics/dashboard",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
    )
    assert code == 200, f"Expected 200 on /api/analytics/dashboard, got {code}: {body}"
    dash = json.loads(body)
    assert dash["total_debt"] == 2149.75
    assert dash["liquid_assets"] == 4500.00
    assert dash["net_worth"] == 2350.25

    code, _, body = _request(
        base_url,
        "POST",
        "/api/analytics/payoff-simulation",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
        json_body={"extra_monthly_payment": 100.00, "start_date": "2026-12-01"},
    )
    assert code == 200, f"Expected 200 on payoff-simulation, got {code}: {body}"
    sim = json.loads(body)
    assert sim["avalanche"]["months_to_debt_free"] > 0

    code, _, body = _request(
        base_url,
        "GET",
        "/api/analytics/cashflow-forecast?days=90&start_date=2026-12-01",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
    )
    assert code == 200, f"Expected 200 on cashflow-forecast, got {code}: {body}"
    fc = json.loads(body)
    assert len(fc["points"]) == 91

    return {
        "user_id": user["id"],
        "debt_id": debt["id"],
        "payment_id": payment["id"],
        "asset_id": asset["id"],
        "cashflow_id": cashflow["id"],
    }


def verify_persisted_state(
    base_url: str,
    username: str,
    password: str,
    seeded: dict[str, Any],
    db_path: Path | None = None,
) -> None:
    https_proxy_headers = {
        "X-Forwarded-Proto": "https",
        "CF-Connecting-IP": "203.0.113.42",
    }

    # Login fresh after restart and verify Secure cookie flag again
    code, headers, body = _request(
        base_url,
        "POST",
        "/api/auth/login",
        headers=https_proxy_headers,
        json_body={"username": username, "password": password},
    )
    assert code == 200, f"Expected 200 on post-restart login, got {code}: {body}"
    set_cookie = headers.get("set-cookie", "")
    _assert_secure_cookie_flags(set_cookie)
    cookie_header = _extract_cookie(set_cookie)
    assert json.loads(body)["id"] == seeded["user_id"]

    # Verify debt + balance persisted
    code, _, body = _request(
        base_url,
        "GET",
        f"/api/debts/{seeded['debt_id']}",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
    )
    assert code == 200, f"Expected persisted debt, got {code}: {body}"
    debt = json.loads(body)
    assert debt["name"] == "Smoke Sapphire Visa"
    assert debt["balance"] == 2149.75

    # Verify debt payment persisted
    code, _, body = _request(
        base_url,
        "GET",
        f"/api/debts/{seeded['debt_id']}/payments",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
    )
    assert code == 200
    payments = json.loads(body)
    assert len(payments) == 1
    assert payments[0]["id"] == seeded["payment_id"]
    assert payments[0]["amount"] == 350.25

    # Verify asset persisted
    code, _, body = _request(
        base_url,
        "GET",
        f"/api/assets/{seeded['asset_id']}",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
    )
    assert code == 200
    asset = json.loads(body)
    assert asset["name"] == "Smoke Primary Checking"
    assert asset["balance"] == 4500.00

    # Verify scheduled cashflow persisted
    code, _, body = _request(
        base_url,
        "GET",
        f"/api/cashflows/{seeded['cashflow_id']}",
        headers=https_proxy_headers,
        cookie_header=cookie_header,
    )
    assert code == 200
    cf = json.loads(body)
    assert cf["title"] == "Smoke Visa Autopay"
    assert cf["linked_debt_id"] == seeded["debt_id"]

    # Optional direct host SQLite inspection (WAL journal mode + row counts)
    if db_path is not None and db_path.exists():
        conn = sqlite3.connect(str(db_path))
        try:
            journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            assert str(journal_mode).lower() == "wal", f"Expected WAL mode, got {journal_mode}"
            counts = {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("users", "debt_accounts", "debt_payments", "asset_accounts", "scheduled_cashflows")
            }
            for table, count in counts.items():
                assert count >= 1, f"Expected >= 1 row in {table}, found {count}"
            print(f"[SQLite] Verified {db_path} (journal_mode={journal_mode}, row_counts={counts})")
        finally:
            conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Live container smoke & SQLite persistence verifier")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Container base URL")
    parser.add_argument("--username", default="smoke_qa_user", help="Smoke test username")
    parser.add_argument("--email", default="smoke_qa@example.com", help="Smoke test email")
    parser.add_argument("--password", default="SmokeTestPass123!", help="Smoke test password")
    parser.add_argument(
        "--phase",
        choices=("all", "seed", "verify"),
        default="all",
        help="Execution phase: 'all' (default), 'seed' (create records), or 'verify' (post-restart check)",
    )
    parser.add_argument(
        "--state-file",
        default=None,
        help="Optional JSON file to save/load seeded record IDs between 'seed' and 'verify' phases",
    )
    parser.add_argument(
        "--with-restart",
        action="store_true",
        help="Run `docker compose down && docker compose up -d` and verify SQLite persistence",
    )
    parser.add_argument(
        "--db-path",
        default="data/finance.db",
        help="Host path to mounted SQLite database for WAL & row-count check",
    )
    args = parser.parse_args()

    print(f"[1/4] Waiting for container health at {args.base_url}/health ...")
    wait_for_health(args.base_url)
    print("[1/4] Health OK: {'status': 'ok', 'db': 'connected'}")

    seeded: dict[str, Any]
    if args.phase in ("all", "seed"):
        print("[2/4] Running proxied HTTPS (X-Forwarded-Proto: https) auth, SPA, CRUD & analytics smoke tests ...")
        seeded = run_seed_and_smoke(args.base_url, args.username, args.email, args.password)
        print(f"[2/4] Smoke & CRUD OK: {seeded}")
        if args.state_file:
            Path(args.state_file).write_text(json.dumps(seeded), encoding="utf-8")
        if args.phase == "seed":
            return 0
    else:
        if not args.state_file:
            raise ValueError("--state-file is required when --phase verify is used")
        seeded = json.loads(Path(args.state_file).read_text(encoding="utf-8"))

    if args.phase == "verify" or args.with_restart:
        if args.with_restart and args.phase == "all":
            print("[3/4] Restarting container (`docker compose down && docker compose up -d`) ...")
            subprocess.run(["docker", "compose", "down"], check=True)
            subprocess.run(["docker", "compose", "up", "-d"], check=True)
            wait_for_health(args.base_url)
            print("[3/4] Container restarted & healthy.")

        print("[4/4] Verifying SQLite persistence after container restart ...")
        verify_persisted_state(
            args.base_url,
            args.username,
            args.password,
            seeded,
            db_path=Path(args.db_path),
        )
        print("[4/4] Persistence verification PASSED!")
    else:
        print("[3/4] Skipping restart persistence check (pass --with-restart or run --phase verify).")

    return 0


if __name__ == "__main__":
    sys.exit(main())
