# Blank-app workflow QA — 2026-11-28

## Change

Added the dashboard **Start here: setup & daily entry guide**, expanded when there are no projects and collapsible thereafter. It links to existing forms rather than implementing duplicate posting logic. Links use the existing page-permission helpers (write for entry/setup, read for reports/ledgers).

The guide explains:
1. Parties and party categories; cash/bank accounts and opening balances.
2. Projects, then stages (a stage is required for site expenses).
3. Separate expense categories, material categories/units, suppliers, trades and workers/rates.
4. Purchase → delivery → usage; timekeeping → wages/payable → payment; subcontract assignments; dedicated site/office/personal/shared/tools workflows.
5. Money posting and ledger/report review, including avoiding duplicate payments.

Category creation alone is explicitly distinguished from a financial entry. Seeded accounts/categories should be checked before adding duplicates. Setup is guidance, not an enforced global wizard: independent modules remain usable.

## Verification

Ran against temporary SQLite databases, not live business data:

```sh
PYTHONPATH=.:tests .venv/bin/python -m unittest \
  test_blank_app_workflow test_business_acceptance test_usability_upgrades \
  test_integration_flow_fixes test_purchase_categories_and_supplier_sites \
  test_party_categories test_expense_categories_js test_purchase_api_validation \
  test_new_transaction_form test_security_boundaries -q
```

Result: **107 tests run, 106 passed, 1 skipped**, no failures/errors.

New tests verify the guide opens for an empty install, all displayed admin guide links resolve successfully, denied links are hidden, and a custom expense category appears in the entry form and persists on an expense linked to a newly created project/stage. That scenario sets a cash opening balance before spending. The guide remains available but collapsed after project creation.

Existing suites cover reconciled business posting across labour/materials/subcontracts/expenses/accounts, category/supplier/site integration, party-category lifecycle, transaction forms, input validation and security boundaries.

## Limits

This is targeted server-rendering/HTTP/service QA, not certification of every app option. No interactive browser visual, mobile, or complete click-through audit was performed. One optional JavaScript harness was skipped because its optional DOM dependency was unavailable. No production records were created or changed. No financial engine changes were needed for the tested workflows.
