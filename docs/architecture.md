# Architecture

## Stack

- **Backend**: Python 3.12+, FastAPI, SQLAlchemy 2.x, Pydantic v2, Uvicorn, SQLite (WAL mode).
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS v4.
- **Containerization**: Docker (`backend/Dockerfile` + `docker-compose.yml`), mounting `/data` for `/data/finance.db`.

## Contract-First Workflow

Milestone 1 locks both:
1. The canonical 6-table SQLite schema in `backend/app/models.py`.
2. The canonical OpenAPI 3.1 contract in `backend/openapi.json` (served live at `GET /openapi.json`), including Milestone 1 endpoints and all canonical Pydantic models for Milestone 2 (backend engines) and Milestone 3 (frontend SPA), mirrored in `frontend/src/types/api.ts`.

## Codebase Map (Milestone 1)

- `backend/app/config.py` — Environment-driven settings (`DATABASE_PATH`, `SECRET_KEY`, `ALLOW_REGISTRATION`, `FORWARDED_ALLOW_IPS`, etc.).
- `backend/app/database.py` — SQLite engine/session with per-connection `PRAGMA journal_mode=WAL` and `PRAGMA foreign_keys=ON`, plus idempotent `init_db()`.
- `backend/app/models.py` — 6-table ORM schema.
- `backend/app/schemas.py` — Locked Pydantic v2 request/response and analytics contracts.
- `backend/app/auth.py` — Argon2id hashing, PyJWT tokens, proxy-aware cookies, login rate limiter, and `get_current_user` dependency.
- `backend/app/routers/auth.py` — `/api/auth/config`, `/api/auth/register`, `/api/auth/login`, `/api/auth/logout`, `/api/auth/me`.
- `backend/app/routers/users.py` — `/api/users/password`, `/api/users/export`, `/api/users/me`.
- `backend/app/main.py` — FastAPI application factory, CORS middleware, `/health`, and custom OpenAPI schema registration.
- `frontend/src/types/api.ts` & `frontend/src/api/client.ts` — Locked frontend TypeScript types and cookie-authenticated HTTP client.
