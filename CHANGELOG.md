# Changelog

All notable changes to the **GreenBrickSoftware Debt & Cashflow Tracker** (`Finance-Tracking`) are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.4.0] - 2027-01-01

### Added

- **Claude & Gemini AI Assistant Support:**
  - Added **Claude** (`https://api.anthropic.com/v1`, placeholder `claude-sonnet-4-20250514`) and **Gemini** (`https://generativelanguage.googleapis.com/v1beta/openai`, placeholder `gemini-2.5-flash`) quick presets in **Settings → AI Assistant**.
  - Added outbound payload compatibility in `assistant_service.py`: omits the OpenAI `user` field for `api.anthropic.com` and `generativelanguage.googleapis.com` (both reject it with `400`) and sets `max_tokens: 2048` for Anthropic while keeping OpenClaw's `finance-tracking:<role>:<username>` session key and Gemini's thinking budget unchanged.
  - Added unit tests covering Gemini, Claude, and OpenClaw payload serialization in `backend/tests/test_api_tokens_and_assistant.py`.

## [1.3.2] - 2027-01-01

### Changed

- **Single-Container Compose Layout:** Removed the one-shot `init-data-perms` container and its `depends_on` block from `docker-compose.yml`, `docker-compose.prod.yml`, and `docker-compose.dev.yml` so Dockhand/Docker deployments show a single healthy container. Non-root `USER app` (`10001:10001`) in `Dockerfile` remains unchanged; fresh volumes inherit `10001:10001` automatically, and a one-line comment notes the one-time `chown -R 10001:10001 /data` command for any pre-v1.3.0 root-owned volumes.

## [1.3.1] - 2026-12-31

### Added

- **Configurable Cashflow Projection Default Accounts:**
  - Added `GET` / `PUT /api/analytics/cashflow-forecast/defaults` backed by `users.default_forecast_asset_ids_json` (SQLite & PostgreSQL migrations), multi-account `asset_ids` filtering in `forecast_engine.py` with internal transfer netting, eager pruning on asset deletion, and reset on backup restore.
  - Added **Cashflow Projection Defaults** card in Settings (editable by `owner`/`full`, read-only view for `read_only`) and a dynamic default indicator + Settings shortcut on the Dashboard chart.
- **Manual CSV Register Transaction Import:**
  - Added `POST /api/assets/{asset_id}/transactions/import` (`require_writer`, `write:assets` token scope, up to 500 rows/request, duplicate skipping, optional `apply_to_balance`, atomic balance update, and audit logging).
  - Added **Import CSV** modal on the Bank Register with a zero-dependency RFC-4180 CSV parser, column auto-detection/mapping (single signed amount or split Debit/Credit), row preview with checkboxes, and post-import summary.
- **Bank Register Transfers (To & From):**
  - Added Transfer support directly inside the Bank Register's Add Transaction form with a **To another account** / **From another account** direction toggle and live projected balances for both accounts.

### Changed

- **Post Now Default Date:** Defaulted **Post Now** on scheduled transactions to the scheduled `next_date` instead of today (with **Today** kept as a quick-select button).
- **Account Button Label:** Renamed the account-level **History** button on Banking & Cashflow to **Register**.

### Fixed

- **OpenClaw Quick Preset:** Updated the OpenClaw quick preset and Model ID placeholder in **Settings → AI Assistant** from `openclaw:main` to `openclaw/default`.

## [1.3.0] - 2026-12-31

### Added

- **Shared Workspace Multi-User Accounts & Roles:**
  - Added `owner`, `full`, and `read_only` workspace roles anchored to an Owner account (`users.workspace_owner_id`), with backwards-compatible migration keeping existing users as Owners.
  - Added direct member creation, role updates, password resets (with immediate session revocation via `token_version`), member removal, and one-time SHA-256-hashed invitation links (with optional SMTP email delivery) in **Settings → Users & Access**.
- **Annuity Asset Account Type:**
  - Added `annuity` to `AssetAccountType` across backend models, SQLite/PostgreSQL migrations, OpenAPI schema, forecast/net-worth totals, **Banking & Cashflow**, historical reports, and AI snapshots.
- **Household Audit Trail:**
  - Added append-only `audit_logs` tracking 38 action types across auth, members/invites, debts, payments, assets, cashflows, ledger, payoff plans, notifications, API tokens, AI settings, and backups/exports (secrets strictly redacted), with an Owner-only searchable/paged **Audit Trail** view in Settings.
- **In-App Notification Center:**
  - Added deduplicated `in_app_notifications` with soft-dismiss (`is_dismissed`), header/sidebar `NotificationBell` popover with unread badge, and full **Notifications** page (works with or without SMTP).
- **Historical Reports & Charts:**
  - Added `GET /api/analytics/reports/history` and the **Reports** page with `3M`/`6M`/`12M`/`24M`/`YTD` presets, custom month pickers, Recharts balance/activity charts, and per-debt summaries.
- **Weekly Summary Email:**
  - Added opt-in `weekly_summary_enabled` and `weekly_summary_day` (`0=Mon..6=Sun`) settings with ISO-week deduplication, safe PostgreSQL `CheckConstraint` migration, and clean HTML/text summary emails.
- **Fine-Grained API Tokens:**
  - Added Owner-managed `api_tokens` (SHA-256 hash stored, one-time plaintext display) with 11 explicit `read:*`/`write:*` scopes, fail-closed `Authorization: Bearer` enforcement (admin/token/member/assistant routes hard-blocked), and throttled `last_used_at` tracking.
- **In-App AI Assistant (OpenClaw / OpenAI-Compatible):**
  - Added Owner-only AI Assistant settings (encrypted API key bound to `base_url`, optional `system_instructions`, member access toggle, outbound SSRF validation, no-redirect opener, and per-request rate limiting).
  - Added read-only **Ask AI** slide-over drawer with expand/full-screen toggle, zero-dependency XSS-safe Markdown rendering (tables, headings, code blocks, lists), and isolated per-user session keys (`openai-user:finance-tracking:<role>:<username>`).
- **Mobile PWA Support:**
  - Added `manifest.webmanifest`, generated PNG app icons (`180×180`, `192×192`, `512×512`), app-shell-only service worker (`/sw.js`, fail-closed exclusion for `/api`, `/health`, `/openapi.json`, `/docs`, `/redoc`, `/sw.js`), iOS safe-area padding, and `manifest-src`/`worker-src` CSP directives.
- **Dev Environment & GHCR Workflow:**
  - Added `docker-compose.dev.yml` and `:dev` GHCR image publishing on pushes to `dev`.

### Security

- **Medium Fixes (#24, #28):** Added `SELECT ... FOR UPDATE` row-level locking on PostgreSQL, SQLite write serialization on mutating requests, unique `cashflow_ledger.reversed_entry_id`, and exact `applied_balance_delta` tracking on `debt_payments` to prevent phantom debt after clamped overpayments/adjustments.
- **Low/Info Audit Sweep (#32–#37, #39–#41, #44–#50):**
  - Added auth rate limiting & case-insensitive unique indexes on `users`, constant-time Argon2id dummy verification on login, strict CSP/Permissions-Policy/conditional HSTS headers, non-root `USER app` (`10001:10001`) container with `init-data-perms` volume migration service, SHA-pinned GitHub Actions, `v2$` PBKDF2-HMAC-SHA256 SMTP encryption with `v1` fallback, and hardened `find_linked_debt_payment()` fallback.
  - Added shared frontend validation helpers, integer-cent split checks, `AbortController` cancellation & stale-view clearing in `BankRegisterPage`, `loadDebts` auth/partial-failure guards, decoupled SMTP/alert validation, naive UTC timestamp normalization, and `encodeURIComponent` hash navigation.

## [1.2.0] - 2026-12-16

### Added

- **External PostgreSQL Database Support via `DATABASE_URL` (FT-36):**
  - Added optional external PostgreSQL support via `psycopg[binary]`, with automatic `postgres://`/`postgresql://` → `postgresql+psycopg://` URL normalization, `QueuePool` connection pooling (`pool_pre_ping=True`, `pool_recycle=1800`), credential-masked startup logs, and preserved SQLite default behavior when `DATABASE_URL` is unset or blank.
  - Wired `DATABASE_URL` into `docker-compose.yml`, `docker-compose.prod.yml`, and `.env.example`, and added PostgreSQL and Dockhand deployment documentation across `README.md`, `docs/architecture.md`, and `docs/data-model.md`.
  - Added PostgreSQL configuration, engine/pooling, middleware, and ORM compatibility tests in `backend/tests/test_database_postgres.py`.

### Changed

- **Dialect-Agnostic Schema Inspection & Middleware Handling (FT-36):** Replaced SQLite-only `PRAGMA`/`sqlite_master` schema inspection with dialect-agnostic SQLAlchemy `inspect(conn)`, and bypassed `SqliteResilienceMiddleware` write serialization and retries when running on PostgreSQL.

### Fixed

- **Portable ORM Check Constraints & Boolean Defaults (FT-36):** Replaced SQLite-specific `GLOB` check constraints and `0`/`1` boolean server defaults in ORM models with portable SQLAlchemy expressions compatible with both SQLite and PostgreSQL.

## [1.1.2] - 2026-12-16

### Fixed

- **Docker Container Healthcheck Compatibility (FT-35):** Moved the inline `Dockerfile` `HEALTHCHECK` Python one-liner into a dedicated stdlib-only script (`backend/scripts/healthcheck.py`) invoked via `CMD python /app/scripts/healthcheck.py`, avoiding `CMD-SHELL` quote-stripping failures in Dockhand/Traefik container configurations.

## [1.1.1] - 2026-12-16

### Added

- **GHCR Release Publishing & Production Compose (FT-34):** Added a GitHub Actions workflow (`.github/workflows/docker-publish.yml`) to build and publish `linux/amd64` Docker images to GitHub Container Registry (`ghcr.io/greenbricksoftware/finance-tracking`) on `v*.*.*` release tags (and manual dispatch), along with `docker-compose.prod.yml` for Dockhand deployments.

## [1.1.0] - 2026-12-15

### Added

- **Interest Accrual, Charges, Fees & Principal/Interest Split for All Debts (GRE-28, GRE-24):**
  - Extended optional **Principal / Interest** payment breakdowns (plus **Escrow** for mortgages) to **all** debt categories when logging or editing payments or posting debt-linked cashflows, accompanied by a 1-click **Estimate from APR** helper. Only **Principal** reduces the debt balance while the full payment total is recorded in history and debited from linked bank accounts.
  - Added optional **Original Balance** tracking and principal payoff progress for mortgages.
  - Added support for logging balance-increasing **Interest Charges**, **Fees**, new **Spend/Charges**, and signed **Balance Adjustments** (`LogChargeModal`), while keeping non-payment entries out of Plan-vs-Actual `actual_paid` KPIs and accurately reflecting their signed balance deltas in end-of-month balance reconstruction.
- **Scheduled Estimated Debt Charges & Atomic Statement Reconciliation (FT-33):**
  - Added forecast-only recurring/one-time **Scheduled Estimated Debt Charges** (`scheduled_debt_charges`, managed directly from the Debts schedule modal) to project expected ongoing card spend without auto-mutating actual balances.
  - Integrated scheduled estimated charges into the **Payoff Simulator / Payoff Plan** (enabled by default, toggleable via `include_estimated_charges`), **30/60/90-Day Cashflow Forecast** (`projected_debt_charges_total`, without double-counting against liquid cash), and **Dashboard** KPIs (`estimated_monthly_debt_charges`).
  - Added atomic **Reconcile Statement Balance** (`POST /api/debts/{debt_id}/reconcile`) to validate `previous_balance + new_spend + interest + fees + adjustments - payments == statement_balance`, record exact actual ledger entries (`charge`, `interest_charge`, `fee`, `adjustment`, and optional `payment`), advance selected scheduled charges to their next cycle, and automatically update recurring `estimated_amount` values to match actual spend.
- **Manual Debt Payment Bank Account Source:** Added an optional funding bank/asset account selector (`source_asset_id`) when logging manual debt payments. Selecting a bank account atomically reduces the debt balance, debits the bank account, and creates a linked non-recurring `cashflow_ledger` entry visible immediately in the Bank Register—with bidirectional reconciliation when edited, deleted, or reversed.
- **In-Context Recurring Debt Payment Scheduler (FT-29):** Added a dedicated **Schedule Payment / Charges** modal directly on the **Debts** page so users can create, edit, pause/resume, or delete recurring payments linked to a debt without leaving the Debts workspace.
- **Full-Page Bank Register & Manual Account Transactions:**
  - Added per-account transaction history (`GET /api/assets/{asset_id}/transactions`) and manual non-recurring **Debit / Credit** entry (`POST /api/assets/{asset_id}/transactions`) with deterministic `Decimal` **running balance** and **starting balance** calculation that remains consistent across sorting, pagination, and filters.
  - Promoted bank account transactions to a dedicated full-page **Bank Register** view (`BankRegisterPage`) with consolidated edit, reverse, and delete actions.
- **Per-Account Email Notifications & SMTP Relay (GRE-22):**
  - Added isolated, per-user SMTP relay configuration (`STARTTLS`, `SSL/TLS`, or unencrypted local relay) in **Settings**, with SMTP passwords encrypted at rest via Fernet (derived from `SECRET_KEY`) and redacted from all API responses, error logs, and exports.
  - Added deterministic, deduplicated email digests covering upcoming scheduled cashflows & debt due dates (configurable `1`, `3`, or `7`-day horizons), projected low-balance warnings (configurable `7`, `14`, `21`, or `30`-day horizons and dollar threshold), and missed/overdue recorded items.
  - Added a lightweight background `asyncio` scheduler plus in-app **Send Test Email**, **Run Now / Dry-Run Preview**, and **Delivery History Logs**.
- **Atomic JSON Backup Restore with Dry-Run Preview (GRE-25):**
  - Added **JSON Backup Restore** (`POST /api/users/me/restore`) in **Settings → Data Portability & Backup** with an automatic **dry-run preview** showing record counts, existing account counts, warnings, and validation errors before confirming replacement.
  - Restores execute inside a single atomic SQLite transaction scoped strictly to `current_user.id`, regenerating primary keys and remapping all internal foreign keys (including saved payoff plan debt IDs and self-referential ledger reversals) without altering login credentials or copying encrypted SMTP passwords across mismatched relay hosts/usernames.
- **Account Last-4 Digits & Notes (GRE-23):** Added optional 4-digit account identifiers (`•••• 1234`) and freeform notes (up to 1,000 characters) to both debt and asset accounts, surfaced across account cards, table rows, modals, selectors, and JSON/CSV exports.
- **Debts Table View & Column Sorting:** Added a toggleable **Table View** alongside the **Card View** on the **Debts** page with clickable multi-column sorting (`Account`, `Balance`, `APR`, `Min $`, `Due Day`, `Last Update`).
- **Last Transaction Date & Scheduled Payment Badges (FT-30):** Surfaced each debt's `last_transaction_date` (across payments, charges, interest, fees, and adjustments) and a clickable **Scheduled Payment** badge (`has_scheduled_payment`) directly on debt cards and table rows.
- **Root Documentation:** Added a comprehensive root `README.md` with AI assistance disclosure, Docker Compose quick-start, reverse-proxy / Cloudflare Tunnel guidance, backup/restore instructions, and feature overview.

### Changed

- **Compact Debts Table Layout (FT-32):** Consolidated the category badge into the Account cell, tightened spacing and column widths, and shortened headers (`Min $`, `Last Update`) to eliminate horizontal scrolling on standard desktop viewports.
- **Streamlined Labeling & Actions:** Renamed the balance adjustment flow to **Reconcile** and consolidated register/account editing controls for cleaner workflows.

### Fixed

- **Google Cloud Run / GCS FUSE SQLite Disk I/O Error 500s (FT-31):**
  - Automatically detects Google Cloud Run (`K_SERVICE` / `K_REVISION`) and FUSE/network filesystems via `/proc/mounts` (`fuse*`, `gcsfuse`, `nfs*`, `cifs`, `smb3`, `9p`) and switches SQLite from `WAL` to `DELETE` journal mode to avoid `-shm` mmap / POSIX lock `disk I/O error` failures.
  - Safely checkpoints and transitions any existing WAL-mode database to `DELETE` on startup using `PRAGMA locking_mode=EXCLUSIVE` without touching `-shm`.
  - Uses `NullPool` on Cloud Run / FUSE mounts to avoid stale file descriptors (`ESTALE`), serializes mutating `/api/*` requests in-process on FUSE, adds automatic retry middleware (`SqliteResilienceMiddleware`) for transient SQLite I/O or lock errors on read-only `GET`/`HEAD` requests, increases default `SQLITE_BUSY_TIMEOUT_MS` to `30000`, and enables `PRAGMA temp_store=MEMORY`.
  - Releases open SQLite read transactions (`db.rollback()`) before awaiting outbound SMTP I/O during test and scheduled notification sends.
- **Stop Auto-Deactivating Zero-Balance Debt Accounts:** Paying a debt balance down to `$0.00` no longer automatically sets `is_active = false`; deactivation is now strictly manual, while `$0.00`-balance active debts are excluded from total active minimum payment stats and guarded with explanatory tooltips on the Pay button.
- **Prevent Stale Account State & API Caching (GRE-23):** Attached `Cache-Control: no-store` to all `/api/*` responses, set `cache: "no-store"` in the frontend API client, and fixed stale local state updates after saving account notes on the Banking and Debts pages.

### Schema, API & Upgrade Notes

- **Automatic Idempotent SQLite Migrations:** Upgrading an existing `v1.0.0` `/data/finance.db` requires **no manual SQL scripts**. On startup, `init_db()` idempotently upgrades the schema from 7 to **10 tables** without data loss:
  - **New tables:** `email_notification_settings`, `email_notification_logs`, and `scheduled_debt_charges` (all with `ON DELETE CASCADE` to `users.id`).
  - **Upgraded columns & constraints:**
    - `debt_accounts`: adds `account_last4`, `notes`, `original_balance`.
    - `asset_accounts`: adds `account_last4`, `notes`.
    - `debt_payments`: adds `source_asset_id` (backfilled from non-reversed `cashflow_ledger.linked_payment_id` rows), `entry_type` (defaulting existing rows to `'payment'`, supporting `'payment' | 'charge' | 'interest_charge' | 'fee' | 'adjustment'`), `principal_amount`, `interest_amount`, and `escrow_amount`.
    - `cashflow_ledger`: adds `is_recurring` (backfilled to `1` for historical rows linked to recurring `scheduled_cashflows`).
- **New API Endpoints (Backward-Compatible; 0 Endpoints Removed):**
  - **Email Notifications:** `GET/PUT/DELETE /api/notifications/settings`, `POST /api/notifications/test`, `POST /api/notifications/run-now`
  - **Backup Restore:** `POST /api/users/me/restore`
  - **Bank Register Transactions:** `GET/POST /api/assets/{asset_id}/transactions`
  - **Scheduled Debt Charges & Reconciliation:** `GET/POST /api/debts/{debt_id}/charges`, `GET /api/debt-charges`, `PATCH/PUT/DELETE /api/debt-charges/{charge_id}`, `POST /api/debts/{debt_id}/reconcile`
  - **Computed Debt Response Fields:** `has_scheduled_payment`, `has_scheduled_charge`, `estimated_monthly_charge`, and `last_transaction_date` (bulk-queried with zero N+1 queries).
- **New Dependencies & Environment Variables:**
  - **New Python dependency:** `cryptography>=43.0.0,<47.0.0` (used for Fernet encryption of per-user SMTP passwords). Rebuild the Docker image on upgrade (`docker compose up -d --build`).
  - **Optional environment variables** (see `.env.example` and `docker-compose.yml`): `SQLITE_JOURNAL_MODE` (default: auto — `WAL` on local disks, `DELETE` on Cloud Run / FUSE), `SQLITE_BUSY_TIMEOUT_MS` (default: `30000`), `EMAIL_SCHEDULER_ENABLED` (default: `true`), `EMAIL_SCHEDULER_INTERVAL_MINUTES` (default: `60`), `SMTP_TIMEOUT_SECONDS` (default: `15`).
  - **Cloud Run / GCS FUSE Deployment Note:** Deploy with `--max-instances=1` to preserve single-writer SQLite safety on GCS FUSE mounts.
  - **Backup Compatibility:** `POST /api/users/me/restore` remains backward-compatible with older `v1.0.0` JSON exports that omit `schema_version` or any newly added sections/fields.

## [1.0.0] - 2026-11-29

### Added

- **Core Foundation & Authentication (GRE-5, GRE-6):** Repository scaffold, SQLite database schema, locked OpenAPI contract, and user authentication foundation.
- **Debt, Asset, Cashflow & Analytics APIs (GRE-7, GRE-8, GRE-9):** Debt CRUD, payoff analytics engine, asset account tracking, scheduled cashflows, cashflow forecast endpoints, and aligned locked REST routes (`PATCH`, `include_inactive`, `/api/analytics/dashboard`).
- **Frontend SPA Shell & Core Views (GRE-10, GRE-11, GRE-12, GRE-13):** React + TypeScript SPA featuring the Dashboard, Debts & Payoff Simulator, Banking, and Cashflow Scheduler workflows.
- **Goal-Date Payoff Planner & Historical Analytics:** Goal-Date Debt Payoff Planner (promoted to the main sidebar navigation) and Plan-vs-Actual historical analytics.
- **Mortgage, Property Net Worth & Transfer Scheduling:** Mortgage and property net worth tracking along with split Transfer vs. Deposit/Expense cashflow scheduling.
- **Ledger Confirmation & Lifecycle Controls:** Confirm-Before-Post transaction modal and Edit, Reverse, and Delete lifecycle management for recorded cashflow ledger entries.
- **Containerization & Verification (GRE-14, GRE-15, GRE-16):** Multi-stage Dockerfile, SPA fallback serving, Docker Compose configuration, Cloudflare reverse-proxy hardening, expanded `pytest` edge-case coverage, and a live container smoke/persistence verification suite.

[1.2.0]: https://github.com/GreenBrickSoftware/Finance-Tracking/compare/v1.1.2...v1.2.0
[1.1.2]: https://github.com/GreenBrickSoftware/Finance-Tracking/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/GreenBrickSoftware/Finance-Tracking/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/GreenBrickSoftware/Finance-Tracking/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/GreenBrickSoftware/Finance-Tracking/releases/tag/v1.0.0
