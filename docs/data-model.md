# Data Model

## Storage Engine

SQLite stored at `DATABASE_PATH` (default `/data/finance.db`). Every SQLite connection enforces:

```sql
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
```

## Canonical Schema (7 Tables)

1. **`users`**
   - `id`, `username` (unique), `email` (unique), `password_hash`, `created_at`
2. **`debt_accounts`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `name`, `category` (`credit_card`, `personal_loan`, `auto_loan`, `student_loan`, `line_of_credit`), `balance` (`NUMERIC(12,2)`), `apr` (`NUMERIC(6,3)`), `min_payment` (`NUMERIC(12,2)`), `due_day` (`1..31`), `credit_limit` (nullable `NUMERIC(12,2)`), `is_active`, `updated_at`
3. **`debt_payments`**
   - `id`, `debt_account_id` (FK -> `debt_accounts.id` ON DELETE CASCADE), `user_id` (FK -> `users.id` ON DELETE CASCADE), `amount` (`NUMERIC(12,2)` > 0), `payment_date`, `note` (nullable), `created_at`
4. **`asset_accounts`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `name`, `account_type` (`checking`, `savings`, `investment`), `subtype` (nullable: `401k`, `ira`, `roth_ira`, `brokerage`), `balance` (`NUMERIC(12,2)`), `updated_at`
5. **`scheduled_cashflows`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `asset_account_id` (FK -> `asset_accounts.id` ON DELETE CASCADE), `linked_debt_id` (nullable FK -> `debt_accounts.id` ON DELETE SET NULL), `title`, `flow_type` (`deposit`, `debit`), `amount` (`NUMERIC(12,2)` > 0), `frequency` (`one_time`, `weekly`, `bi_weekly`, `semi_monthly`, `monthly`, `quarterly`, `annually`), `next_date`, `end_date` (nullable), `is_active`
6. **`cashflow_ledger`**
   - `id`, `user_id` (FK -> `users.id` ON DELETE CASCADE), `asset_account_id` (FK -> `asset_accounts.id` ON DELETE CASCADE), `scheduled_id` (nullable FK -> `scheduled_cashflows.id` ON DELETE SET NULL), `title`, `flow_type` (`deposit`, `debit`), `amount` (`NUMERIC(12,2)` > 0), `posted_date`
7. **`payoff_plans`**
   - `id`, `user_id` (unique FK -> `users.id` ON DELETE CASCADE), `strategy` (`avalanche`, `snowball`), `goal_date` (nullable `DATE`), `extra_monthly_payment` (`NUMERIC(12,2)` >= 0), `target_monthly_payment` (`NUMERIC(12,2)` >= 0), `baseline_total_debt` (`NUMERIC(12,2)` >= 0), `plan_start_date` (`DATE`), `plan_snapshot_json` (`TEXT` storing the generated monthly schedule & ordered debt targets), `created_at`, `updated_at`

## Cascading Deletion

Deleting a `users` row cascades across all 6 child tables via both SQLite `ON DELETE CASCADE` (`PRAGMA foreign_keys=ON`) and SQLAlchemy ORM cascades, preserving complete isolation for all other users.
