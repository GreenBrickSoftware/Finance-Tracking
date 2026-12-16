# Debt & Cashflow Tracker (`Finance-Tracking`)

> [!NOTE]
> **AI Assistance Disclosure:** Portions of this project—including boilerplate generation, debugging, and documentation—were developed with the assistance of AI tools. All code has been reviewed, tested, and validated by a human maintainer.

A self-hosted, privacy-first personal finance web application for tracking debt balances, payments, asset accounts, net worth, payoff plans, and scheduled cashflow forecasts—built with **FastAPI**, **SQLite (WAL)** or external **PostgreSQL**, and **React + TypeScript** in a single Docker container.

## Privacy Model (Manual Entry Only)

`Finance-Tracking` is strictly **manual entry** by design:

- **No third-party bank-syncing APIs** (no Plaid, Yodlee, Finicity, or MX integrations).
- **No receipt OCR** or external document-scanning services.
- **No granular transaction/spending categorization.**
- All data stays on your own infrastructure (a local SQLite file by default, or your own external PostgreSQL database) with full per-user isolation and one-click JSON/CSV export.

## Features

- **Dashboard & Net Worth Tracking**: View consolidated totals for Liquid Cash (checking & savings), Investments (`401k`, `ira`, `roth_ira`, `brokerage`), Property & Real Estate (`primary_home`, `rental_property`, `real_estate`), Total Debt (including mortgages), and Total Net Worth, alongside an upcoming obligations feed with quick-post and quick-payment actions.
- **30 / 60 / 90-Day Cashflow Forecast**: Deterministic daily balance projection across all liquid accounts or filtered to a single checking/savings account, highlighting projected low points and scheduled inflows/outflows.
- **Debt Management, Interest Accrual & Principal/Interest Tracking**: Track credit cards (including utilization against credit limits), personal loans, auto loans, student loans, lines of credit, and mortgages—with optional last-4 card/account digits (`•••• 1234`), account notes, and original loan balance + principal payoff progress for mortgages. Logging or editing a payment on **any** debt supports an optional **Principal / Interest** breakdown (plus **Escrow** for mortgages) with a 1-click **Estimate from APR** helper—where only **Principal** reduces the debt balance while the full total is recorded in payment history and debited from linked bank accounts. Each debt account also supports logging balance-increasing **Interest Charges**, **Fees**, and **Balance Adjustments**, plus a 1-click **Reconcile Statement Balance** workflow.
- **Goal-Date Debt Payoff Planner & Plan-vs-Actual Analytics**: Dedicated **Payoff Plan** workspace comparing **Avalanche** (highest APR first) vs. **Snowball** (lowest balance first) payoff strategies, solving for the monthly payment required to hit a target debt-free date, saving an active plan snapshot, and comparing actual payment progress against the saved plan over time.
- **Banking & Split Cashflow Scheduling**: Manage checking, savings, investment, and property accounts (with optional last-4 digits and account notes shown across account cards and selectors) alongside a split schedule manager separating **Deposits / Expenses** (income & bills) from **Transfers** (account-to-account transfers and transfers directly toward debt/mortgage accounts) across `one_time`, `weekly`, `bi_weekly`, `semi_monthly`, `monthly`, `quarterly`, and `annually` schedules.
- **Confirm-Before-Post Modal & Ledger Lifecycle**: Review and adjust the title, amount, Principal/Interest (and mortgage Escrow) breakdown with 1-click APR estimation for any debt-linked transfer/debit, posted date, or source/destination accounts in a confirmation modal before posting a scheduled transaction (automatically advancing its next scheduled date). Recorded ledger entries support **Edit**, **Reverse** (audit-safe offsetting entry), and **Delete**, with automatic asset balance and linked debt payment reconciliation.
- **Per-Account Email Notifications & SMTP Relay**: Configure an isolated SMTP relay (`STARTTLS`, `SSL/TLS`, or unencrypted local relay) per user account with Fernet-encrypted credentials at rest. Receive deduplicated email digests for upcoming scheduled cashflows & debt due dates (configurable 1/3/7-day horizons), projected low-balance warnings (configurable 7/14/21/30-day horizons and dollar threshold), and missed/overdue recorded items—complete with test-email delivery, dry-run preview, and delivery history logs in **Settings**.
- **Security & Account Controls**: Multi-user support with strict per-user tenant isolation, Argon2id password hashing, signed HTTP-only JWT session cookies, configurable registration gating (`ALLOW_REGISTRATION`), sliding-window login rate limiting, password rotation, JSON/CSV export, atomic JSON backup restore with dry-run preview, and cascading account deletion.

## Quick Start (Docker Compose)

### Prerequisites

- [Docker](https://docs.docker.com/get-docker/)
- Docker Compose v2 (`docker compose`)

### Installation

1. **Clone the repository**

   ```bash
   git clone https://github.com/GreenBrickSoftware/Finance-Tracking.git
   cd Finance-Tracking
   ```

2. **Create your `.env` file**

   ```bash
   cp .env.example .env
   ```

   Open `.env` and set a strong random `SECRET_KEY` before starting in production:

   ```bash
   openssl rand -hex 32
   ```

   Key environment variables:

   | Variable | Default | Description |
   | --- | --- | --- |
   | `SECRET_KEY` | *(required in prod)* | Secret key used to sign HS256 JWT session cookies. Generate a 32+ byte random hex string. |
   | `APP_PORT` | `8000` | Host port mapped to container port `8000`. |
   | `ALLOW_REGISTRATION` | `true` | Controls whether new user signups are allowed. Set to `false` after creating your initial account(s); `POST /api/auth/register` returns `403 Forbidden` when disabled. |
   | `DATABASE_URL` | *(unset)* | Optional external PostgreSQL connection URL (e.g., `postgresql://finance:password@postgres:5432/finance_tracking`). Takes precedence over `DATABASE_PATH`. Leave unset or blank to use SQLite. |
   | `DATABASE_PATH` | `/data/finance.db` | SQLite database path inside the container (persisted on the host via `./data:/data`; ignored when `DATABASE_URL` points to PostgreSQL). |
   | `SQLITE_JOURNAL_MODE` | *(auto)* | Optional override (`WAL`, `DELETE`, `TRUNCATE`, `PERSIST`, `MEMORY`, `OFF`). Defaults to `WAL` on local filesystems and `DELETE` on Cloud Run / FUSE mounts (e.g., GCS FUSE). |
   | `SQLITE_BUSY_TIMEOUT_MS` | `30000` | SQLite busy-wait timeout in milliseconds. |
   | `FORWARDED_ALLOW_IPS` | `*` | Proxy IPs/CIDRs trusted by Uvicorn `--proxy-headers`. Keep `*` behind Cloudflare Tunnel or dynamic Docker proxy networks, or restrict to specific proxy CIDRs (e.g. `127.0.0.1,172.16.0.0/12`). |
   | `ACCESS_TOKEN_EXPIRE_MINUTES` | `10080` | Session cookie lifetime in minutes (default: 7 days). |
   | `COOKIE_NAME` | `finance_session` | Name of the HTTP-only session cookie. |
   | `LOGIN_RATE_LIMIT_ATTEMPTS` | `10` | Maximum failed/attempted logins per IP per rate-limit window. |
   | `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding window duration (seconds) for login brute-force protection. |
   | `EMAIL_SCHEDULER_ENABLED` | `true` | Enables the background asyncio scheduler that evaluates per-user SMTP alert rules. |
   | `EMAIL_SCHEDULER_INTERVAL_MINUTES` | `60` | Interval (in minutes) between background email notification evaluation passes. |
   | `SMTP_TIMEOUT_SECONDS` | `15` | Socket timeout (in seconds) enforced on outbound SMTP relay connections. |

3. **Build and start the container**

   ```bash
   docker compose up -d --build
   ```

4. **Access the app and verify health**

   - Web UI: [http://localhost:8000](http://localhost:8000)
   - Health check: `GET http://localhost:8000/health` returns HTTP `200` with `{"status":"ok","db":"connected"}`
   - OpenAPI docs: [http://localhost:8000/docs](http://localhost:8000/docs) (`/openapi.json` for raw schema)

   > [!TIP]
   > For a personal/private instance, create your account first and then set `ALLOW_REGISTRATION=false` in `.env` and run `docker compose up -d` to close public registration.

### Updating

Pull the latest changes and rebuild the container—your SQLite data in `./data` is preserved and idempotent schema migrations run automatically on startup:

```bash
git pull && docker compose up -d --build
```

## Dockhand / Production Docker Compose

For production or homelab deployments using prebuilt images (such as [Dockhand](https://dockhand.pro/) Git Stacks), use [`docker-compose.prod.yml`](docker-compose.prod.yml) instead of building locally:

1. **Create a Git Stack in Dockhand** pointing at this repository:
   - **Repository URL:** `https://github.com/GreenBrickSoftware/Finance-Tracking`
   - **Branch:** `main`
   - **Compose file:** `docker-compose.prod.yml`
2. **Configure stack environment variables:**
   - **Required:** `SECRET_KEY` — generate a random 32+ byte secret with `openssl rand -hex 32`. `docker-compose.prod.yml` intentionally refuses to start if `SECRET_KEY` is unset so production instances never boot with a placeholder key.
   - **Recommended after initial setup:** set `ALLOW_REGISTRATION=false` once your initial account(s) are created, and optionally override `APP_PORT` or `FORWARDED_ALLOW_IPS` as needed.
3. **Persistence:** By default, `docker-compose.prod.yml` mounts the named Docker volume `finance_tracking_data` at `/data` (`/data/finance.db`), keeping your SQLite database intact across container updates and Dockhand stack recreations. If you configure `DATABASE_URL` for an external PostgreSQL database, `/data` persistence is optional and no SQLite file is created.
4. **Release images & GHCR visibility:** Pushing a semver release tag (`v*.*.*`) automatically builds and publishes a `linux/amd64` image to `ghcr.io/greenbricksoftware/finance-tracking` (tagged with the version, `major.minor`, and `latest` for non-prerelease tags; manual `workflow_dispatch` runs are also supported). On first publish, ensure the `finance-tracking` package visibility in GitHub Packages is set to **Public** so Dockhand can pull `:latest` without registry authentication.

### Using an External PostgreSQL Database (Docker / Dockhand)

To store data in an existing PostgreSQL container (for example, `postgres:16-alpine`) instead of embedded SQLite:

1. **Create a dedicated database and user** in your PostgreSQL instance:

   ```sql
   CREATE USER finance WITH PASSWORD 'replace-with-strong-password';
   CREATE DATABASE finance_tracking OWNER finance;
   ```

2. **Attach both containers to a shared Docker network**:
   - Ensure the `Finance-Tracking` container and your PostgreSQL container share a Docker bridge network (in Dockhand, add your existing Postgres network to the stack or attach the container to that network) so the Postgres container hostname (e.g., `postgres`) resolves over Docker DNS.
3. **Set `DATABASE_URL` in your stack/environment**:

   ```env
   DATABASE_URL=postgresql://finance:replace-with-strong-password@postgres:5432/finance_tracking
   ```

   - Both `postgresql://` and `postgres://` URLs are automatically normalized to `postgresql+psycopg://` (psycopg v3 binary driver).
   - Startup logs automatically mask the password (for example, `PostgreSQL initialized (url=postgresql+psycopg://finance:***@postgres:5432/finance_tracking, pool=QueuePool)`).
   - Tables, indexes, and constraints are initialized idempotently on startup (`init_db()`), with connection health checks (`pool_pre_ping=True`) and periodic connection recycling (`pool_recycle=1800`) so the app recovers cleanly across PostgreSQL restarts.
   - Because all state lives in PostgreSQL, the `/data` volume mount is optional when `DATABASE_URL` is configured.

## Reverse Proxy & Cloudflare Tunnel

The container is preconfigured for TLS-terminating reverse proxies (Cloudflare Tunnel, Cloudflare Proxy, Nginx, Caddy, Traefik):

- **Proxy headers**: Uvicorn runs with `--proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"`. Restrict `FORWARDED_ALLOW_IPS` to your proxy IP/CIDR when your proxy address is static (for example `127.0.0.1,172.16.0.0/12`).
- **HTTPS session cookies**: Session cookies always set `HttpOnly` and `SameSite=Lax`, and automatically set `Secure` whenever a request arrives over HTTPS, includes `X-Forwarded-Proto: https`, or includes Cloudflare's `CF-Visitor: {"scheme":"https"}` header.
- **No redirect loops**: Application-level HTTP-to-HTTPS redirect middleware is intentionally omitted so TLS termination at Cloudflare or a reverse proxy will not cause redirect loops.
- **Real client IP rate limiting**: Login rate limiting resolves the originating client IP in priority order: `CF-Connecting-IP` → first IP in `X-Forwarded-For` → direct socket peer IP.

## Data Persistence, Backups & Export

- **SQLite WAL storage**: `docker-compose.yml` mounts `./data:/data`, persisting the database at `./data/finance.db` on the host. Every connection enforces `PRAGMA journal_mode=WAL;`, `PRAGMA foreign_keys=ON;`, and `PRAGMA busy_timeout=5000;`.
- **File-level backups**: Because SQLite runs in WAL mode, temporary `-wal` and `-shm` sidecar files live alongside `finance.db`. For clean file-level backups, either stop the container (`docker compose stop`) before copying `./data/` or use SQLite's online backup command (e.g., `sqlite3 ./data/finance.db ".backup './finance-backup.db'"`).
- **In-app JSON & CSV export**: Download your debts, payments, asset accounts, payoff plan, scheduled cashflows, ledger history, and email settings (with SMTP passwords redacted) at any time from **Settings → Data Portability & Backup** (`GET /api/users/export?format=json|csv`).
- **In-app JSON backup restore**: Upload a previously exported `.json` backup in **Settings → Data Portability & Backup** (`POST /api/users/me/restore`) to run an automatic dry-run preview of record counts and warnings, confirm replacement, and atomically restore all financial data with safe ID remapping and strict per-user isolation.

## Tech Stack

- **Backend**: Python 3.12+, FastAPI, SQLAlchemy 2.x, Pydantic v2, Uvicorn, Argon2id (`argon2-cffi`), PyJWT, SQLite (WAL) / PostgreSQL (`psycopg` v3)
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS v4, Recharts, Lucide React
- **Runtime**: Single multi-stage Docker container serving the compiled SPA and `/api/*` from port `8000`

## Documentation

Detailed technical documentation lives in [`docs/`](docs/):

- [Documentation Index](docs/README.md) — Scope guardrails and guide overview
- [Architecture](docs/architecture.md) — Stack, single-container build, SPA serving, and codebase map
- [Data Model](docs/data-model.md) — SQLite schema, WAL/FK PRAGMAs, and cascading deletes
- [Auth & Security](docs/auth-and-security.md) — Password hashing, proxy-aware cookies, rate limiting, and tenant isolation

## License

This project is licensed under the MIT License.
