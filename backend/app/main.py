import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse
from pydantic.json_schema import models_json_schema
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import check_db_connection, get_db, init_db
from app.routers.analytics import router as analytics_router
from app.routers.assets import router as assets_router
from app.routers.auth import router as auth_router
from app.routers.cashflows import router as cashflows_router
from app.routers.debts import router as debts_router
from app.routers.notifications import router as notifications_router
from app.routers.users import router as users_router
from app.schemas import CANONICAL_OPENAPI_SCHEMAS, HealthResponse
from app.services.notification_service import email_notification_scheduler_loop

RESERVED_BACKEND_PREFIXES = frozenset({"api", "health", "openapi.json", "docs", "redoc"})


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
    """Initialize SQLite schema idempotently and run the optional email scheduler."""
    init_db()
    settings_provider = application.dependency_overrides.get(get_settings, get_settings)
    active_settings = settings_provider()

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

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next: Any) -> Response:
        """Attach baseline security headers without introducing HTTPS redirect loops."""
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    application.include_router(auth_router)
    application.include_router(users_router)
    application.include_router(debts_router)
    application.include_router(assets_router)
    application.include_router(cashflows_router)
    application.include_router(analytics_router)
    application.include_router(notifications_router)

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
                headers = (
                    {"Cache-Control": "public, max-age=31536000, immutable"}
                    if normalized.startswith("assets/")
                    else {}
                )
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
