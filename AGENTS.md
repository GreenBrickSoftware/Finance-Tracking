# Debt & Cashflow Tracker — Agent Instructions

This repository contains the source code for the **GreenBrickSoftware Debt & Cashflow Tracker** (`Finance-Tracking`).

All AI coding agents must follow these instructions without exception.

---

# Scope Guardrail (STRICT)

This application is **strictly manual entry** for debt balances, debt payments, asset account balances, and recurring/one-time cashflow schedules.

**Explicitly Out of Scope (Do NOT add):**
- Third-party bank-syncing / aggregation APIs (Plaid, Yodlee, Finicity, MX, etc.)
- Receipt OCR or document scanning
- Granular transaction/spending categorization

---

# Architecture & Tech Stack

- **Backend:** Python 3.12+, FastAPI, SQLAlchemy 2.x, Pydantic v2, Uvicorn (`backend/`)
- **Database:** SQLite with `PRAGMA journal_mode=WAL;` and `PRAGMA foreign_keys=ON;` enforced on every connection (`DATABASE_PATH` default `/data/finance.db`)
- **Frontend:** React + TypeScript + Vite + Tailwind CSS (`frontend/`)
- **Runtime / Deployment:** Single Docker container exposing port `8000`, mounting `/data` for SQLite persistence, and running Uvicorn with `--proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"` for reverse-proxy / TLS termination compatibility.

---

# Source of Truth & Contract-First Rules

Order of authority:
1. Linear Milestone / Ticket Acceptance Criteria & Owner Decisions
2. Documentation under `/docs` (and `MASTER_PROJECT_SPECS.md` where aligned with active milestones)
3. Locked OpenAPI Specification (`backend/openapi.json` and live `GET /openapi.json`)
4. Canonical SQLite Schema (`backend/app/models.py`) and Pydantic Contracts (`backend/app/schemas.py`)
5. Frontend TypeScript Contracts (`frontend/src/types/api.ts`)
6. Implementation code

**Contract-First Rule:**
- Keep `backend/openapi.json` strictly in sync with the live FastAPI `GET /openapi.json` schema (`python backend/scripts/export_openapi.py`).
- Keep `frontend/src/types/api.ts` aligned with `backend/openapi.json`.
- Update affected `/docs/*.md` files in the same change whenever behavior, schema, or API endpoints change.

---

# Database Rules (SQLite WAL)

- Canonical 6-table schema (`users`, `debt_accounts`, `debt_payments`, `asset_accounts`, `scheduled_cashflows`, `cashflow_ledger`) defined in `backend/app/models.py`.
- Every SQLite connection must execute `PRAGMA journal_mode=WAL;` and `PRAGMA foreign_keys=ON;`.
- Monetary amounts use `NUMERIC(12, 2)` (`Decimal` in Python); APRs use `NUMERIC(6, 3)` (`Decimal` in Python).
- All user-owned tables enforce `user_id` foreign keys with `ON DELETE CASCADE` so account deletion (`DELETE /api/users/me`) cleanly removes all owned data without affecting other users.
- Schema initialization (`init_db()`) must remain idempotent.

---

# API & Business Logic Rules

- Health endpoint: `GET /health` returning `{"status": "ok", "db": "connected"}` with HTTP `200`.
- Application API endpoints live under `/api/...` (e.g., `/api/auth/*`, `/api/users/*`, `/api/debts/*`, `/api/assets/*`, `/api/cashflows/*`, `/api/analytics/*`).
- Keep financial calculations, payoff simulations (Avalanche / Snowball), and cashflow forecasting deterministic and placed in backend domain/service modules—not in React components or thin route handlers.

---

# Security & Tenant Isolation

- **Passwords:** Hash with Argon2id (`argon2-cffi`). Never store or return plaintext passwords or hashes.
- **Sessions:** Signed JWT stored in an HTTP-only cookie (`HttpOnly`, `SameSite=Lax`, `Secure` when `X-Forwarded-Proto: https` or HTTPS).
- **Registration Gate:** Respect `ALLOW_REGISTRATION`; return `403 Forbidden` with zero DB side effects when disabled.
- **Strict Isolation:** Every authenticated endpoint must depend on `get_current_user` and scope every read, write, export, and delete strictly to `user_id == current_user.id`.
- **Never:** Commit secrets, disable authentication/validation, or bypass rate limiting.

---

# Testing & Verification Rules

Required for all new or changed functionality:
- **Backend tests (`pytest` via Docker Python 3.12):**
  - Unit tests for domain math / engines and validation rules.
  - Integration tests against real file-backed SQLite databases verifying WAL mode, foreign-key cascades, and multi-user tenant isolation.
  - Contract parity test verifying committed `backend/openapi.json` matches live `GET /openapi.json`.
  - Refusal/negative tests verifying rejected actions produce zero unintended DB side effects.
- **Frontend verification:** `npm run build` (`tsc -b && vite build`) must pass with zero TypeScript or Vite errors.
- **Docker Runtime Verification:** Boot the container on port `8000` and verify `GET /health`, `GET /openapi.json`, and SQLite WAL persistence under `/data`.

---

# Git & Continuous Improvement Workflow

- Commit as `GreenBrickSoftware` and integrate milestone work onto `dev` (consolidated PR `dev` -> `main`).
- Propagate every accepted decision across affected docs, schemas, and tests in the same pass before handing off.
- When unsure about an ambiguous product or architectural requirement, do not guess silently—document the assumption or ask the coordinator/owner.
