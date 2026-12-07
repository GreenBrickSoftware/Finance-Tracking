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
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `name`, `category` (`credit_card`, `personal_loan`, `auto_loan`, `student_loan`, `line_of_credit`, `mortgage`), `balance` (`NUMERIC(12,2)`), `apr` (`NUMERIC(6,3)`), `min_payment` (`NUMERIC(12,2)`), `due_day` (`1..31`), `credit_limit` (nullable `NUMERIC(12,2)`), `is_active`, `updated_at`
3. **`debt_payments`**
   - `id`, `debt_account_id` (FK -> `debt_accounts.id` ON DELETE CASCADE), `user_id` (FK -> `users.id` ON DELETE CASCADE), `amount` (`NUMERIC(12,2)` > 0), `payment_date`, `note` (nullable), `created_at`
4. **`asset_accounts`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `name`, `account_type` (`checking`, `savings`, `investment`, `property`), `subtype` (nullable: investment subtypes `401k`, `ira`, `roth_ira`, `brokerage`; property subtypes `primary_home`, `rental_property`, `real_estate`), `balance` (`NUMERIC(12,2)`), `updated_at`
5. **`scheduled_cashflows`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `asset_account_id` (FK -> `asset_accounts.id` ON DELETE CASCADE), `to_asset_account_id` (nullable FK -> `asset_accounts.id` ON DELETE SET NULL; destination asset for `transfer`), `linked_debt_id` (nullable FK -> `debt_accounts.id` ON DELETE SET NULL; target debt/mortgage for `transfer` or linked `debit`), `title`, `flow_type` (`deposit`, `debit`, `transfer`), `amount` (`NUMERIC(12,2)` > 0), `frequency` (`one_time`, `weekly`, `bi_weekly`, `semi_monthly`, `monthly`, `quarterly`, `annually`), `next_date`, `end_date` (nullable), `is_active`
6. **`cashflow_ledger`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `asset_account_id` (FK -> `asset_accounts.id` ON DELETE CASCADE), `to_asset_account_id` (nullable FK -> `asset_accounts.id` ON DELETE SET NULL), `linked_debt_id` (nullable FK -> `debt_accounts.id` ON DELETE SET NULL), `linked_payment_id` (nullable FK -> `debt_payments.id` ON DELETE SET NULL), `scheduled_id` (nullable FK -> `scheduled_cashflows.id` ON DELETE SET NULL), `title`, `flow_type` (`deposit`, `debit`, `transfer`), `amount` (`NUMERIC(12,2)` > 0), `posted_date`, `is_reversed` (`BOOLEAN`, default `0`), `reversed_entry_id` (nullable `INTEGER`)
7. **`payoff_plans`**
   - `id`, `user_id` (unique FK -> `users.id` ON DELETE CASCADE), `strategy` (`avalanche`, `snowball`), `goal_date` (nullable `DATE`), `extra_monthly_payment` (`NUMERIC(12,2)` >= 0), `target_monthly_payment` (`NUMERIC(12,2)` >= 0), `baseline_total_debt` (`NUMERIC(12,2)` >= 0), `plan_start_date` (`DATE`), `plan_snapshot_json` (`TEXT` storing the generated monthly schedule & ordered debt targets), `created_at`, `updated_at`
8. **`email_notification_settings`**
   - `id`, `user_id` (unique FK -> `users.id` ON DELETE CASCADE), `enabled` (`BOOLEAN`, default `0`), `smtp_host`, `smtp_port` (`1..65535`, default `587`), `smtp_security` (`starttls`, `ssl`, `none`), `smtp_username`, `smtp_password_encrypted` (nullable `TEXT`, Fernet-encrypted at rest with key derived from `SECRET_KEY`; never returned in API responses or exports), `from_email`, `from_name`, `to_email` (falls back to `users.email` when blank), `upcoming_enabled`, `upcoming_days` (JSON subset of `[1, 3, 7]`), `low_balance_enabled`, `low_balance_days` (JSON subset of `[7, 14, 21, 30]`), `low_balance_threshold` (`NUMERIC(12,2)` >= 0), `missed_items_enabled`, `digest_hour_utc` (`0..23`, default `13`), `last_evaluated_at`, `last_sent_at`, `last_error`, `created_at`, `updated_at`
9. **`email_notification_logs`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `notification_type` (`test`, `digest`, `upcoming`, `low_balance`, `missed`), `dedupe_key` (nullable indexed string preventing duplicate alert spam), `subject`, `recipient`, `status` (`sent`, `failed`), `error_message` (nullable, sanitized), `sent_at`

## Cascading Deletion

Deleting a `users` row cascades across all 8 child tables via both SQLite `ON DELETE CASCADE` (`PRAGMA foreign_keys=ON`) and SQLAlchemy ORM cascades, preserving complete isolation for all other users.
