# RunBunny PSA/CRM Agent Instructions

This repository contains the source code for the GreenBrickSoftware Finance-Tracking application.

All AI coding agents must follow these instructions without exception.

# Continuous Improvement Rules

When a human corrects an agent mistake:

1. Record the mistake in LESSONS_LEARNED.md.
2. Increment occurrence count if similar issue already exists.
3. Add root cause analysis.
4. Add prevention guidance.

When occurrence count reaches 5:

1. Create a new permanent rule.
2. Add the rule to AGENTS.md.
3. Reference originating lesson ID.
4. Mark lesson status as PROMOTED TO RULE.

Agents must check:

- AGENTS.md
- LESSONS_LEARNED.md
- COMMON_MISTAKES.md

---

# Promoted Rules

Permanent rules created from lessons that reached 5 occurrences.

## Propagate every decision before handing off

- Any of these is a decision: a product-owner decision (HD), an architect or management ruling, an accepted ADR or amendment, or a review fix that changes behaviour.
- The agent recording a decision greps the governing and phase documents for its subject, its gap ID, and the words "pending", "Proposed", "confirm" and "issue for management".
- The same change updates every document, checklist, schema or test that the decision makes stale. Where the agent does not own a stale line, the report names the file and line for its owner.
- A review fix that changes behaviour described in an ADR, the plan or an operator checklist updates that text in the same pass, or names it as above.
- No approval request goes forward while a decided item still reads as open.

## Prove every gate fails on the violation it names

- Every validation rule, lint rule, parity test, CI step, infrastructure or pipeline test, and refusal path ships with a recorded mutation and the failure it caused.
- Tests vary the input class:
  - `null`, `""`, whitespace-only, `[]`, nested and dotted keys;
  - a trailing newline;
  - multi-line text;
  - a legitimate value of each allowed type.
- A refusal test asserts that the refused action had no effect, not only its status code.
- A gate on where a run or request came from is tested on every dimension of the source.
- A document claim such as "CI enforces X" cites the step that does it, and the reviewer runs it.

---

# Primary Project Specification

The authoritative detailed specification is:

`MASTER_PROJECT_SPECS.md`

All agents must read `MASTER_PROJECT_SPECS.md` before beginning work.

If product conflicts exist:

1. `PRODUCT_REQUIREMENTS.md`
2. `MASTER_PROJECT_SPECS.md`

Those two take precedence over implementation. Phase sequence and gate numbers come from `PROJECT_PHASES.md`.

---

# API FIRST RULE

No functionality may be implemented until:

1. OpenAPI specification exists
2. OpenAPI specification validates successfully
3. Request schema exists
4. Response schema exists
5. Permission requirements exist
6. Error definitions exist

Code implementation is forbidden before API definition.

---

# SOURCE OF TRUTH

Order of authority:

1. `PRODUCT_REQUIREMENTS.md`
2. `MASTER_PROJECT_SPECS.md` (PRD wins on product conflict)
3. Accepted Architecture Decision Records
4. Documentation located under `/docs`
5. OpenAPI Specification
6. Database Migrations
7. Domain Services
8. UI

UI is never the source of truth.

Process, phase order, and gates G1–G12: `PROJECT_PHASES.md`.

---

# BUSINESS LOGIC LOCATION

Business logic belongs in:

- Domain Services
- Application Services

Business logic must NOT exist in:

- Controllers
- Routes
- UI Components
- Views
- Javascript

---

# CONTRACT RULES

Contracts are versioned.

Never overwrite:

- Active contracts
- Historical contracts

Changes create a new contract version.

---

# FINANCIAL DATA RULES

Never modify:

- Finalized invoices
- Historical payments
- Historical invoice line items

Use:

- Credit Memo
- Void
- Adjustment

instead.

---

# HOURS TRACKING RULES

Hours use an append-only ledger.

Never directly update balances.

Always calculate balances from transactions.

Transaction types:

- Allocation
- Usage
- Adjustment
- Rollover
- Expiration
- Reversal

---

# PROPOSAL RULES

Every proposal send creates:

- New proposal version

Never modify:

- Sent proposal
- Signed proposal

---

# SECURITY

Never:

- Store secrets in source code
- Disable permission checks
- Disable audit logging
- Disable validation

Always:

- Validate input
- Authorize requests
- Audit important actions

---

# DATABASE RULES

PostgreSQL only.

All changes through migrations.

No manual schema edits.

Every migration must:

- be reversible
- be tested

---

# API RULES

All API endpoints:

- RESTful
- OpenAPI documented
- Authenticated
- Authorized
- Tested

All APIs:

Base Path:

/api/v1

---

# TESTING RULES

Required:

- Unit Tests
- Integration Tests
- API Contract Tests

New functionality without tests is incomplete.

---

# END-OF-PHASE RUNTIME VERIFICATION

Before a phase may close, the coordinator or developer must boot the local Docker stack and verify it.

Required on every implementation phase (Phase 2+). Required on Phase 0/1 only when Docker or runtime artifacts were added in that phase.

1. `docker compose up --build` (Docker is installed locally).
2. Confirm the app container stays up and publishes the expected host port (default `8080`).
3. Verify `GET /api/v1/health/live`, `GET /api/v1/health/ready`, and `GET /api/v1/health/database`.
4. If the phase changed a web interface, open the affected pages in a browser and confirm the change is visible and functional.
5. Record the result in `docs/phase-N/RUNTIME_BOOT.md`.

A failed boot or failed UI check is **BLOCKED**. Do not proceed to the next phase.

This rule originates from the Phase 2 close without a successful local `docker compose up`.

---

# INTEGRATIONS

All integrations must use adapters.

Never place vendor-specific code into domain services.

Supported today:

- Stripe
- QuickBooks
- SharePoint
- DocuSign
- SMTP2GO
- EntraID

Future integrations:

- GitHub
- Azure Billing
- Teams
- Outlook

Must remain pluggable.

---

# WHEN UNSURE

Never assume.

Document assumptions.

Create:

/docs/adr

Architecture Decision Record.

