# Architecture

## Stack

- **Backend**: Python 3.12+, FastAPI, SQLAlchemy 2.x, Pydantic v2, Uvicorn, SQLite (WAL mode) or external PostgreSQL (`psycopg` v3).
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS v4, Recharts, Lucide React.
- **Containerization**: Single multi-stage Docker container (root `Dockerfile` + `docker-compose.yml`), exposing port `8000` and mounting `./data:/data` for persistent `/data/finance.db` storage.

## Single-Container Build & Serving

1. **Stage 1 (`node:22-slim`)**: Installs frontend dependencies (`npm ci`) and builds the production Vite bundle (`npm run build` -> `dist/`).
2. **Stage 2 (`python:3.12-slim`)**: Installs `backend/requirements.txt`, copies the FastAPI application, and copies the compiled frontend bundle to `/app/static`.
3. **Runtime (`Uvicorn`)**: Starts on `0.0.0.0:8000` with `--proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"`.
4. **SPA Serving & Fallback**: `backend/app/main.py` serves compiled static files from `/app/static` (or `STATIC_DIR`) with immutable cache headers for hashed `/assets/*` files and `Cache-Control: no-cache` on `index.html` fallback routes. Reserved backend routes (`/api/*`, `/health`, `/openapi.json`, `/docs`, `/redoc`) are never shadowed by the SPA fallback.

## Contract-First Workflow

1. The canonical 6-table SQLite schema lives in `backend/app/models.py`.
2. The canonical OpenAPI 3.1 contract lives in `backend/openapi.json` (served live at `GET /openapi.json`), mirrored in `frontend/src/types/api.ts`.

## Codebase Map

- `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `.env.example` — Multi-stage full-stack container build, runtime volume/env wiring, and reverse-proxy defaults.
- `backend/app/config.py` — Environment-driven settings (`DATABASE_URL`, `DATABASE_PATH`, `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`, `DATABASE_POOL_RECYCLE_SECONDS`, `SQLITE_JOURNAL_MODE`, `SQLITE_BUSY_TIMEOUT_MS`, `SECRET_KEY`, `ALLOW_REGISTRATION`, `FORWARDED_ALLOW_IPS`, `STATIC_DIR`, `EMAIL_SCHEDULER_ENABLED`, `EMAIL_SCHEDULER_INTERVAL_MINUTES`, `SMTP_TIMEOUT_SECONDS`, etc.).
- `backend/app/database.py` — Dialect-aware SQLAlchemy engine/session supporting external PostgreSQL (`DATABASE_URL`, `psycopg` v3, `QueuePool` with `pool_pre_ping=True` & `pool_recycle=1800`, credential-masked logging) and embedded SQLite (`DATABASE_PATH`, per-connection `PRAGMA busy_timeout`, `PRAGMA foreign_keys=ON`, `PRAGMA temp_store=MEMORY`, environment-aware journal mode `WAL` on local disks / `DELETE` + `NullPool` on Cloud Run / FUSE), plus dialect-agnostic idempotent `init_db()`.
- `backend/app/models.py` — 9-table ORM schema (including `payoff_plans`, `email_notification_settings`, and `email_notification_logs`).
- `backend/app/schemas/` — Locked Pydantic v2 request/response, analytics, and email notification contracts.
- `backend/app/auth.py` — Argon2id hashing, PyJWT tokens, Cloudflare/reverse-proxy-aware cookies and client IP extraction, login rate limiter, and `get_current_user` dependency.
- `backend/app/routers/` — Auth, users, debts/payments, assets, scheduled cashflows/ledger, analytics, and per-user email notification endpoints under `/api/*`.
- `backend/app/services/` — Deterministic debt payment ledger, Avalanche/Snowball payoff simulation & goal-date solver, Plan-vs-Actual historical analytics, 30/60/90-day cashflow forecasting engines, Fernet SMTP credential encryption, SMTP email delivery, and scheduled notification evaluation.
- `backend/app/main.py` — FastAPI application factory, CORS and security headers middleware, `/health`, custom OpenAPI schema registration, and SPA static serving/fallback.
- `frontend/src/` — React + TypeScript SPA shell, Auth, Dashboard, Debts, Payoff Plan (Simulator & Plan-vs-Actual), Banking & Cashflow Scheduler, and Settings pages.
