# CRUD and data-integrity review — 2026-11-28

## Scope and limitation

This checkout contains no business SQLite database. Therefore this review verifies code paths, isolated test records, and detection tooling; it does **not** establish that production has no orphans or stale data. No automatic cleanup was attempted. Archived/void history is not garbage and must not be deleted just because it is inactive.

## Fixed

- Supplier API partial updates: omitted phone/status now preserve existing values instead of clearing the phone or silently reactivating an inactive supplier. Explicit empty phone still clears it.
- Material API partial updates: omitted unit/status retain their values instead of becoming KG/active.
- Repeat material creation (get-or-create) through web/API: omitted unit/category no longer overwrite existing master data. API responses reflect the retained category.
- Unit changes on materials with purchase/delivery/usage history are rejected on both web/API create-existing and edit routes. Voided history counts because it may be restored. The guard uses the existing unscoped integrity-query mechanism so hidden history cannot be bypassed. This prevents historical quantities from being relabelled without conversion. Existing labels/names remain editable; use a separate material for a different unit.
- Wage-rate form prefills the selected wage type's rate, preserving decimals instead of selecting the first nonzero rate and truncating it. Added input guidance about units, effective dates, and posted history.
- Wage-rate updates reject invalid types, invalid/missing dates, negative and non-finite amounts before writing history.
- Material edit form explains why transaction-backed units cannot change.

## Read-only audit utility

```sh
python scripts/audit_data_integrity.py --db /absolute/path/to/hdc_erp.db
```

Requires only Python's standard library. Opens an existing SQLite database with `mode=ro` and `query_only=ON`; reads within a transaction; does not import the application, seed data, run migrations, or repair anything.

Checks:
- All declared foreign keys via SQLite `foreign_key_check`.
- Project/stage mismatches across HDC tables containing both references.
- Purchase/material mismatches across tables containing both references.
- Missing source rows for known account-transaction source types (expenses, owner receipts, purchase-paid and common labour postings).
- Active account postings whose known source row is void.

JSON output includes affected tables and row IDs (sampled for grouped checks). Exit status: 0 no findings within these checks; 1 findings; 2 audit could not complete. Missing/unrecognized databases fail rather than creating a new database. Review findings against accounting history and back up before any manual repair. Unknown polymorphic source types and arbitrary cached/derived values are not comprehensively audited.

## Verification

Broad targeted run: **272 tests passed** across CRUD integrity, reconciled business acceptance, cross-module deletion safety, purchase API validation/categories, worker-party sync, labour, accounts reconciliation, cashflow register, shared expenses, tool CRUD, parties/project links and template hygiene.

After final repeat-create preservation and audit-detector additions: **55 tests passed** in the CRUD integrity, purchase category and API validation suites. These overlap the broad run; counts are not additive.

New regression cases cover omitted-vs-explicit-empty fields, repeated material submission, stock-unit edit rejection with active and void history, rate form precision/validation, clean new databases, deliberately injected FK orphans/scope mismatches/missing source records, and active postings from void sources.

`git diff --check` passed.

## Remaining review areas

This is not certification of every CRUD operation or a visual browser audit. A live database audit is still required. Name-based party matching/renames, effective-dated wage changes from the general worker editor, and all polymorphic source types merit a separate compatibility review before automatic repair or schema changes. No financial history was rewritten to make tests pass.
