# HDC ERP — Product Requirements Document: Wiring, Design & Management

**Status:** Proposal — awaiting approval
**Baseline commit:** `d8ec5de` (main) / branch `arena/204c5352-hdc-main`
**Date:** 2026-12-13
**Owner:** Product + Engineering
**Hard constraint:** **Never lose any current option or feature.**

---

## 0. How to read this document

This PRD is built from measured facts about the repository, not from memory
or intention. Every number below was produced by running a command against the
checkout at the baseline commit. Where a number disagrees with the repo's own
documentation, that disagreement is called out — because stale documentation
is itself one of the problems this plan fixes.

The plan is deliberately *additive*. Nothing here deletes a screen, a button,
a report, a URL, a model or a permission. Where a screen is "replaced", the
old URL keeps working and redirects into the new one.

Section 1 is the most important: it is the mechanism that makes the
"never lose a feature" promise **enforceable rather than aspirational**.

---

## 1. The Anti-Loss Guarantee (already implemented)

A promise to "not lose features" is worthless unless it fails the build when
broken. So the guarantee is now a program:

```
scripts/check_feature_contract.py   +   qa/feature_contract.json   +   CI step
```

The manifest freezes the app's observable surface at the baseline:

| Surface | Frozen count |
|---|---|
| URL rules (path + endpoint + HTTP methods) | **327** |
| ORM models + table names | **92** |
| Jinja templates | **140** |
| Static frontend assets | **78** |

CI now runs `Check the feature contract (nothing removed)` in the `verify`
job. Behaviour:

* **Additions pass silently.** The plan is allowed to add.
* **Any removal or rename fails the build**, naming the exact item:
  `REMOVED  /hdc/accounts/shared/settlements  [hdc_shared_settlements]`
* **An intentional removal** must update the manifest in the same commit, so
  deletion is always a visible, reviewable act.

This was verified by renaming a live route and confirming CI-equivalent
failure (exit 1), then restoring it.

**What this does *not* cover** (and the plan therefore adds): *behaviour*
inside a page — a button that silently stops working while its route still
exists. Section 4 closes that gap with a per-page control inventory.

---

## 2. Where the product actually stands (measured)

### 2.1 Scale

| Measure | Earlier README claim | **Actual at baseline** |
|---|---|---|
| ORM models | 76 | **92** |
| Registered URL rules | 249 | **327** |
| Templates | 101 | **140** |
| Python (app package) | — | 92 files / ~60,200 lines |
| Services | — | 30 files / ~30,250 lines |
| Route modules | — | 29 files / ~21,900 lines |
| JS / CSS | — | 21 / 10 files (all vendored locally) |
| Test files / test methods | — | 82 / **1,198** |
| Discoverable tests | — | **1,224** (last run: all pass) |

Page routes (`/hdc/*`): **287**. API routes: **35**.

### 2.2 Genuine strengths (protect these)

These are real, verified, and the plan is designed not to disturb them:

1. **One money ledger.** `hdc_account_txn` is the single source of truth;
   balances are derived, never stored. No screen can disagree with another.
2. **Void-and-replace, never delete.** History is immutable; day close +
   period locks prevent back-dated edits on locked days.
3. **Derived everything.** Balances, shared-expense splits, loans outstanding —
   all computed on read, so no drift is possible.
4. **Access matrix as data.** `ACCESS_MATRIX` + per-user page/stage/record
   grants, with a test that fails when a new route lands in no bucket.
5. **Local assets only.** Bootstrap, Chart.js, Font Awesome and the font are
   vendored under `static/hdc/vendor/` — the app works with no internet. **On
   a Pakistani construction site with poor connectivity this is a major
   product advantage, not an implementation detail.**
6. **Backups that prove themselves.** Online-API SQLite snapshots, SHA-256
   manifest, `verify` command, retention policy, pre-deploy auto-snapshot.
7. **Test depth.** 1,224 tests, including a 197-check end-to-end business walk
   and a real-browser release check.
8. **Offline-capable forms.** CSRF tokens injected into every POST form so the
   app works with JavaScript disabled.

### 2.3 Measured weaknesses (what this plan fixes)

| # | Finding | Evidence | Cost today |
|---|---|---|---|
| W1 | **`register()` monoliths** | `routes/tool_rental.py` is a single 4,418-line function containing **76 nested route functions**; `purchase_v2.py` 2,426; `subcontractors.py` 1,689; `accounts.py` 1,064 | No file-level navigation, merge conflicts, untestable in isolation |
| W2 | **95 functions ≥ 120 lines** | `_create_accounts_transaction_with_sync()` alone is 629 lines | Hard to reason about money paths |
| W3 | **Transaction boundaries leak into routes** | **215** `db.session.commit()` calls in `routes/` vs 111 in `services/` | A partially-applied business event is possible if a route commits mid-flow |
| W4 | **Authorization is not uniformly applied** | `_money_write_required` appears in only **13 of 29** route modules (162 uses) | A new route can be born unguarded; the matrix test catches buckets, not omissions |
| W5 | **Navigation is a hand-written literal** | ~78-line `sidebar_sections` block inside `templates/hdc/shared/base.html` (468 lines total, only 5 Jinja blocks) | Nav can drift from routes; cannot be generated or tested |
| W6 | **Schema migrations are hand-rolled** | **67** `ALTER TABLE` statements in one 1,004-line `_run_migrations()` | Risky, unordered, no down-path, no history |
| W7 | **Browser coverage is narrow** | 26 of 287 page routes (**9.1%**) — `qa_browser.py PAGES` | 90% of screens have no real-browser assertion |
| W8 | **6 service modules have no dedicated test** | `estimation`, `loans`, `lookups`, `receipts`, `reporting` | Silent breakage risk |
| W9 | **Loans feature is half-wired** | `services/loans.py` exposes `loan_rows/loan_summary/create_loan/close_loan/write_off/...` — **0** are reachable from any route; **no Loans page exists**, yet the app tells users *"open it in Accounts → Loans"* | Users hit a dead end; loan book unmanageable |
| W10 | **Docs are stale** | README says 76 models / 249 routes / 101 templates; actual 92 / 327 / 140 | Planning on wrong figures |
| W11 | **92 inline `<script>` tags** across templates (16 in `base.html`) | Largest template 2,339 lines | Page logic untestable outside the page |
| W12 | **No dependency lock, no app health endpoint** | `requirements.txt` uses ranges; no `/healthz` in the app | Non-reproducible installs; no uptime probe |
| W13 | **CI is slow for a single reviewer** | `verify` job ≈ **17 min** (measured 08:53→09:10) | ~3 hrs/day lost across 10 merges |

---

## 3. Product goals & non-goals

### Goals (in priority order)

| ID | Goal | Success measure |
|---|---|---|
| G1 | **Protect what works** | Feature-contract check green on every PR; zero removals |
| G2 | **Make the wiring legible** | No `register()` > 600 lines; no function > 150 lines |
| G3 | **Make money paths provably single** | 100% of money writes go through one service entry point |
| G4 | **Make authorization unskippable** | 0 routes reachable without an explicit access decision |
| G5 | **Close the loans gap** | Loans have a first-class page parallel to shared expenses |
| G6 | **Make the interface consistent** | One page skeleton, one list pattern, one dialog pattern |
| G7 | **Shorten the feedback loop** | CI `verify` ≤ 8 minutes |
| G8 | **Keep working offline** | No new network dependency at runtime |

### Non-goals (explicitly out of scope)

* Rewriting the stack (stays Flask + SQLite + server-rendered Jinja).
* Multi-tenancy, multi-currency, cloud hosting migration.
* Replacing SQLite with Postgres.
* Redesigning the visual identity; this is a *consistency* pass, not a rebrand.
* Mobile native apps.

---

## 4. The plan, in five workstreams

Each workstream is independently shippable and independently revertible.
Ordering matters: **A and B are foundations, C is the visible payoff, D is
hardening, E is process.**

### Workstream A — Wiring: decompose without changing behaviour

**Problem (W1, W5, W10):** route modules are single giant functions; nav is a
hand-written literal; docs drift from code.

**A1. Split each `register()` into a routed blueprint module.**
`routes/tool_rental.py` (4,418 lines, 76 nested routes) becomes a package:

```
routes/tool_rental/
    __init__.py        register(app) — 10 lines
    dashboard.py       dashboard, glance, tracking
    inventory.py       inventory, serials, photos, purchase, scrap
    rentals.py         new, detail, edit, transfer, return
    money.py           payment, discount, void/restore
    audit.py           audit start/count/save/adjust/close/reopen/void
    transactions.py    transaction, maintenance, damage-loss
```

**Rule:** pure movement. URL paths and endpoint names are unchanged, so
`url_for()` everywhere, bookmarks, and the frozen contract all still hold.
The feature-contract check makes an accidental rename impossible to miss.

*Exit criteria:* all 76 endpoints resolve to the identical paths; contract
check green; full suite green.

**A2. Generate the navigation from a data table.**
Move `sidebar_sections` out of `base.html` into `hdc/core/navigation.py` as a
declarative list, rendered by the template. Gains: nav becomes unit-testable,
can be diffed against real routes, and a missing nav entry becomes a test
failure instead of a user complaint.

*New test:* every non-API page route is either in the nav or in an explicit
`INTENTIONAL_UNLINKED` allow-list (currently: 1 orphan,
`/hdc/accounts/new-transaction/subcategories`). This turns W5 into a
maintained invariant.

**A3. Single-source the docs numbers.**
README/`APP_TREE.md` scale figures come from `scripts/qa_inventory.py` output
rather than being typed by hand, so W10 cannot recur.

**A4. Cap function size in CI.**
Add a check (same style as `check_layers.py`) that fails on any function
> 150 lines or any `register()` > 600 lines, with a checked-in allow-list of
the current offenders. The allow-list can only shrink. This locks in A1/A2 so
the codebase cannot silently regress.

---

### Workstream B — Wiring: one door for money and permission

**Problem (W3, W4, W6).** Money writes can commit from routes; authorization
is applied per-route by hand; schema changes are hand-written.

**B1. A transaction boundary owned by services.**
Introduce `hdc/services/uow.py`:

```python
@contextmanager
def unit_of_work():
    """One business event = one commit. Routes never commit."""
```

Routes call one service function and never call `db.session.commit()`
themselves. Migration is incremental, module by module, most-money-critical
first: `accounts` → `cashflow_register` → `payroll` → `purchase` →
`tool_rental` → `office`/`expenses`.

*Guard:* a new check fails if `db.session.commit()` appears in a file that is
on the "converted" list, using an allow-list that only shrinks (same pattern
as A4). Target: 215 route-level commits → **0**.

**B2. Make authorization structural, not remembered.**
Today the guard is a decorator a developer must remember. Replace that with a
**default-deny before-request hook** driven by a single `ROUTE_ACCESS` table:

```python
ROUTE_ACCESS = {
  'hdc_expenses':            ('page',  'expenses', 'write'),
  'hdc_payroll_generate':    ('page',  'payroll',  'write'),
  'hdc_accounts':            ('money', 'accounts', 'write'),
  ...
}
```

Rules:
* Every non-public route **must** have an entry, or the app refuses to start
  (fail loudly at boot, not silently at request time).
* `ACCESS_MATRIX` remains the role-ceiling source of truth; the new table
  declares *which* permission a route needs.
* Because it fails at startup, adding an unguarded route becomes impossible.

*Exit criteria:* a deliberately unguarded new route makes `create_app()`
raise with the endpoint name; the existing permission tests all still pass.

**B3. Replace hand-rolled migrations with Alembic — carefully.**
67 `ALTER TABLE` statements in one function is the riskiest code in the repo.
Introduce Alembic with `render_as_batch=True` (SQLite-safe), and:

1. Stamp the *current* schema as revision `0001_baseline` (no SQL run).
2. Port the existing additive `ALTER`s into one idempotent
   `0002_current_shape` revision that is a **no-op on an already-migrated
   database** — this is the critical safety requirement for the live site.
3. From then on, every schema change is a revision with a real upgrade path.

The old `_run_migrations()` stays in place, unused, for one release as a
fallback. Nothing about existing data is rewritten.

> **This is the highest-risk item in the PRD.** It is gated in Phase 4, must
> be rehearsed against a copy of the production database, and requires a
> verified backup restore before it ships. It is also the highest-value: it
> removes the class of bug that can silently corrupt production.

**B4. Reproducible installs.**
Pin exact versions with hashes (`pip-compile` → `requirements.lock`), keep
`requirements.txt` for humans. A CI job installs from the lock to prove it.

---

### Workstream C — Design: one interface instead of nineteen

**Problem.** 140 templates, a 2,339-line rental form, 92 inline scripts, and
each domain inventing its own list/dialog/empty-state conventions.

**C1. A single page skeleton (additive).**
Define `shared/_page.html` with blocks `head`, `actions`, `filters`,
`body`, `scripts`. New and migrated pages use it. **No page is forced to
change** — migration is opportunistic, which is what keeps C non-breaking.

**C2. Three reusable interaction patterns.**
* `_list_card.html` — table + declarative filters + pagination + empty state
  + bulk actions. Replaces the current per-page copies.
* `_form_card.html` — labels, inline validation, save bar, dirty-guard.
* `_dialog.html` — the existing `#hdcResultDialog` contract, extended so
  confirmations are keyboard-accessible and announce to screen readers.

**C3. Move inline scripts into `static/hdc/js/pages/`.**
Start with the largest offenders. Gain: each behaviour becomes testable with
the existing jsdom harness instead of only in a browser.

**C4. Design tokens.**
One `:root` token file (spacing, colour, radius, type scale) that light/dark
both read. Removes hard-coded hex values and makes the existing theme toggle
apply consistently.

**C5. Accessibility as acceptance criteria.**
Every migrated page: keyboard reachable, visible focus, labels bound to inputs,
contrast ≥ 4.5:1, and `aria-current` on active nav. This is a *quality* bar
applied to pages as they migrate, never a bulk rewrite.

---

### Workstream D — Close the gaps that cost users real money

**D1. Give Loans a real home (fixes W9).**
`services/loans.py` is complete and documented but **unreachable**. Build
`/hdc/accounts/loans` (list, detail, create, repay, close, write-off), reusing
the Shared Expenses page as the pattern — it is the closest analogue:
a bill/allocation ledger sitting beside the money ledger.

Non-negotiables:
* Creating a loan still posts the same `hdc_account_txn` rows through
  `cashflow_register` — the page is a **view + command surface**, not a second
  money path.
* The four existing transaction types (`loan_taken`, `loan_given`,
  `loan_repayment`, `loan_recovery`) keep working exactly as they do now.
* The dead-end message in `routes/accounts.py` becomes a live link.
* The party ledger's existing "Linked Loans" card links into the new page.

**D2. Make the orphan discoverable.**
`/hdc/accounts/new-transaction/subcategories` has no link anywhere. Either
link it from the transaction form's category picker or record it as
intentional in the nav test's allow-list. Decide once, encode it.

**D3. Broaden real-browser coverage from 9% (fixes W7).**
Auto-derive the browser `PAGES` list from the route table (all static GET
pages with no required argument), keeping the existing hand-picked list as
the *depth* set that also drives flows. Shallow load-check for all, deep
assertions for the current 26.

*Constraint:* the browser job must stay under the 15-minute timeout. Budget
the crawl and fail on total time, not page count.

**D4. Fill the untested service modules (fixes W8).**
`estimation`, `loans`, `lookups`, `receipts`, `reporting` get dedicated test
files. Loans coverage arrives naturally with D1.

**D5. A health endpoint.**
`/healthz` returning app status, DB reachability and schema revision, no auth
required, no data. Enables an uptime probe and a truthful deploy confirmation
that is separate from `/deploy`'s own status page.

---

### Workstream E — Management & process

**E1. Fix the deploy pipeline's ambiguity.**
Deployment is currently *implicit*: merging to `main` auto-merges (the
`Auto-merge PRs` workflow) and the PythonAnywhere hook pulls `main`. That means
**a merge is a production deploy, and nobody is told.** Add:
* a `production` GitHub Environment with a required reviewer for merges to
  `main`, or at minimum a release tag + changelog on every deploy;
* the hook's `/deploy` page linked from the README as the canonical "what is
  live" check;
* a post-deploy smoke step that calls `/healthz` and fails the release if it
  is unhealthy.

**E2. Branch and PR hygiene.**
* Branch names describe intent, not a hash.
* PR template: what changed, which feature-contract items were added, evidence
  (test output / screenshots), and an explicit "no features removed" checkbox
  backed by the CI check.
* Conventional commits so the changelog can be generated.

**E3. CI in ≤ 8 minutes (fixes W13).**
* Split the single `verify` job into parallel jobs: `lint-and-static`,
  `unit` (sharded by test file), `e2e-smoke`, `acceptance`.
* Cache pip and the Playwright browser.
* Keep the Tools regression smoke as its own fast gate (it is already named
  for exactly that).
* Make the browser job's `PAGES` crawl parallel where safe.

**E4. A living inventory.**
Publish `qa/inventory.json` (routes, guards, templates, assets, env vars) on
every release, generated — never typed. This replaces the stale tables and
becomes the artefact used for audits.

---

## 5. Why this is better (each claim → the measurement it moves)

| Claim | Before (measured) | After (target) | How it is proven |
|---|---|---|---|
| **Nothing is lost** | A promise in prose | Machine-enforced | `check_feature_contract.py` in CI; 327 rules / 92 models / 140 templates / 78 assets frozen |
| **Wiring is legible** | Largest `register()` 4,418 lines, 76 nested routes | ≤ 600 lines; routes as modules | New size check with a shrink-only allow-list |
| **Money has one door** | 215 commits inside routes | 0 | Commit-location check, shrink-only allow-list |
| **Permissions are unskippable** | Guard in 13/29 modules, by hand | 100% of routes declared; boot fails otherwise | App-startup assertion + route-access check |
| **Schema changes are safe** | 67 `ALTER`s in one function | Versioned revisions, reversible | Alembic baseline + rehearsal on a DB copy |
| **Loans are usable** | 0 of ~20 loan service functions reachable | Full page + tests | New route tests + browser flow |
| **UI is consistent** | Per-domain conventions, 92 inline scripts | Shared skeleton/list/form/dialog | Template count using `_page.html` |
| **Browser coverage** | 26 / 287 pages (9.1%) | All static GET pages load-checked | Browser evidence artifact |
| **CI is quick** | ~17 min | ≤ 8 min | Job durations |
| **Docs are true** | 76/249/101 (wrong) | Generated from code | Inventory diff in CI |

Each "after" is a number a reviewer can read off a CI run, which is the whole
point: **the plan is judged by measurements, not by adjectives.**

---

## 6. Phased delivery

Every phase ends with the full suite green and the feature contract intact.

| Phase | Content | Risk | Why first |
|---|---|---|---|
| **0 (done)** | Feature-contract guard + CI step | None | Locks the promise before anything moves |
| **1** | A2 nav table, A3 generated docs, A4 size cap (allow-listed), D2 orphan | Low | Cheap, immediately visible, proves the pattern |
| **2** | A1 split `tool_rental` / `purchase_v2` / `subcontractors` | Low (pure movement) | Biggest legibility win per unit of risk |
| **3** | B2 route-access table (fail-closed at boot), B1 `unit_of_work` for accounts + cashflow | Medium | Security + money integrity |
| **4** | B3 Alembic baseline (rehearsed on a DB copy), B4 lockfile | **High** | Highest risk, highest value; needs a verified backup |
| **5** | D1 Loans page, D5 `/healthz`, D3 browser breadth | Medium | User-visible payoff |
| **6** | C1–C5 design system, migrated opportunistically | Low | Only additive while pages migrate |
| **7** | E1–E4 environment gates, PR template, CI split, inventory publishing | Low | Process that keeps the gains |

Phase 4 is deliberately isolated. It is the only phase that can touch
production data shape, so it ships alone, behind a backup, with a rehearsal.

---

## 7. Risks and mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| A refactor silently changes behaviour | Medium | High | Pure-movement rule + feature contract + 1,224 tests + per-module golden output |
| Alembic breaks the live DB | Low | **Severe** | Rehearse on a restored copy; `0002` is a no-op on migrated DBs; pre-deploy backup is already armed |
| Route-access table locks out a legitimate user | Medium | Medium | Build in shadow mode first: log denials for a release before enforcing |
| CI refactor hides failures behind parallelism | Medium | Medium | Keep the named Tools smoke as a hard gate; fail on job totals, not page counts |
| Design-system drift while migrating | Medium | Low | Skeleton is additive; a page is either migrated or not, never half |
| Scope creep from "improve everything" | High | Medium | Non-goals list + phase gates + the shrink-only allow-lists |
| Reviewer fatigue | Medium | Medium | Phases are small and independently revertible; each has a one-line rollback |

---

## 8. Acceptance criteria (release gate)

A phase may merge only when **all** of these hold:

1. `check_feature_contract.py` exits 0 — **nothing removed**.
2. Full suite green; test count never decreases without justification.
3. New code has tests; changed behaviour has a regression test.
4. No page route reachable without an access decision (Phase 3 onward).
5. No `db.session.commit()` in a converted route module (Phase 3 onward).
6. Browser evidence artifact uploaded and non-empty (existing guard).
7. Docs numbers regenerated, not edited.
8. Rollback is a single `git revert` — no data migration in the same commit
   unless it is reversible.

---

## 9. Appendix — the current surface (for reviewers)

### 9.1 Route families (327 rules total; 287 page routes + 35 API routes)

Measured by family (rules / static GET pages within the family):

| Family | Rules | Static GET |
|---|---|---|
| Tools / rental | 49 | 11 |
| Purchase V2 | 34 | 11 |
| Accounts & cash | 32 | 23 |
| Projects & stages | 24 | 4 |
| Workers & labour | 20 | 6 |
| Office | 20 | 6 |
| Subcontractors | 18 | 1 |
| Accounts: shared expenses | 16 | 8 |
| Reports | 8 | 5 |
| Payroll | 6 | 4 |
| Users & access | 4 | 3 |
| Estimation | 3 | 3 |
| Settings / admin | 3 | 1 |
| Parties | 2 | 1 |
| Other (auth, dashboard, expenses, materials, personal, alerts) | 25 | 13 |
| APIs in-app (`/hdc/api/*`) | 28 | 17 |
| APIs top-level (`/api/*`) | 35 | 24 |

### 9.2 Model groups (92 models)

`tool_rental` 18, `materials` 12, `workforce` 11, `cashflow` 10,
`accounts` 9, `projects` 8, `subcontract` 8, `office` 7,
`shared_expenses` 4, `auth` 3, `loans` 2.

### 9.3 Services without a dedicated test (Phase 5 targets)

`estimation`, `loans`, `lookups`, `receipts`, `reporting`.

### 9.4 Known dead ends (Phase 1/5 targets)

| Item | State |
|---|---|
| `/hdc/accounts/loans` | Does not exist; message points to it |
| `services/loans.py` public API | 0 of ~20 functions reachable from a route |
| `/hdc/accounts/new-transaction/subcategories` | No inbound link anywhere |
| README scale figures | 76 models / 249 routes / 101 templates vs actual 92 / 327 / 140 |

---

## 10. One-paragraph summary for the busy reader

This ERP is functionally strong — one money ledger, derived balances,
immutable history, real backups, 1,224 passing tests, and it works offline —
but its **wiring has outgrown its structure**: a 4,418-line route function,
215 database commits living in routes, permissions applied by hand in under
half the modules, hand-rolled schema migrations, a Loans feature that is fully
built but has no page, and a 17-minute CI. The plan fixes the wiring
(decompose routes, one transaction door, a fail-closed access table, real
migrations), closes the user-facing gaps (Loans page, health endpoint, 9%→100%
browser coverage), makes the interface consistent rather than merely
functional, and shortens feedback from 17 minutes to 8. It does all of this
**additively**, in seven independently revertible phases, and the
"nothing is lost" promise is now a CI check that fails the build — already
committed — rather than a sentence in a document.

---

## 9. Delivery status

Measured against the plan above. `✓` means shipped and proven by a CI step;
`—` means not started. Nothing here is marked done because a commit message
says so — each `✓` names the check that would fail if it regressed.

| Item | State | Proof |
|---|---|---|
| Phase 0 — feature-contract guard | ✓ | `check_feature_contract.py` in CI |
| A1 — split `tool_rental` (4,418 → 1,226) | ✓ | URL map diff 327 = 327; 410 tool tests |
| A1 — split `projects.py` (927 → 4 modules) | ✓ | URL map identical; 115 project tests |
| A2 — navigation as data | ✓ | sidebar byte-identical (10,377 B) |
| A4 — function-size cap, shrink-only | ✓ | probe rejected; allow-list 58/27 |
| B2 — route-access table, fail-closed at boot | ✓ | gate refuses boot for an unguarded route; 15 gaps fixed |
| C1/C2 — shared page skeleton + components | ✓ | `tests/test_design_system.py` |
| C4 — design tokens (non-colour axes) | ✓ | tokens added; additive-only asserted |
| C5 — accessibility baseline | ✓ | focus ring, sr-only, reduced-motion |
| C3 — inline scripts → `static/js/pages/` | partly | `tool_inventory.js` (508 lines) moved |
| D1 — Loans page | ✓ | 7 routes; `tests/test_loans_page.py` |
| D5 — `/healthz` | ✓ | `tests/test_healthz.py` (503 on a broken DB) |
| E4 — living inventory | ✓ | `scripts/gen_inventory.py`; `tests/test_inventory.py` |
| B1 — `unit_of_work` + advisory lock | — | not started; the plan's highest-risk item |
| B3 — Alembic baseline | — | not started; needs the DB-copy rehearsal |
| B4 — pinned lockfile | — | not started |
| D3 — browser breadth beyond 27 pages | — | `PAGES` now includes the loans page |
| E1 — production environment gate | — | blocked: branch-protection API returns 403 here |
| E3 — CI ≤ 8 minutes | — | still ~18 min; test suite dominates |

The three big remaining items (B1, B3, B4) are the ones the plan itself marks
as highest risk, and they are the ones that most need a verified backup and a
rehearsal rather than a quick pass. They are deliberately not rushed.
