# Seeded workflow retest — 2026-11-28

## Results

| Verification | Result |
|---|---|
| Complete discovered Python suite, including optional JS harness tests | 1,224 passed, 0 failures, 0 skipped |
| Seeded full-business HTTP scenario | 197/197 checks passed |
| GET-route crawl with seeded records | 202 routes, no server errors |
| Read-only orphan/scope/source audit | 93 HDC tables, no findings |
| SQLite integrity and foreign keys | integrity_check = ok; no FK violations |
| Accounts reconciliation | no orphan transactions/sources, void mismatches, duplicate-active or group-inconsistency findings |
| After test-dependency patch | 157 relevant tests passed; 197/197 end-to-end checks passed again |
| npm audit after patch | 0 reported vulnerabilities |

The full suite completed in approximately 15.6 minutes. Its tests use their own isolated fixtures; the retained end-to-end database is an additional integrated scenario, not the single shared database for every unit test.

## Seeded records

Retained QA database: `instance/seeded-workflow-qa-verified/e2e.db` (Git-ignored).

The scenario creates two projects and three stages, three workers, wage/timekeeping and payroll records, subcontractor attendance/payments, two suppliers and two purchase orders, five deliveries, three material-usage records, expenses, office costs, tools/rentals/returns/payments, owner receipts, cash/bank transfers and cashflow entries. Final state includes 23 account transactions, as well as intentionally voided history exercised by lifecycle tests. Full per-table counts are in `e2e-results.json`.

Records are primarily seeded through real form/API routes rather than inserting a finished ledger directly. The scenario tests edit, void/restore, rejected overdrafts and locked-period posting, balance changes, project cost totals, reports and exports.

No existing or production database was modified. The retained database uses fixed test credentials: it is QA-only and must not be deployed or publicly exposed.

## Reproduce

```sh
npm ci --prefix tests --ignore-scripts
PYTHONPATH=.:tests .venv/bin/python -m unittest discover -s tests -p 'test_*.py' -q
.venv/bin/python tests/e2e_full_app.py --output-dir instance/new-seeded-qa
.venv/bin/python scripts/audit_data_integrity.py --db instance/new-seeded-qa/e2e.db
```

The explicit output directory must not exist. The end-to-end runner refuses to reuse an existing directory, protecting previously created databases. Without `--output-dir`, it uses a new temporary directory. It writes `results.json` and `integrity.json` alongside its seeded database.

## Dependency finding

Installing the previously optional DOM test dependencies exposed npm advisories in the test-only transitive dependency `undici` 7.30.0. Updated its lockfile resolution to compatible patch 7.30.2. `npm audit` then reported zero vulnerabilities. Re-ran 157 affected/relevant tests and the integrated scenario after the patch. No production dependency changes were made.

## Evidence and limitations

- `summary.json`: suite and scenario results.
- `e2e-results.json`: individual scenario checks and final table counts.
- `integrity.json`: read-only audit result.

Passing route crawls mean no server exceptions, not that every route returned 200: routes requiring specific parameters may legitimately reject a request. Tests do not replace an interactive visual/mobile browser audit or an audit of the real production database. The integrity checker covers declared foreign keys and its documented source/scope checks, not every possible business inconsistency.
