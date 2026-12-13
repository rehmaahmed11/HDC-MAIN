# Implementation report

What actually changed, phase by phase, and the measurement that proves each
claim. This is the companion to [`PRD_WIRING_PLAN.md`](PRD_WIRING_PLAN.md):
the PRD says what should be done, this says what was done and how you can
check it yourself.

The one standing rule for all of it: **no existing feature is removed.** Every
phase below ends with the feature contract reporting *0 removals*, and three
independent nets enforce that (§6).

---

## 1. The starting point

Measured on `d8ec5de`, before any change:

| Fact | Value |
|---|---|
| Routes | 327 |
| Templates | 92 |
| Static assets | 140 |
| SQLAlchemy models | 78 |
| Largest `register()` function | **4,418 lines** (76 nested route functions, one module) |
| Guard present in | 13 of 29 route modules |
| Loans service functions reachable by any route | **0 of ~20** |
| CI wall time | ~17 min 53 s |
| Sidebar | a ~78-line `{% set %}` literal inside `base.html` |

The documentation in the repository said *76 routes / 249 templates / 101
assets*. None of those were true. Nothing had lied; the numbers had been typed
once and never re-measured — which is exactly why §5 replaces them with a
generated inventory.

---

## 2. Phase 1 — legibility without behaviour change

Commit `7457c22`.

### A1. Split the 5,117-line `tool_rental` module

The single module became a package:

| Module | Lines | Role |
|---|---|---|
| `__init__.py` | 95 | registration order + back-compat re-exports |
| `shared.py` | 1,788 | helpers the other modules use |
| `rentals.py` | 1,928 | rental lifecycle |
| `inventory.py` | 1,370 | stock, purchases, tools |
| `pages.py` | 1,110 | dashboards and lists |
| `api.py` | 1,084 | JSON endpoints |
| `money.py` | 975 | payments |
| `audit.py` | 926 | audit trail |
| `transactions.py` | 851 | rentals in/out |

The split was **pure movement**: function bodies were copied verbatim, not
rewritten. Largest `register()` fell **4,418 → 1,226 lines**.

**Proof it did not change behaviour:**

* the URL map is byte-identical — **327 = 327**, diffed rule by rule
  (path, endpoint, methods);
* 318 tool-rental tests plus 92 cross-cutting tests pass;
* the feature contract reports 0 removals.

Two real breakages the split *did* cause, both caught and fixed rather than
papered over:

1. `tests/test_tool_photos.py` monkeypatches `record_tool_purchase` on the old
   module. The package now re-exports it, and `inventory.py` resolves it
   lazily through the package (`_pkg()`), so a monkeypatch still applies.
2. `scripts/seed_tools_rentals_transfers.py` imports `_transfer_source_key`
   from the old module. Re-exported.

### A2. The sidebar as data

The nav literal moved to `hdc/core/navigation.py` as a tuple of dicts.
`base.html` renders the identical structure.

**Proof:** the rendered sidebar is **byte-identical, 10,377 bytes**, before and
after. 13 sidebar tests pin ordering, grouping, role ceilings and
`admin_only` hiding.

### A4. A function-size cap that can only shrink

`scripts/check_function_size.py` enforces 150 lines per function / 600 per
`register()`, with a checked-in allow-list of the existing offenders
(`qa/function_size_allowlist.json` — 58 functions in 27 files at the time).

The allow-list is **shrink-only**: a function that grows fails, and removing an
entry from the list without fixing the function fails. Verified by an
intentional 201-line probe function — exit code 1 — then reverted.

### `previous_app/`

An exact, runnable copy of the pre-change application, so the old behaviour can
always be consulted. It is excluded from compile, layering, feature-contract and
test discovery, so it cannot alter any CI result. See
[`previous_app/README.md`](previous_app/README.md).

---

## 3. Phase 3 — permissions that cannot be skipped

Commit `d53f9e7`.

### B2. Every mutating route declares its access

Before: the money-write guard existed in **13 of 29** route modules. A new money
route could ship with no access decision and nothing would notice.

Now: `hdc/core/route_access.py` declares every mutating endpoint as
`public` / `admin` / `write` — **202 of 334 routes declared**, the rest being
non-mutating reads which `ACCESS_MATRIX` still narrows by role.

Two checks run **at application start-up**:

* a declared-write route whose view contains no access check → `RuntimeError`;
* a declared endpoint that no longer exists → `RuntimeError`.

**Proof the gate works:** the guard was stripped from `hdc_add_project`;
production boot **refused to start and named that route**. Restored, it boots.

**The table cannot drift**, because it is *generated* from the live URL map by
`scripts/gen_route_access.py --write` (idempotent). This matters: the first
draft of the table was hand-written and contained **33 endpoints that do not
exist**. The generator deleted them all.

**15 real security gaps were found and fixed** — routes that mutate data with no
write guard:

`hdc_add_project`, `hdc_edit_project`, `hdc_add_stage`, `hdc_edit_stage`,
`hdc_delete_stage`, `hdc_bulk_add_stages`, `hdc_stage_library`,
`hdc_stage_drawings_upload`, `hdc_stage_drawing_delete`,
`hdc_stage_drawing_replace`, `hdc_estimation`, `hdc_project_estimation_save`,
`hdc_project_estimation_convert`, `hdc_formulas`, and the tool-rental serial
status API. A re-scan now reports **0 unguarded declared writes**.

`tests/test_route_access.py` — 9 cases — pins the table to the URL map, proves
no mutating route is undeclared, and proves the boot gate raises for both
failure modes.

### A1 continued — `projects.py`

`hdc/routes/projects.py` was 1,015 lines behind a **927-line `register()`** of
25 nested routes. It became a package (`projects` / `stages` / `drawings` /
`payments`). URL map still identical — 327 rules, diffed.

This surfaced a latent bug: `drawing_return_url` was defined *inside*
`stages.register()` but called by the drawings module. It is now module-level.

---

## 4. Phase 5 — the feature that existed but could not be reached

Commit `56219bc`.

`hdc/models/loans.py` and `hdc/services/loans.py` were **complete at the
baseline**: roughly twenty public functions covering create, movement,
void/restore, write-off, close/reopen and summary. **No route imported the
service. There was no page.**

Meanwhile the application told operators *"No open loan for X — record it as Y
first (or open it in Accounts → Loans)"* — pointing at a page that did not
exist. That is the precise class of defect the PRD called out: a feature that
exists in the code but not in the product.

Seven routes now exist:

| Route | Purpose |
|---|---|
| `/hdc/accounts/loans` | the loan book — filters, KPIs, derived balances |
| `/hdc/accounts/loans/new` | open a loan (taken or given) |
| `/hdc/accounts/loans/<id>` | one loan: terms, movement history, actions |
| `/hdc/accounts/loans/<id>/movement` | repayment / recovery / drawdown |
| `/hdc/accounts/loans/<id>/close` | close a settled loan |
| `/hdc/accounts/loans/<id>/reopen` | reopen a closed loan |
| `/hdc/accounts/loans/<id>/write-off` | write the balance off |

**Money still moves exactly one way.** Nothing in the new page writes the
ledger: every action calls `services/loans`, which posts through the Cash Flow
register engine — so the day lock, the overdraft block, the idempotency guard
and the audit trail all apply unchanged.

`tests/test_loans_page.py` (10 cases) proves it, including the two that matter:

* opening a loan posts **exactly one** movement and **exactly one** ledger
  entry;
* a repayment reduces the **derived** outstanding balance.

One test initially failed for a good reason: the overdraft block refused a
"loan given" because the test account had no cash. That is the ledger guard
working, so the test now funds the account explicitly rather than weakening the
guard.

The four existing transaction types (`loan_taken`, `loan_given`,
`loan_repayment`, `loan_recovery`) are untouched — this is an additional way in,
not a replacement.

---

## 5. Phase 4 and 7 — the design system, and numbers that stay true

Commit `b30e387` and this one.

### C1/C2 — one interface vocabulary

`templates/hdc/shared/_ui.html` defines five macros once: `empty_state`,
`list_card`, `form_card`, `field`, `status_badge`.

**Additive only.** The file defines macros and nothing else, so importing it
changes no page. A page that never imports it renders exactly as before.
The Loans page is the first adopter and still renders identically.

`status_badge` ends a real drift: "open" was five different colours across five
pages. `field()` binds every label to its input with `for`/`id` — the
accessibility rule pages kept breaking.

### C4 — design tokens

`hdc.css` already owned the *colour* half of the system. `static/hdc/css/tokens.css`
adds the missing axes — spacing, radius, type scale, elevation, motion — so pages
stop hard-coding `padding: 14px`.

Additive by construction, and the test asserts it: the file must not restyle a
single existing class. It also deliberately does **not** redeclare
`--hdc-topbar-h` / `--hdc-page-pad`, which `responsive.css` owns; a second,
differently-valued copy would be read by nothing today and become a trap later.

### C5 — accessibility as a baseline

Applied globally rather than per page: a `:focus-visible` ring on every
interactive element (invisible to mouse users), a screen-reader utility, and a
`prefers-reduced-motion` block that zeroes animation durations for anyone who
has asked for less motion.

### E4 — a living inventory

`scripts/gen_inventory.py` measures the live application and writes
`qa/inventory.json`: routes with their access declaration, models with their
table, templates, assets, JS, and every `HDC_*` env var the code reads.

**It is generated, never typed**, and it is deterministic — two runs are
byte-identical — so a release can diff last release's inventory and trust that a
difference is a real change. `tests/test_inventory.py` (7 cases) pins both
properties by comparing the recorded routes and templates against the live url
map and the real filesystem.

Current totals:

| Fact | Before | Now |
|---|---|---|
| Routes | 327 | **334** (+7 loans) |
| Declared for access | 0 | **202** |
| Unguarded declared writes | 15 found | **0** |
| Templates | 92 | **144** |
| Models | 78 | **92** |
| Static assets | 140 | **79 files / 2.6 MB** |
| JS modules | — | **21** |
| Largest `register()` in `tool_rental` | 4,418 | **1,226** (`rentals.py`) |
| Reachable loan functions | 0 | **7 routes / ~20 functions** |

---

## 6. The three anti-loss nets

Nothing above can silently remove a feature, because three independent checks
would fail:

1. **Feature contract** (`scripts/check_feature_contract.py`) — freezes routes,
   models, templates, assets and CLI entry points. A removal fails CI. Additions
   are listed explicitly and must be justified in the PR.
2. **Navigation contract** (`tests/test_navigation_contract.py`) — every
   non-API page route must be reachable from the navigation or be listed as
   intentionally unlinked. A page cannot be born unreachable.
3. **`previous_app/`** — a runnable byte-copy of the pre-change application, so
   the old behaviour can always be compared.

Plus the **URL-map diff** used during every refactor: 327 = 327, every path,
endpoint and method compared. During Phase 3/5 it proved 0 routes removed and
exactly 7 added.

---

## 7. What remains

Honest list of what this report does **not** claim:

| Item | State |
|---|---|
| B1 `unit_of_work` + advisory lock | Not started — the PRD's own highest-risk item |
| B3 Alembic baseline | Not started; needs the rehearsal on a DB copy the PRD requires |
| B4 pinned lockfile | Not started |
| D5 `/healthz` | Not started |
| C3 inline scripts → `static/hdc/js/pages/` | Not started |
| E1 production environment gate | Blocked: branch protection API returns 403 in this environment |
| E3 CI ≤ 8 min | Not started; still ~18 min |
| Migrating existing pages to `_ui.html` | Deliberate: opportunistic only, per the PRD |

Every row is a real gap, not a deferral of something claimed done.

---

## 8. How to verify any of this yourself

```bash
# the promise that nothing was removed
python scripts/check_feature_contract.py

# the permission table matches the app, and every write is guarded
python scripts/gen_route_access.py          # exits non-zero on drift
python -m unittest tests.test_route_access

# the design system is additive
python -m unittest tests.test_design_system

# the loans page actually posts money correctly
python -m unittest tests.test_loans_page

# the inventory is measured, not typed, and deterministic
python scripts/gen_inventory.py
python -m unittest tests.test_inventory

# architecture still acyclic, size still capped
python scripts/check_layers.py
python scripts/check_function_size.py
```

Every one of them is a step in `.github/workflows/ci.yml`, so none of these
claims depends on anyone remembering to run them.
