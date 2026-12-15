# Data Model

## Storage Engine

SQLite stored at `DATABASE_PATH` (default `/data/finance.db`). Every SQLite connection enforces:

```sql
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
```

## Canonical Schema (9 Tables)

1. **`users`**
   - `id`, `username` (unique), `email` (unique), `password_hash`, `created_at`
2. **`debt_accounts`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `name`, `category` (`credit_card`, `personal_loan`, `auto_loan`, `student_loan`, `line_of_credit`, `mortgage`), `account_last4` (nullable `VARCHAR(4)`, 4 ASCII digits `0-9`), `notes` (nullable `TEXT`, up to 1000 chars), `balance` (`NUMERIC(12,2)` >= 0), `original_balance` (nullable `NUMERIC(12,2)` >= 0; optional original loan balance for mortgage payoff progress tracking), `apr` (`NUMERIC(6,3)`), `min_payment` (`NUMERIC(12,2)`), `due_day` (`1..31`), `credit_limit` (nullable `NUMERIC(12,2)`), `is_active`, `updated_at`
   - API responses (`GET /api/debts`, `GET /api/debts/{debt_id}`, `PATCH`/`PUT /api/debts/{debt_id}`) also expose a computed `has_scheduled_payment` boolean (`True` when at least one active `debit` or `transfer` row in `scheduled_cashflows` references `linked_debt_id`, queried in bulk without N+1 queries).
3. **`debt_payments`**
   - `id`, `debt_account_id` (FK -> `debt_accounts.id` ON DELETE CASCADE), `user_id` (FK -> `users.id` ON DELETE CASCADE), `entry_type` (`payment` [default], `interest_charge`, `fee`, `adjustment`), `amount` (`NUMERIC(12,2)`; `> 0` for `payment`, `interest_charge`, `fee`; `!= 0` for `adjustment`), `principal_amount` (nullable `NUMERIC(12,2)` >= 0), `interest_amount` (nullable `NUMERIC(12,2)` >= 0), `escrow_amount` (nullable `NUMERIC(12,2)` >= 0), `payment_date`, `note` (nullable), `created_at`
   - **Balance math & breakdown rules:**
     - `entry_type = 'payment'`: reduces `debt_accounts.balance` (floored at `0.00`). Reaching `0.00` leaves `debt_accounts.is_active` unchanged—deactivating a debt account is strictly manual via `PATCH`/`PUT /api/debts/{debt_id}`. When any breakdown field (`principal_amount`, `interest_amount`, `escrow_amount`) is supplied—supported across **all** debt categories—omitted subfields default to `0.00`, the sum `principal_amount + interest_amount + escrow_amount` must equal `amount` within `$0.01`, and **only `principal_amount`** reduces the parent debt's `balance` (while linked asset accounts are debited by the full `amount`). When no breakdown is supplied, the full `amount` reduces `debt_accounts.balance`.
     - `entry_type IN ('interest_charge', 'fee')` or positive `adjustment`: **increases** `debt_accounts.balance` by `amount` (and reactivates `is_active = True` when balance becomes `> 0.00`). Negative `adjustment` entries reduce `debt_accounts.balance` by `abs(amount)` (floored at `0.00` without altering `is_active`) without counting toward payoff payment totals. Breakdown columns (`principal_amount`, `interest_amount`, `escrow_amount`) are enforced `NULL` for non-payment entries.
     - Editing or deleting any entry atomically recalculates `debt_accounts.balance` from the exact net balance delta without auto-deactivating at `0.00`. In Plan-vs-Actual analytics, non-payment entries are excluded from `actual_paid` KPIs while their signed balance deltas are included in backward end-of-month balance reconstruction.
     - Idempotent SQLite startup migration (`init_db()`) upgrades legacy `debt_payments` tables without data loss, defaulting existing rows to `entry_type = 'payment'`.
4. **`asset_accounts`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `name`, `account_type` (`checking`, `savings`, `investment`, `property`), `subtype` (nullable: investment subtypes `401k`, `ira`, `roth_ira`, `brokerage`; property subtypes `primary_home`, `rental_property`, `real_estate`), `account_last4` (nullable `VARCHAR(4)`, 4 ASCII digits `0-9`), `notes` (nullable `TEXT`, up to 1000 chars), `balance` (`NUMERIC(12,2)`), `updated_at`
5. **`scheduled_cashflows`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `asset_account_id` (FK -> `asset_accounts.id` ON DELETE CASCADE), `to_asset_account_id` (nullable FK -> `asset_accounts.id` ON DELETE SET NULL; destination asset for `transfer`), `linked_debt_id` (nullable FK -> `debt_accounts.id` ON DELETE SET NULL; target debt/mortgage for `transfer` or linked `debit`), `title`, `flow_type` (`deposit`, `debit`, `transfer`), `amount` (`NUMERIC(12,2)` > 0), `frequency` (`one_time`, `weekly`, `bi_weekly`, `semi_monthly`, `monthly`, `quarterly`, `annually`), `next_date`, `end_date` (nullable), `is_active`
6. **`cashflow_ledger`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `asset_account_id` (FK -> `asset_accounts.id` ON DELETE CASCADE), `to_asset_account_id` (nullable FK -> `asset_accounts.id` ON DELETE SET NULL), `linked_debt_id` (nullable FK -> `debt_accounts.id` ON DELETE SET NULL), `linked_payment_id` (nullable FK -> `debt_payments.id` ON DELETE SET NULL), `scheduled_id` (nullable FK -> `scheduled_cashflows.id` ON DELETE SET NULL), `title` (trimmed non-empty description, max 150 chars), `flow_type` (`deposit`, `debit`, `transfer`), `amount` (`NUMERIC(12,2)` > 0), `posted_date`, `is_recurring` (`BOOLEAN`, default `0`; `1` when posted from a recurring `scheduled_cashflows` entry, `0` for one-time scheduled entries, manual non-recurring debits/credits, and reversals), `is_reversed` (`BOOLEAN`, default `0`), `reversed_entry_id` (nullable `INTEGER`)
   - **Per-Account Transaction History, Running Balance, Starting Balance & Non-Recurring Debits/Credits:**
     - `GET /api/assets/{asset_id}/transactions` queries `cashflow_ledger` for all transactions affecting the owned account (`asset_account_id == asset_id` or `to_asset_account_id == asset_id`) ordered newest-first (`posted_date DESC, id DESC`, or chronological oldest-first when `sort=oldest`), returning a `BankAccountTransactionListResponse` containing `asset_account_id`, `current_balance`, `starting_balance`, `total_count`, and paginated `transactions`.
     - `starting_balance` and each transaction's `running_balance` are computed deterministically by walking backwards from `asset_accounts.balance` across the account's full unfiltered ledger history using exact `Decimal` money arithmetic. `starting_balance` is the exact balance immediately prior to the oldest recorded transaction (equal to `current_balance` when the account has 0 transactions), preserving the invariant `starting_balance + oldest_tx.signed_amount == oldest_tx.running_balance` (for non-orphaned entries) regardless of `sort`, pagination (`limit`/`offset`), or `transaction_type`/`is_recurring` filters.
     - Each transaction item exposes its per-account direction (`transaction_type`: `credit` for deposits and incoming transfers, `debit` for debits and outgoing transfers), `signed_amount`, `running_balance`, `description`, and `is_recurring` flag.
     - `POST /api/assets/{asset_id}/transactions` records a non-recurring manual `debit` or `credit` (`is_recurring = False`, `scheduled_id = NULL`, positive `amount`, trimmed non-empty `description`, `posted_date` defaulting to today), atomically updates `asset_accounts.balance` (credits increase balance, debits decrease balance), and returns the newly recorded transaction with its computed `running_balance`.
     - Editing (`PATCH /api/cashflows/ledger/{id}`), reversing (`POST /api/cashflows/ledger/{id}/reverse`), and deleting (`DELETE /api/cashflows/ledger/{id}`) atomically reconcile affected bank account and linked debt balances.
     - Idempotent SQLite startup migration (`init_db()`) upgrades legacy `cashflow_ledger` tables to add `is_recurring` without data loss, backfilling `is_recurring = 1` for historical rows linked to recurring `scheduled_cashflows`.
7. **`payoff_plans`**
   - `id`, `user_id` (unique FK -> `users.id` ON DELETE CASCADE), `strategy` (`avalanche`, `snowball`), `goal_date` (nullable `DATE`), `extra_monthly_payment` (`NUMERIC(12,2)` >= 0), `target_monthly_payment` (`NUMERIC(12,2)` >= 0), `baseline_total_debt` (`NUMERIC(12,2)` >= 0), `plan_start_date` (`DATE`), `plan_snapshot_json` (`TEXT` storing the generated monthly schedule & ordered debt targets), `created_at`, `updated_at`
8. **`email_notification_settings`**
   - `id`, `user_id` (unique FK -> `users.id` ON DELETE CASCADE), `enabled` (`BOOLEAN`, default `0`), `smtp_host`, `smtp_port` (`1..65535`, default `587`), `smtp_security` (`starttls`, `ssl`, `none`), `smtp_username`, `smtp_password_encrypted` (nullable `TEXT`, Fernet-encrypted at rest with key derived from `SECRET_KEY`; never returned in API responses or exports), `from_email`, `from_name`, `to_email` (falls back to `users.email` when blank), `upcoming_enabled`, `upcoming_days` (JSON subset of `[1, 3, 7]`), `low_balance_enabled`, `low_balance_days` (JSON subset of `[7, 14, 21, 30]`), `low_balance_threshold` (`NUMERIC(12,2)` >= 0), `missed_items_enabled`, `digest_hour_utc` (`0..23`, default `13`), `last_evaluated_at`, `last_sent_at`, `last_error`, `created_at`, `updated_at`
9. **`email_notification_logs`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `notification_type` (`test`, `digest`, `upcoming`, `low_balance`, `missed`), `dedupe_key` (nullable indexed string preventing duplicate alert spam), `subject`, `recipient`, `status` (`sent`, `failed`), `error_message` (nullable, sanitized), `sent_at`

## Cascading Deletion

Deleting a `users` row cascades across all 8 child tables via both SQLite `ON DELETE CASCADE` (`PRAGMA foreign_keys=ON`) and SQLAlchemy ORM cascades, preserving complete isolation for all other users.

## JSON Backup Export & Atomic Restore

- **Export (`GET /api/users/export?format=json`)** produces a versioned `UserDataExport` document (`schema_version: 1`, `exported_at`, `user`) containing all user-owned financial data: `asset_accounts`, `debt_accounts`, `debt_payments`, `payoff_plans` (including parsed schedule/order snapshot), `scheduled_cashflows`, `cashflow_ledger`, and `email_notification_settings` (with `smtp_password_encrypted` redacted and replaced by `has_smtp_password: bool`).
- **Restore (`POST /api/users/me/restore`)** accepts `{backup, dry_run, confirm}`:
  - Validates structure, field types, enum constraints, ID uniqueness, and internal foreign-key consistency (`debt_payments.debt_account_id`, `scheduled_cashflows.*`, `cashflow_ledger.*` including `linked_payment_id` and self-referential `reversed_entry_id`) before writing any rows.
  - Supports older JSON backups that omit `schema_version` or newer optional sections/fields (`payoff_plans`, `email_notification_settings`, `account_last4`, `notes`, `original_balance`, `entry_type` [defaults to `'payment'`], `principal_amount`, `interest_amount`, `escrow_amount`, `to_asset_account_id`, `linked_payment_id`, `is_recurring`, `is_reversed`, `reversed_entry_id`) using safe defaults.
  - When `dry_run=true`, returns record counts, existing account counts, warnings, and validation errors without mutating the database.
  - When `dry_run=false`, requires `confirm=true` and executes inside a single SQLite transaction: deletes existing records owned by `current_user.id`, inserts every backup record with newly generated primary keys, and remaps all internal foreign keys (plus `payoff_order[*].debt_account_id` in saved payoff plans) so cross-tenant primary keys never collide. Login credentials are never modified, and an existing encrypted SMTP password is preserved only when the restored `smtp_host` and `smtp_username` match.
