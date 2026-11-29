# Architecture

## Stack

- **Backend**: Python 3.12+, FastAPI, SQLAlchemy 2.x, Pydantic v2, Uvicorn, SQLite (WAL mode).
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
- `backend/app/config.py` — Environment-driven settings (`DATABASE_PATH`, `SECRET_KEY`, `ALLOW_REGISTRATION`, `FORWARDED_ALLOW_IPS`, `STATIC_DIR`, etc.).
- `backend/app/database.py` — SQLite engine/session with per-connection `PRAGMA journal_mode=WAL` and `PRAGMA foreign_keys=ON`, plus idempotent `init_db()`.
- `backend/app/models.py` — 7-table ORM schema (including `payoff_plans` for persistent active payoff plans).
- `backend/app/schemas/` — Locked Pydantic v2 request/response and analytics contracts.
- `backend/app/auth.py` — Argon2id hashing, PyJWT tokens, Cloudflare/reverse-proxy-aware cookies and client IP extraction, login rate limiter, and `get_current_user` dependency.
- `backend/app/routers/` — Auth, users, debts/payments, assets, scheduled cashflows/ledger, and analytics endpoints under `/api/*`.
- `backend/app/services/` — Deterministic debt payment ledger, Avalanche/Snowball payoff simulation & goal-date solver, Plan-vs-Actual historical analytics, and 30/60/90-day cashflow forecasting engines.
- `backend/app/main.py` — FastAPI application factory, CORS and security headers middleware, `/health`, custom OpenAPI schema registration, and SPA static serving/fallback.
- `frontend/src/` — React + TypeScript SPA shell, Auth, Dashboard, Debts, Payoff Plan (Simulator & Plan-vs-Actual), Banking & Cashflow Scheduler, and Settings pages.
