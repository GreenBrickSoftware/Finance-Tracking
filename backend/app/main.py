import asyncio
import base64
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
import hashlib
from html.parser import HTMLParser
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse
from pydantic.json_schema import models_json_schema
from sqlalchemy.orm import Session

from app.auth import is_secure_request
from app.config import get_settings, validate_secret_key
from app.database import (
    check_db_connection,
    engine,
    format_safe_database_url,
    get_db,
    get_engine_sqlite_config,
    init_db,
    is_postgresql_engine,
    is_sqlite_engine,
    is_transient_sqlite_error,
    should_serialize_sqlite_writes,
)
from app.routers.analytics import router as analytics_router
from app.routers.api_tokens import router as api_tokens_router
from app.routers.assets import router as assets_router
from app.routers.assistant import router as assistant_router
from app.routers.audit import router as audit_router
from app.routers.auth import router as auth_router
from app.routers.cashflows import router as cashflows_router
from app.routers.debts import router as debts_router
from app.routers.notifications import router as notifications_router
from app.routers.users import router as users_router
from app.routers.workspace import router as workspace_router
from app.schemas import CANONICAL_OPENAPI_SCHEMAS, HealthResponse
from app.services.notification_service import email_notification_scheduler_loop

logger = logging.getLogger(__name__)

RESERVED_BACKEND_PREFIXES = frozenset({"api", "health", "openapi.json", "docs", "redoc"})
_SQLITE_READ_RETRY_DELAYS: tuple[float, ...] = (0.05, 0.15)
_MUTATING_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
_HSTS_HEADER_VALUE = "max-age=31536000; includeSubDomains"
_API_CSP_HEADER_VALUE = "default-src 'none'; frame-ancestors 'none'"
_EXECUTABLE_SCRIPT_TYPES = frozenset({"", "text/javascript", "application/javascript", "module"})


class _InlineScriptHashParser(HTMLParser):
    """Extract SHA-256 CSP hashes for inline executable <script> blocks in index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._in_inline_script = False
        self._chunks: list[str] = []
        self.hashes: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "script":
            return
        attr_map = {k.lower(): v for k, v in attrs}
        if "src" in attr_map:
            return
        script_type = (attr_map.get("type") or "").strip().lower()
        if script_type in _EXECUTABLE_SCRIPT_TYPES:
            self._in_inline_script = True
            self._chunks = []

    def handle_data(self, data: str) -> None:
        if self._in_inline_script:
            self._chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_inline_script:
            body = "".join(self._chunks)
            if body:
                digest = base64.b64encode(
                    hashlib.sha256(body.encode("utf-8")).digest()
                ).decode("ascii")
                token = f"'sha256-{digest}'"
                if token not in self.hashes:
                    self.hashes.append(token)
            self._in_inline_script = False
            self._chunks = []


def _build_spa_csp(index_file: Path) -> str:
    """Build a restrictive Content-Security-Policy compatible with the Vite/React SPA."""
    inline_hashes: list[str] = []
    if index_file.is_file():
        try:
            parser = _InlineScriptHashParser()
            parser.feed(index_file.read_text(encoding="utf-8"))
            parser.close()
            inline_hashes = parser.hashes
        except OSError:
            inline_hashes = []

    script_src = " ".join(["'self'", *inline_hashes])
    return (
        "default-src 'self'; "
        f"script-src {script_src}; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "font-src 'self' data:; "
        "connect-src 'self'; "
        "manifest-src 'self'; "
        "worker-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )


class SqliteResilienceMiddleware:
    """Pure ASGI middleware providing transient SQLite I/O read retries and optional FUSE write serialization."""

    def __init__(
        self,
        app_asgi: Any,
        *,
        enabled_predicate: Callable[[], bool] = is_sqlite_engine,
        serialize_writes_predicate: Callable[[], bool] = should_serialize_sqlite_writes,
        retry_delays: tuple[float, ...] = _SQLITE_READ_RETRY_DELAYS,
    ) -> None:
        self.app = app_asgi
        self._enabled_predicate = enabled_predicate
        self._serialize_writes_predicate = serialize_writes_predicate
        self._retry_delays = retry_delays
        self._write_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
            WeakKeyDictionary()
        )

    def _get_write_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = self._write_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            self._write_locks[loop] = lock
        return lock

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or not self._enabled_predicate():
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "")).upper()
        path = str(scope.get("path", ""))

        if method in ("GET", "HEAD") and (path.startswith("/api/") or path == "/health"):
            max_attempts = len(self._retry_delays) + 1
            for attempt in range(max_attempts):
                response_started = False

                async def send_wrapper(message: dict[str, Any]) -> None:
                    nonlocal response_started
                    if message.get("type") == "http.response.start":
                        response_started = True
                    await send(message)

                try:
                    await self.app(scope, receive, send_wrapper)
                    return
                except Exception as exc:
                    if (
                        not response_started
                        and attempt < len(self._retry_delays)
                        and is_transient_sqlite_error(exc)
                    ):
                        delay = self._retry_delays[attempt]
                        logger.warning(
                            "Transient SQLite error on %s %s (attempt %d/%d): %s; retrying in %.2fs",
                            method,
                            path,
                            attempt + 1,
                            max_attempts,
                            exc,
                            delay,
                        )
                        await asyncio.sleep(delay)
                        continue
                    raise
            return

        if (
            method in _MUTATING_HTTP_METHODS
            and path.startswith("/api/")
            and self._serialize_writes_predicate()
        ):
            async with self._get_write_lock():
                await self.app(scope, receive, send)
            return

        await self.app(scope, receive, send)


def _resolve_static_dir(explicit_dir: Path | str | None, configured_dir: str | None) -> Path:
    if explicit_dir is not None:
        return Path(explicit_dir)
    if configured_dir:
        return Path(configured_dir)
    return Path(__file__).resolve().parent.parent / "static"


def _is_reserved_backend_path(normalized_path: str) -> bool:
    if not normalized_path:
        return False
    first_segment = normalized_path.split("/", 1)[0].lower()
    return first_segment in RESERVED_BACKEND_PREFIXES


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Initialize database schema idempotently and run the optional email scheduler."""
    init_db()
    if is_sqlite_engine(engine):
        sqlite_cfg = get_engine_sqlite_config(engine)
        logger.info(
            "SQLite initialized (path=%s, journal_mode=%s, pool=%s, busy_timeout_ms=%s)",
            sqlite_cfg.get("sqlite_database_path", engine.url.database),
            sqlite_cfg.get("sqlite_journal_mode", "WAL"),
            "NullPool" if sqlite_cfg.get("sqlite_use_null_pool") else type(engine.pool).__name__,
            sqlite_cfg.get("sqlite_busy_timeout_ms", 30000),
        )
    else:
        backend_label = "PostgreSQL" if is_postgresql_engine(engine) else engine.dialect.name
        logger.info(
            "%s initialized (url=%s, pool=%s)",
            backend_label,
            format_safe_database_url(engine),
            type(engine.pool).__name__,
        )
    settings_provider = application.dependency_overrides.get(get_settings, get_settings)
    active_settings = settings_provider()
    validate_secret_key(active_settings)

    scheduler_task: asyncio.Task[None] | None = None
    if active_settings.EMAIL_SCHEDULER_ENABLED:
        scheduler_task = asyncio.create_task(email_notification_scheduler_loop(active_settings))

    try:
        yield
    finally:
        if scheduler_task is not None:
            scheduler_task.cancel()
            with suppress(asyncio.CancelledError):
                await scheduler_task


def create_app(static_dir: Path | str | None = None) -> FastAPI:
    app_settings = get_settings()
    resolved_static_dir = _resolve_static_dir(static_dir, app_settings.STATIC_DIR)

    application = FastAPI(
        title=app_settings.APP_NAME,
        version=app_settings.APP_VERSION,
        description=(
            "Manual-entry Debt & Cashflow Tracker API covering authentication, debt & payment "
            "tracking, Snowball vs. Avalanche payoff analytics, asset accounts, scheduled "
            "cashflows, ledger execution, and 30/60/90-day liquid cashflow forecasting."
        ),
        lifespan=lifespan,
    )

    application.add_middleware(SqliteResilienceMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _origin_matches_request(origin_header: str, request: Request) -> bool:
        parsed_origin = urlsplit(origin_header)
        if not parsed_origin.scheme or not parsed_origin.netloc:
            return False
        norm_origin = f"{parsed_origin.scheme.lower()}://{parsed_origin.netloc.lower()}"
        allowed = {o.rstrip("/").lower() for o in app_settings.cors_origins_list}
        if norm_origin in allowed:
            return True
        req_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()
        if req_host and parsed_origin.netloc.lower() == req_host:
            return True
        return False

    spa_csp_cache: dict[str, Any] = {"mtime_ns": None, "value": None}

    def _get_spa_csp() -> str:
        index_file = resolved_static_dir / "index.html"
        try:
            mtime_ns = index_file.stat().st_mtime_ns
        except OSError:
            mtime_ns = None
        if spa_csp_cache["value"] is None or spa_csp_cache["mtime_ns"] != mtime_ns:
            spa_csp_cache["mtime_ns"] = mtime_ns
            spa_csp_cache["value"] = _build_spa_csp(index_file)
        return str(spa_csp_cache["value"])

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next: Any) -> Response:
        """Attach baseline security headers and enforce Origin/Referer CSRF check on cookie mutations."""
        if (
            request.method.upper() in _MUTATING_HTTP_METHODS
            and request.url.path.startswith("/api/")
            and request.cookies.get(app_settings.COOKIE_NAME)
        ):
            source_origin = request.headers.get("origin")
            if not source_origin:
                ref = request.headers.get("referer")
                if ref:
                    rp = urlsplit(ref)
                    if rp.scheme and rp.netloc:
                        source_origin = f"{rp.scheme}://{rp.netloc}"
            if source_origin and not _origin_matches_request(source_origin, request):
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-origin request rejected"},
                )
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", _PERMISSIONS_POLICY)
        if is_secure_request(request):
            response.headers.setdefault("Strict-Transport-Security", _HSTS_HEADER_VALUE)

        path = request.url.path
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers.setdefault("Content-Security-Policy", _API_CSP_HEADER_VALUE)
        elif path in ("/health", "/openapi.json"):
            response.headers.setdefault("Content-Security-Policy", _API_CSP_HEADER_VALUE)
        elif not (
            path == "/docs"
            or path.startswith("/docs/")
            or path == "/redoc"
            or path.startswith("/redoc/")
        ):
            response.headers.setdefault("Content-Security-Policy", _get_spa_csp())
        return response

    application.include_router(auth_router)
    application.include_router(workspace_router)
    application.include_router(users_router)
    application.include_router(debts_router)
    application.include_router(assets_router)
    application.include_router(cashflows_router)
    application.include_router(analytics_router)
    application.include_router(notifications_router)
    application.include_router(audit_router)
    application.include_router(api_tokens_router)
    application.include_router(assistant_router)

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    def health_check(db: Session = Depends(get_db)) -> HealthResponse:
        """Return service and database connectivity status."""
        try:
            connected = check_db_connection(db)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database unavailable",
            ) from exc

        if not connected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database unavailable",
            )
        return HealthResponse(status="ok", db="connected")

    @application.api_route(
        "/{full_path:path}",
        methods=["GET", "HEAD"],
        include_in_schema=False,
    )
    def serve_spa(full_path: str) -> FileResponse:
        """Serve compiled frontend static assets with SPA fallback to index.html."""
        normalized = full_path.lstrip("/")
        if "\x00" in normalized or _is_reserved_backend_path(normalized):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Not Found",
            )

        static_root = resolved_static_dir.resolve()
        index_file = static_root / "index.html"
        if not static_root.is_dir() or not index_file.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Frontend assets not found",
            )

        if normalized:
            candidate = (static_root / normalized).resolve()
            if not candidate.is_relative_to(static_root):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Not Found",
                )
            if candidate.is_file():
                if normalized.startswith("assets/"):
                    headers = {"Cache-Control": "public, max-age=31536000, immutable"}
                elif normalized == "sw.js":
                    headers = {"Cache-Control": "no-cache"}
                else:
                    headers = {}
                return FileResponse(candidate, headers=headers)
            if normalized == "assets" or normalized.startswith("assets/"):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Asset not found",
                )

        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})

    def custom_openapi() -> dict[str, Any]:
        if application.openapi_schema is not None:
            return application.openapi_schema

        openapi_schema = get_openapi(
            title=application.title,
            version=application.version,
            description=application.description,
            routes=application.routes,
        )

        components = openapi_schema.setdefault("components", {})
        schemas = components.setdefault("schemas", {})

        # Register canonical Milestone 2 & 3 schemas so backend and frontend
        # share one locked OpenAPI contract across parallel milestones.
        _, top_level = models_json_schema(
            list(CANONICAL_OPENAPI_SCHEMAS),
            ref_template="#/components/schemas/{model}",
        )
        for schema_name, schema_def in sorted(top_level.get("$defs", {}).items()):
            schemas.setdefault(schema_name, schema_def)

        application.openapi_schema = openapi_schema
        return application.openapi_schema

    application.openapi = custom_openapi  # type: ignore[method-assign]
    return application


app = create_app()
