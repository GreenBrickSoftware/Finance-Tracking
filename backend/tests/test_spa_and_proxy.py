from collections.abc import Generator
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.auth import reset_all_rate_limiters
from app.config import Settings, get_settings
from app.database import get_db
from app.main import create_app


def _build_spa_client(
    tmp_path: Path,
    test_db_engine: Engine,
    test_settings: Settings,
) -> Generator[TestClient, None, None]:
    static_dir = tmp_path / "static"
    assets_dir = static_dir / "assets"
    assets_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text(
        "<!doctype html><html><body><div id='root'>SPA</div></body></html>",
        encoding="utf-8",
    )
    (assets_dir / "index-abc123.js").write_text(
        "console.log('debt-cashflow-tracker');",
        encoding="utf-8",
    )
    (tmp_path / "outside_secret.txt").write_text("do-not-expose", encoding="utf-8")

    spa_app = create_app(static_dir=static_dir)

    TestingSessionLocal = sessionmaker(
        bind=test_db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    def override_get_settings() -> Settings:
        return test_settings

    reset_all_rate_limiters()
    spa_app.dependency_overrides[get_db] = override_get_db
    spa_app.dependency_overrides[get_settings] = override_get_settings

    try:
        with TestClient(spa_app) as test_client:
            yield test_client
    finally:
        spa_app.dependency_overrides.clear()
        reset_all_rate_limiters()


def test_spa_static_serving_fallback_and_reserved_routes(
    tmp_path: Path,
    test_db_engine: Engine,
    test_settings: Settings,
) -> None:
    gen = _build_spa_client(tmp_path, test_db_engine, test_settings)
    client = next(gen)
    try:
        # Root serves index.html with no-cache and baseline security headers
        root = client.get("/")
        assert root.status_code == 200
        assert "text/html" in root.headers["content-type"]
        assert "SPA" in root.text
        assert root.headers.get("cache-control") == "no-cache"
        assert root.headers.get("x-content-type-options") == "nosniff"
        assert root.headers.get("x-frame-options") == "DENY"

        # HEAD / succeeds cleanly for reverse-proxy/uptime probes
        head_root = client.head("/")
        assert head_root.status_code == 200

        # Hashed Vite assets are served with immutable cache headers
        asset = client.get("/assets/index-abc123.js")
        assert asset.status_code == 200
        assert "debt-cashflow-tracker" in asset.text
        assert "immutable" in asset.headers.get("cache-control", "")

        # Missing assets return 404 rather than HTML fallback
        missing_asset = client.get("/assets/does-not-exist.js")
        assert missing_asset.status_code == 404

        # Client-side SPA routes fall back to index.html
        for spa_route in ("/debts", "/banking", "/settings", "/debts/42/history"):
            resp = client.get(spa_route)
            assert resp.status_code == 200
            assert "text/html" in resp.headers["content-type"]
            assert "SPA" in resp.text

        # Reserved backend routes are NEVER shadowed by the SPA fallback
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "db": "connected"}

        openapi = client.get("/openapi.json")
        assert openapi.status_code == 200
        assert "paths" in openapi.json()
        assert "/{full_path}" not in openapi.json()["paths"]

        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "swagger-ui" in docs.text.lower()

        redoc = client.get("/redoc")
        assert redoc.status_code == 200
        assert "redoc" in redoc.text.lower()

        # Unknown /api/* paths return JSON 404, NOT index.html
        unknown_api = client.get("/api/does-not-exist")
        assert unknown_api.status_code == 404
        assert "application/json" in unknown_api.headers["content-type"]
        assert "SPA" not in unknown_api.text

        # Path traversal never leaks files outside static_dir
        traversal = client.get("/%2e%2e/outside_secret.txt")
        assert "do-not-expose" not in traversal.text
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_cloudflare_and_reverse_proxy_headers_no_redirect_loops(
    client: TestClient,
    test_settings: Settings,
) -> None:
    # Register user behind Cloudflare Tunnel (TLS terminated at Cloudflare, HTTP to origin)
    reg = client.post(
        "/api/auth/register",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-For": "198.51.100.25, 172.18.0.1",
            "CF-Connecting-IP": "203.0.113.10",
            "CF-Visitor": '{"scheme":"https"}',
        },
        json={
            "username": "cf_user",
            "email": "cf@example.com",
            "password": "CloudflarePassword1!",
        },
        follow_redirects=False,
    )
    assert reg.status_code == 201
    set_cookie = reg.headers.get("set-cookie", "")
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    assert "secure" in set_cookie.lower()

    # Logout with X-Forwarded-Proto: https does not redirect and keeps Secure attribute
    logout = client.post(
        "/api/auth/logout",
        headers={"X-Forwarded-Proto": "https"},
        follow_redirects=False,
    )
    assert logout.status_code == 200

    # CF-Visitor alone (when X-Forwarded-Proto is absent) still marks session cookie Secure
    cf_visitor_login = client.post(
        "/api/auth/login",
        headers={
            "CF-Visitor": '{"scheme":"https"}',
            "CF-Connecting-IP": "203.0.113.10",
        },
        json={"username": "cf_user", "password": "CloudflarePassword1!"},
        follow_redirects=False,
    )
    assert cf_visitor_login.status_code == 200
    assert "secure" in cf_visitor_login.headers.get("set-cookie", "").lower()

    # Health check with X-Forwarded-Proto: https never triggers a 3xx redirect loop
    health_https = client.get(
        "/health",
        headers={"X-Forwarded-Proto": "https", "CF-Connecting-IP": "203.0.113.10"},
        follow_redirects=False,
    )
    assert health_https.status_code == 200
    assert health_https.json() == {"status": "ok", "db": "connected"}

    # CF-Connecting-IP isolates rate limiting per real client behind the same tunnel/proxy
    client.post("/api/auth/logout")
    for _ in range(test_settings.LOGIN_RATE_LIMIT_ATTEMPTS):
        fail = client.post(
            "/api/auth/login",
            headers={
                "CF-Connecting-IP": "203.0.113.77",
                "X-Forwarded-For": "10.0.0.5",
            },
            json={"username": "cf_user", "password": "WrongPassword!"},
        )
        assert fail.status_code == 401

    # Attacker IP is blocked (429)
    blocked = client.post(
        "/api/auth/login",
        headers={
            "CF-Connecting-IP": "203.0.113.77",
            "X-Forwarded-For": "10.0.0.5",
        },
        json={"username": "cf_user", "password": "CloudflarePassword1!"},
    )
    assert blocked.status_code == 429

    # Different real client behind the same proxy/tunnel IP succeeds (200)
    other_client = client.post(
        "/api/auth/login",
        headers={
            "CF-Connecting-IP": "203.0.113.88",
            "X-Forwarded-For": "10.0.0.5",
        },
        json={"username": "cf_user", "password": "CloudflarePassword1!"},
    )
    assert other_client.status_code == 200
