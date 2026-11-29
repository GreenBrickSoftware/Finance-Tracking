from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from pydantic.json_schema import models_json_schema
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import check_db_connection, get_db, init_db
from app.routers.analytics import router as analytics_router
from app.routers.assets import router as assets_router
from app.routers.auth import router as auth_router
from app.routers.cashflows import router as cashflows_router
from app.routers.debts import router as debts_router
from app.routers.users import router as users_router
from app.schemas import CANONICAL_OPENAPI_SCHEMAS, HealthResponse


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize SQLite schema idempotently on application startup."""
    init_db()
    yield


def create_app() -> FastAPI:
    app_settings = get_settings()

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

    application.include_router(auth_router)
    application.include_router(users_router)
    application.include_router(debts_router)
    application.include_router(assets_router)
    application.include_router(cashflows_router)
    application.include_router(analytics_router)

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
