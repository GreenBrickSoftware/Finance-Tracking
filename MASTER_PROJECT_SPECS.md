# PRIMARY GOAL

Build a production-grade Finance Tracking platform that is multi-tenant and can allow public signups.

- Tracks debt accounts and fixed recurring expenses
- Tracks income and checking account balances
- Forecasts payoff timelines
- Supports Avalanche and Snowball payoff methods
- Projects checking account cash flow
- Provides reports, charts, notifications, reminders, audit logs, exports, and what-if analysis
- Runs in Docker
- Uses a seperate SQLite or a similar embedded storage engine per account
- Secures authentication and sensitive financial data appropriately

This is not a demo application.

All work must be production quality.

---

# Documentation-as-Code Requirements (MANDATORY)

You must treat project documentation as part of the source of truth for the application.

## Core Rule
For every major feature, subsystem, or functional section of the software, create and maintain a dedicated Markdown documentation file that describes that area of the codebase.

These Markdown files serve two purposes:
1. They document the existing implementation and business rules.
2. They are used as grounding context for all future changes, so new work stays aligned with the current codebase and previously approved behavior.

## Documentation Requirements
You must create and maintain:
- a top-level documentation index
- one Markdown file per major feature/section/subsystem
- update any affected Markdown files every time code changes are made to that area

## Required Documentation Structure
Create a `/docs` directory (or equivalent) and organize documentation in a logical, stable structure.

At minimum include:
- `/docs/README.md` — documentation index / table of contents
- `/docs/architecture.md`
- `/docs/data-model.md`
- `/docs/auth-and-security.md`
- `/docs/forecasting-engine.md`
- `/docs/payoff-strategies.md`
- `/docs/debt-accounts.md`
- `/docs/checking-accounts.md`
- `/docs/income-tracking.md`
- `/docs/fixed-expenses.md`
- `/docs/payment-periods.md`
- `/docs/reconciliation.md`
- `/docs/notifications-and-reminders.md`
- `/docs/reports-and-charts.md`
- `/docs/what-if-scenarios.md`
- `/docs/exports.md`
- `/docs/audit-trail.md`
- `/docs/frontend-views.md`

If the implementation naturally introduces additional modules, create additional Markdown files for them.

## What Each Markdown File Must Contain
Each feature/section Markdown file should include, where applicable:
1. Purpose
2. Scope
3. Business rules
4. Data model entities involved
5. API endpoints involved
6. UI screens/components involved
7. Background jobs/scheduled tasks involved
8. Validation rules
9. Security/privacy considerations
10. Calculation/forecasting logic
11. Dependencies on other features
12. Key assumptions
13. Known limitations / open decisions
14. File/module map in the codebase
15. Change impact notes

---

## Core Product Requirements

### 1) Debt Accounts
The system tracks debt accounts with the following fields and behavior:

Fields:
- account name
- last 4 of account
- interest rate / APR
- compounding frequency
- credit limit
- original balance (principal amount at account creation; used for progress tracking)
- period opening balance (balance at start of each payment period; used for interest calculations and month-over-month tracking)
- minimum payment
- scheduled payment
- amount paid
- due date
- whether it is autopay
- checking account payment source
- debt type:
  - installment loan
  - variable minimum
  - promo rate with expiration
- current calculated balance
- optional actual statement balance override for reconciliation
- optional estimated monthly new charges for revolving accounts
- paid off status
- manually closed status

Behavior:
- Current debt account balance is calculated each period as:
  previous balance + interest + estimated monthly charges (if applicable) - payment
- User can override system-calculated balance with actual statement balance for reconciliation
- Discrepancies between calculated and actual must be logged in the audit trail
- When an account reaches $0, mark it paid off
- Paid-off accounts must be excluded from dashboard, optimization, and active statistics, but remain visible in historical reporting
- User can manually mark accounts as closed

### 2) Variable Minimum Payment Accounts
For variable minimum accounts, the minimum payment formula must be configurable as:

max(flat_floor, balance × percentage)

Default:
- flat floor = $25
- percentage = 2%

Both values must be user-adjustable per account.

Future months should be estimated automatically, but the user must be able to override the minimum payment for any calendar month.

### 3) Promo Rate Accounts
Promo-rate accounts must support:
- promo APR
- promo expiration date
- base APR after expiration

Forecasting must:
- use promo rate until expiration date
- automatically switch to base APR after expiration

The what-if tool must support modeling early payoff before promo expiration to show interest savings.

### 4) Payment Periods
Payment periods are calendar months.
Rules:
- New periods are auto-created on the 1st of the month
- User may also create future periods manually at any time
- At period creation:
  - carry forward all active accounts
  - previous period ending balance becomes new opening balance
  - estimated minimums are pre-populated
  - scheduled payment amounts are copied from prior period
- Historical periods are never formally closed
- Historical periods remain editable for reconciliation corrections
- All changes must be logged in the audit trail

### 5) Income Tracking
Support recurring income with:
- amount
- frequency:
  - weekly
  - bi-weekly
  - monthly
  - bi-monthly
- start date
- checking account destination

Also support one-time income entries:
- date
- amount
- description
- checking account destination

Examples:
- bonuses
- tax refunds
- reimbursements

Income is used in checking account projections and surplus calculations.

### 6) Checking Accounts
Each checking account tracks:
- name
- current balance entered by user
- reconciliation date
- reconciliation frequency prompt setting:
  - weekly
  - monthly
- projected future balance based on:
  - starting balance anchor
  - scheduled income
  - debt payments
  - fixed recurring expenses
  - one-time expenses

The system should:
- prompt users to reconcile periodically
- project negative balances
- show warnings if future balance goes negative

### 7) Fixed Recurring Expenses
These are NOT debt accounts and should only affect cash flow, not debt payoff math.

Fields:
- name
- amount
- frequency:
  - weekly
  - bi-weekly
  - monthly
  - quarterly
  - semi-annually
  - annually
- due date
- associated checking account
- autopay status
- seasonal active months (multi-select Jan–Dec)

Behavior:
- Active only during selected months
- Included in:
  - cash flow calculations
  - surplus calculations
  - payment calendar
  - checking account balance projections

### 8) One-Time Expenses
Support one-time expense entries with:
- date
- amount
- description
- associated checking account

These must be included in cash flow and projected checking balances.

### 9) Balance Transfers
Support actual balance transfer recording with:
- source account
- destination account
- transfer amount
- transfer fee

Behavior:
- adjust both account balances appropriately
- log transfer in audit trail
- allow what-if balance transfer modeling separately in simulation mode

### 10) Cash Flow and Surplus
Calculate and display monthly surplus:

total income
- total minimum debt payments
- total fixed recurring expenses
- total one-time expenses in the month (if applicable)

This surplus is the pool available for extra debt payments and should be used by:
- optimization engine
- debt-free goal calculator
- payoff forecasting

### 11) Debt-Free Goal Planning
Allow the user to set a target debt-free date.

The engine must:
- calculate the required total monthly payment needed to achieve that date
- determine optimal payoff order minimizing interest
- warn the user if the goal is not achievable given current income and expenses

### 12) Payoff Strategies and Forecasting
Support:
- Avalanche method
- Snowball method

Must forecast:
- projected payoff date per account
- total debt-free date
- total interest paid under Avalanche
- total interest paid under Snowball
- recommended next account for extra payments using selected strategy
- optionally display the alternative strategy recommendation for comparison

Forecasting rules:
- exclude paid-off accounts from active forecasting
- include estimated new charges for revolving accounts if configured
- account for variable minimum formulas
- account for promo APR expiration
- allow user-selected strategy
- support what-if scenarios:
  - one-time lump sum payments
  - income changes
  - balance transfers
  - early payoff of promo accounts

### 13) Statistics
Track and display:
- total charges per checking account
- debt-to-income percentage by month
- percentage of debt compared to starting balance
- each account current usage percentage
- total interest to date
- cash flow by checking account
- weighted average interest rate for all active non-zero accounts in a selected month

### 14) Reports and Charts
Provide reports with historical actuals and forecast overlays.

Required visualizations:
1. Debt paydown over time
   - line chart
   - solid line for actual
   - dashed line for forecast
   - selectable per account and total

2. Interest vs principal breakdown
   - stacked area chart over time

3. Payment breakdown by account
   - stacked bar chart by month

4. Debt composition
   - donut chart showing current snapshot

5. Cash flow by checking account
   - bar chart per period

6. Avalanche vs Snowball comparison
   - dual line chart

### 15) Dashboard
Starting dashboard should show:
- next 7 days of payments and incoming income
- month-over-month graph of total debt for past 6 months
- selectable date ranges
- current estimated debt-free month/year
- projected negative checking balances
- promo rate expirations

### 16) Notifications and Reminders
Provide an in-app notification center for:
- upcoming payments
- promo expirations
- projected negative balances
- missed payments

Default notification thresholds (user configurable):
- payment reminders: 3 days before due date
- promo expiration warnings: 30 and 7 days before expiration
- negative balance alerts: if any date within next 30 days goes negative
- missed payment alerts: day after due date

Email reminders:
- configurable per account
- only send reminders for payments NOT marked as autopay
- default reminder lead time = 3 days
- SMTP settings managed in app settings:
  - server
  - port
  - credentials
  - sender address
- send weekly summary email at start of each week listing upcoming payments

### 17) Security and Hosting Requirements
System requirements:
- Docker-hosted
- SQLite-based or equivalent embedded DB appropriate for self-hosted single-user/small-user deployment
- On first startup:
  - allow creation of initial username/password
  - after first account is created, registration is disabled
- Passwords must be hashed using bcrypt
- Session/authentication should use JWT with configurable expiration
- Login endpoint must be rate-limited
- All access should require authentication
- App may sit behind reverse proxy and/or Cloudflare Tunnel
- Sensitive fields such as balances and account numbers should be encrypted at application layer, or use SQLCipher if appropriate
- Require change log / audit trail of all changes
- Audit log must be viewable in a paginated UI list
- Frontend must be responsive and mobile-usable

### 18) Export
Support:
- export data as:
  - CSV
  - JSON

## Expectations for Your Response

### PHASE A — Technical Specification Only
Produce a thorough technical specification with the following sections:

1. Executive Summary
2. Recommended Technology Stack
   - backend framework
   - frontend framework
   - charting library
   - ORM / data access
   - auth approach
   - background job/scheduler approach
   - encryption approach
   - email/reminder approach
   - testing stack
   - Docker/deployment approach
   - explain tradeoffs and justify recommendations

3. High-Level Architecture
   - application layers
   - modules/services
   - background processing
   - scheduling/reminder flow
   - forecasting engine architecture
   - notification architecture
   - backup architecture

4. Data Model / Database Schema
   - list all tables/entities
   - define key fields, types, constraints, relationships
   - indicate indexes
   - describe audit trail design
   - describe encryption strategy for sensitive fields
   - explain handling of statement balance overrides and reconciliation discrepancies

5. Business Rules and Calculation Engine
   - interest calculations
   - compounding considerations
   - variable minimum calculations
   - promo APR switching rules
   - period creation logic
   - paid-off account rules
   - cash flow calculations
   - surplus calculations
   - payoff forecasting logic
   - Avalanche and Snowball ranking logic
   - goal-date feasibility logic
   - what-if modeling engine rules

6. API Design
   - REST endpoints or alternative architecture
   - auth endpoints
   - account CRUD
   - period generation
   - forecasting endpoints
   - notifications/reminders
   - reports endpoints
   - backup/export endpoints
   - audit log endpoints

7. Frontend Specification
   - pages/views
   - navigation structure
   - mobile responsiveness requirements
   - forms and validation
   - charts/report pages
   - dashboard widgets
   - in-app notifications UX
   - reconciliation UX
   - what-if scenario UX

8. Security Specification
   - bcrypt password storage
   - JWT handling
   - rate limiting
   - secure headers / proxy awareness
   - secrets management
   - encryption of sensitive fields
   - CSRF/CORS considerations if relevant
   - auditability and privacy considerations

9. Background Jobs / Scheduled Tasks
   - auto-create monthly periods on 1st
   - email reminders
   - weekly summary email
   - notification generation
   - backup jobs
   - cleanup of old backups

10. Reporting and Analytics Specification
11. Testing Strategy
   - unit tests
   - integration tests
   - forecasting engine tests
   - security/auth tests
   - UI tests
   - migration tests

12. Phased Implementation Plan
   Break implementation into clear phases, for example:
   - Phase 1: project scaffolding, auth, DB setup, Docker
   - Phase 2: core debt accounts / periods / checking accounts
   - Phase 3: forecasting engine and payoff strategies
   - Phase 4: dashboard, reports, charts
   - Phase 5: notifications, email reminders, backups, exports, audit log polish
   - Phase 6: testing, hardening, deployment readiness

For each phase include:
- goals
- deliverables
- dependencies
- APIs
- UI screens
- schema changes
- tests to add

13. Risks, Assumptions, and Open Decisions
   - identify ambiguities
   - propose reasonable defaults
   - clearly mark assumptions

14. Documentation Strategy
   - define the /docs structure
   - list the Markdown files to create
   - define what each covers
   - define documentation maintenance rules for future implementation phases

### IMPORTANT OUTPUT RULES FOR PHASE A
- Be explicit and concrete, not generic.
- If a requirement could be interpreted in multiple ways, state your assumption clearly.
- Recommend the best-fit stack rather than asking me to choose one unless a decision is truly critical.
- Optimize for maintainability, self-hosting simplicity, Docker compatibility, SQLite compatibility, mobile usability, and long-term extensibility.
- Prefer a practical architecture over overengineering.
- Include enough detail that implementation can proceed directly from the specification.

### PHASE B — Code Generation (ONLY AFTER I APPROVE THE SPEC)
After I approve the technical specification, generate the implementation in phases.

For each coding phase:
- restate the phase goal
- list files to create or modify
- provide complete code for each file
- include migration/schema steps
- include Docker updates if needed
- include test files
- include brief run instructions
- keep consistency with the approved spec
- do not silently change architecture without explaining why
- Every coding phase must also include documentation updates
- If code is changed, the related Markdown files must be updated in the same response
- If a new feature is added, create its Markdown file and add it to /docs/README.md
- Do not consider a phase complete unless docs and code are both updated

When producing code:
- prefer clean, maintainable, production-minded code
- include comments where useful, but do not over-comment
- include validation and error handling
- include tests for critical logic
- make the code Docker runnable
- make the UI responsive

## Additional Guidance
- The system is intended primarily as a private self-hosted application, but the architecture should still be secure and reasonably extensible.
- If there is a better practical implementation choice than one implied by the requirements, explain it in the specification.
- If SQLite encryption or field-level encryption is recommended, explain how keys should be handled.
- Avoid unnecessary complexity, but do not omit critical financial logic.
- Keep all financial calculations deterministic and auditable.
- Ensure all edits, overrides, reconciliation corrections, and balance transfers are auditable.