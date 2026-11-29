# Debt & Cashflow Tracker — Documentation Index

Documentation-as-code for the manual-entry **Debt & Cashflow Tracker** (`Finance-Tracking`).

## Scope Guardrail

This platform is strictly **manual entry** for balances, debt payments, asset accounts, and scheduled cashflows. No third-party bank-syncing APIs (Plaid, Yodlee, etc.), receipt OCR, or granular spending categorization are included.

## Documents

- [Architecture](architecture.md) — Stack, service layout, OpenAPI contract-first workflow, and Docker runtime.
- [Data Model](data-model.md) — Canonical 6-table SQLite schema, WAL/foreign-key PRAGMAs, and constraints.
- [Auth & Security](auth-and-security.md) — Argon2 password hashing, proxy-aware HTTP-only JWT cookies, registration gating, rate limiting, data export, and cascading account deletion.
