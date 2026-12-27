# HDC ERP — page-by-page UI/UX audit and improvement plan

**Review basis:** current branch `arena/af9bbcba-hdc-main`, code at commit `6aba9c240d316ab4121c8d4741e07fe44204f3f1`. This is a **source and limited server-render audit**, not a visual certification. No production data was accessed and no application behavior was changed.

## Implementation progress — first safety-focused batch

The page-by-page findings below describe the **pre-change review snapshot**; they are retained as the baseline. Since that review:

- **Project Costs → By Stage:** category and stage filters are now applied to displayed stage totals and rows, and tests compare those totals with entries and CSV. Unassigned costs are included only when all stages are selected.
- **Project Costs summary:** an explanation now distinguishes project-wide/date-scoped KPIs from the narrower view filters. Printed stage reports now include the selected category and stage.
- **Material hierarchy:** the add-subcategory and rename controls have accessible names; a search filters material rows without discarding edits. The Materials page links directly to hierarchy management, and material form labels are associated with their controls.
- **Verification:** 86 automated tests passed across project costs, material hierarchy, purchase categories, route access and user permissions. The broad visual, browser, keyboard and screen-reader reviews below are **still outstanding**; the remaining page plans have not been implemented.

## How to read this report

- Each non-partial template has its own section with source evidence, a potential UX problem and a practical plan. Shared fragments and the shell are reviewed separately at the end. A template is not necessarily a distinct route: some routes share a template, and some print or legacy templates may not be navigable. Paths are included to locate each screen.
- **Observed** means visible directly in source or in the limited render probe. **Risk / plan** is an expert-review hypothesis to validate with actual users and rendered states, not a claim that every user experiences the problem.
- Source counts are static template tags, not final on-screen counts: Jinja conditionals, loops, shared macros and role permissions change what is rendered. Counts are used as complexity clues, not severity scores.
- An isolated temporary test database and the existing `scripts/css_dom_audit.py` were used. It discovered 127 URLs, obtained 117 HTTP 200 responses and 10 redirects/non-200 responses. It was **not a browser**, used an almost empty database, did not exercise all dynamic records, dialogs, interactions or viewports, and its accessible-name heuristics have false positives (including custom combos and hidden controls). The exact results are not WCAG certification. Earlier `qa/RESPONSIVE_PAGE_AUDIT.md` reports a prior responsive run, but it was not rerun here and cannot prove the current build is defect-free.

## Executive summary in plain language

The biggest opportunity is to reduce the number of jobs presented together. A project detail screen, purchase delivery, tool rental creation and several ledger screens combine navigation, data entry, results and destructive actions. Large tables and modal-heavy forms may be manageable on a desktop but need real testing on phones and with long data. The recent material hierarchy illustrates a discoverability problem: users have to find a separate **Categories → Manage material hierarchy** page instead of assigning a subcategory where they edit a material.

### Highest-priority findings and plans

| Priority | Observed evidence | Why it matters | Recommended action |
|---|---|---|---|
| P0 — misleading filters | By Stage shows Category and Stage filters (`templates/hdc/projects/project_costs.html:123–143`), but its query passes only date filters (`hdc/routes/project_costs.py:119–121`); the CSV uses category/stage filters. | A selected filter can appear active without changing the stage table, and the export may not match the display. | Apply the selected filters consistently, or hide unsupported controls until implemented; add screen/CSV reconciliation tests. |
| P0 — report scope | Cost KPI cards use date-filtered project summary rather than all current view filters; hierarchy classification uses current setup and purchase-line overrides. | Users may assume all figures use the same scope or that classification is historical. | Label **Project summary** vs **Filtered result**, show cost basis and reconcile displayed/exported totals. |
| P0 — accessibility | The material hierarchy's “Category” and “Subcategory name” labels do not have `for` attributes, and the adjacent controls lack matching IDs (`templates/hdc/purchase/material_hierarchy.html:13–14`). | A visible label is not automatically a programmatic label unless linked or wrapping the input. | Add stable IDs and matching `for`, then verify accessible names with keyboard and a screen reader. |
| P1 — material workflow | Subcategories live on a separate hierarchy page linked from Purchase Categories; individual material rows each have a save action (`templates/hdc/purchase/material_hierarchy.html:22–27`). | Finding and assigning categories is extra work; large item lists require repeated scanning. | Add a hierarchy entry point on Materials and category/subcategory fields to create/edit; provide searchable filters and carefully validated bulk assignment. |
| P1 — task overload | `projects/project_detail.html` has 973 source lines; `purchase/purchase_v2_delivered.html` has 1,133; `tool_rental/tool_new_rental.html` has 2,339. | Source length alone does not prove bad UX, but these screens combine many jobs and are high-value usability-test candidates. | Break up by task, retain context and permission checks, and test critical flows before/after. |
| P1 — large tables | Cost, delivery, usage, payroll and reports use multi-column tables; the isolated probe flagged two unwrapped tables on shared-expense report and one on the project print page. | A raw probe cannot determine visible overflow or distinguish print layouts; mobile reading and print output still need checking. | Verify in a browser at 320/390/768/1440px; use responsive containers or intentional card layouts for interactive screens and print-specific pagination for documents. |
| P1 — high-risk actions | Financial, void, write-off, payroll and inventory flows appear throughout the templates. | A mistake can affect balances, allocations or stock. | Standardize a context-rich preview, accessible confirmation, explicit reason where required and clear success/failure feedback; do not replace server validation. |
| P2 — shared shell | `shared/base.html` loads multiple styles and common scripts, while section-specific navigation rails repeat alongside the main sidebar. | Inconsistent navigation, CSS overrides or focus behavior can spread across pages. | Define reusable layout/spacing/typography tokens, one page-head pattern and a predictable navigation hierarchy; validate the full cascade and dark mode. |
| P2 — states and findability | Many screens combine empty states, filter controls and searchable record lists; some controls are generated dynamically. | Users can lose context when filters or errors change. | Standardize active-filter chips, reset, saved/error/empty/loading states and accessible searchable pickers where lists can grow. |

### Important limitations

1. This audit **does not establish** broken contrast, clipping, screen-reader failures, task completion time or real user confusion without browser/assistive-technology observation.
2. Do not interpret a missing static label `for` as an automatic defect: a label may wrap its control, or a macro may provide an accessible name. The hierarchy example above was checked directly and should be fixed and tested.
3. The temporary render probe's 117 successful responses are not 117 fully tested user journeys. Parameterized pages without seeded records, modal states, exports, permission variants and new hierarchy paths were not comprehensively covered.
4. Do not automatically remove old templates: `materials/materials.html`, `materials/material_usage.html` and `materials/purchases.html` appear to be legacy screens whose current routes redirect. Verify all callers and links first.

## Recommended phased rollout

1. **Baseline (before redesign):** agree on roles and top tasks; seed realistic projects, long names, zero/negative/void entries and 500+ materials; capture screenshots and timings; inventory routes, permissions and reports. Include English/Urdu terminology and local date/currency conventions in user review.
2. **Foundation:** fix verified label/focus defects; unify typography, spacing, button hierarchy, alerts, table wrappers, empty states and responsive navigation using shared components. Preserve existing permission, CSRF and validation behavior.
3. **High-risk workflows:** redesign New Transaction, project costs/material hierarchy, purchase/delivery/usage and tool rental as focused tasks. Preview financial/stock effects and validate with operators.
4. **Remaining sections:** apply the page-specific plans below, prioritizing payroll, subcontractor/timekeeping, ledgers, reports, administration and print layouts.
5. **Acceptance gate:** test desktop/tablet/phone (320, 390, 768, 1440 px), keyboard and screen reader, dark/light modes, empty/large/error/void states, CSV/PDF with active filters, roles and restricted records, and regression of totals/ledger postings. Aim for WCAG 2.2 AA where applicable; verify rather than claim compliance.

## Page-by-page review

## Accounts

### Account Edit — `accounts/account_edit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/<int:account_id>/edit`, `/hdc/accounts/new`.  
**Evidence:** template heading “Classification” ([templates/hdc/accounts/account_edit.html:117](templates/hdc/accounts/account_edit.html#L117)); buttons “Delete” ([templates/hdc/accounts/account_edit.html:294](templates/hdc/accounts/account_edit.html#L294)). Source has 2 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Account classification and channel details share one long editing flow.  
**Page plan:** Group identity, accounting classification and bank/channel fields; show consequences before changing classification.

### Account Ledger — `accounts/account_ledger`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/<int:account_id>/ledger`.  
**Evidence:** table headings “Date & Time”, “Transaction Type”, “From -> To”, “Reference”, “Current Amount” ([templates/hdc/accounts/account_ledger.html:46](templates/hdc/accounts/account_ledger.html#L46)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A transaction ledger requires the reader to reconcile dates, direction and balance.  
**Page plan:** Keep account identity and balance visible, add understandable filters and make each transaction traceable.

### Accounts — `accounts/accounts`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts`.  
**Evidence:** template heading “Edit Transaction — same form as Create, all fields prefilled” ([templates/hdc/accounts/accounts.html:10](templates/hdc/accounts/accounts.html#L10)); table headings “Account”, “Type”, “Status”, “Source”, “Bank Detail” ([templates/hdc/accounts/accounts.html:354](templates/hdc/accounts/accounts.html#L354)). Source has 8 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Accounts combines transaction and account creation/editing on a very large screen.  
**Page plan:** Make the primary task explicit; move create/edit flows into focused pages with a consistent confirmation and receipt.

### All Entries Ledger — `accounts/accounts_entries`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/entries`.  
**Evidence:** table headings “Entry”, “Direction”, “From”, “To / Party”, “Scope” ([templates/hdc/accounts/accounts_entries.html:169](templates/hdc/accounts/accounts_entries.html#L169)); buttons “Apply Filters”, “Restore”, “Void” ([templates/hdc/accounts/accounts_entries.html:152](templates/hdc/accounts/accounts_entries.html#L152)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Ledger rows and filters serve different investigative tasks and can overwhelm a first-time user.  
**Page plan:** Prioritize date, account and direction filters; put advanced filters behind disclosure and keep running balance legible.

### Accounts — `accounts/accounts_hub`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/hub`.  
**Evidence:** template heading “Accounts” ([templates/hdc/accounts/accounts_hub.html:35](templates/hdc/accounts/accounts_hub.html#L35)); table headings “Date”, “Expected”, “Counted”, “Difference”, “Checked By” ([templates/hdc/accounts/accounts_hub.html:140](templates/hdc/accounts/accounts_hub.html#L140)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Several ways to reach account actions can compete for attention.  
**Page plan:** Give Record Money a clear primary action and group other links by daily work versus configuration.

### Accounts Kpi Detail — `accounts/accounts_kpi_detail`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/kpi/<string:metric>`.  
**Evidence:** buttons “Apply” ([templates/hdc/accounts/accounts_kpi_detail.html:24](templates/hdc/accounts/accounts_kpi_detail.html#L24)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A KPI drilldown can lose the meaning and filter context of the originating total.  
**Page plan:** Show metric definition, date/scope, row count and a clear back link above the results.

### Manage Accounts — `accounts/accounts_manage`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/manage`.  
**Evidence:** template heading “Manage Accounts” ([templates/hdc/accounts/accounts_manage.html:30](templates/hdc/accounts/accounts_manage.html#L30)); table headings “Account”, “Group”, “Account Type”, “Channel”, “Linked” ([templates/hdc/accounts/accounts_manage.html:237](templates/hdc/accounts/accounts_manage.html#L237)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Account groups and active/archived/suspended states compete with create and edit controls.  
**Page plan:** Separate status filters from account actions, explain account type and distinguish archive from suspend.

### Accounts Reconciliation — `accounts/accounts_reconciliation`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/accounts/reconciliation`.  
**Evidence:** template heading “Books Check” ([templates/hdc/accounts/accounts_reconciliation.html:10](templates/hdc/accounts/accounts_reconciliation.html#L10)); table headings “Txn ID”, “Date”, “Type”, “Party”, “Amount” ([templates/hdc/accounts/accounts_reconciliation.html:86](templates/hdc/accounts/accounts_reconciliation.html#L86)). Source has 1 literal form(s) and 5 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Multiple comparison tables increase the work needed to locate the difference.  
**Page plan:** Lead with reconciliation status and difference, then group mismatches by cause with links to source records.

### Edit Accounts Entry — `accounts/accounts_transaction_edit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/transactions/<int:txn_id>/edit`.  
**Evidence:** buttons “Save Changes” ([templates/hdc/accounts/accounts_transaction_edit.html:93](templates/hdc/accounts/accounts_transaction_edit.html#L93)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Editing a financial entry needs clear before/after consequences.  
**Page plan:** Show the original values, required reason and effect on balances before save; make cancel safe and obvious.

### Daily Report — `accounts/cashflow`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/cashflow`.  
**Evidence:** table headings “Date”, “Movement”, “Category”, “Person / project”, “Account” ([templates/hdc/accounts/cashflow.html:108](templates/hdc/accounts/cashflow.html#L108)); buttons “Search” ([templates/hdc/accounts/cashflow.html:52](templates/hdc/accounts/cashflow.html#L52)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Cash movement totals can be mistaken for project profit or expenses.  
**Page plan:** Label the date, source, inflow/outflow meaning and link to the detailed register.

### Daily Cash & Bank Reconciliation — `accounts/cashflow_reconciliation`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/cashflow/reconciliation`.  
**Evidence:** table headings “Account”, “Opening”, “Money In”, “Money Out”, “Transfer In” ([templates/hdc/accounts/cashflow_reconciliation.html:62](templates/hdc/accounts/cashflow_reconciliation.html#L62)); buttons “Save counted balances”, “Verify & lock day”, “Unlock day” ([templates/hdc/accounts/cashflow_reconciliation.html:131](templates/hdc/accounts/cashflow_reconciliation.html#L131)). Source has 2 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Day-close and reconciliation actions are sensitive and the consequences are not visually self-evident.  
**Page plan:** Use a step sequence: choose day, review differences, resolve and close; explain locked-day consequences.

### Transaction History — `accounts/cashflow_register`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/cashflow/register`.  
**Evidence:** template heading “Transaction History” ([templates/hdc/accounts/cashflow_register.html:13](templates/hdc/accounts/cashflow_register.html#L13)); table headings “Date”, “Transaction”, “Person / project”, “Account”, “Amount” ([templates/hdc/accounts/cashflow_register.html:143](templates/hdc/accounts/cashflow_register.html#L143)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Transaction history combines search, advanced filters and row-level actions.  
**Page plan:** Show active filter chips and amount direction; keep full item details one click away without expanding every row.

### Cash Flow Report — `accounts/cashflow_report`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/cashflow/report`.  
**Evidence:** table headings “Date”, “Money In (PKR)”, “Money Out (PKR)”, “Transfers (PKR)”, “Net (PKR)” ([templates/hdc/accounts/cashflow_report.html:124](templates/hdc/accounts/cashflow_report.html#L124)); buttons “Apply” ([templates/hdc/accounts/cashflow_report.html:72](templates/hdc/accounts/cashflow_report.html#L72)). Source has 1 literal form(s) and 3 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Category breakdown and transactions need an explicit time range and accounting basis.  
**Page plan:** Place report scope and totals above all tables, keep filters visible and distinguish cash movement from cost.

### Loan Detail — `accounts/loan_detail`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/loans/<int:loan_id>`.  
**Evidence:** template heading “Closed Void Open Overdue” ([templates/hdc/accounts/loan_detail.html:15](templates/hdc/accounts/loan_detail.html#L15)); table headings “Date”, “Movement”, “Amount”, “Principal”, “Interest” ([templates/hdc/accounts/loan_detail.html:147](templates/hdc/accounts/loan_detail.html#L147)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Loan status, terms, repayment and write-off are consequential but close together.  
**Page plan:** Separate ordinary repayments from destructive write-off; show remaining balance and a clear confirmation.

### Open Loan — Accounts — `accounts/loan_form`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/loans/new`.  
**Evidence:** template heading “Open a Loan” ([templates/hdc/accounts/loan_form.html:13](templates/hdc/accounts/loan_form.html#L13)); buttons “Open loan & post to Accounts” ([templates/hdc/accounts/loan_form.html:107](templates/hdc/accounts/loan_form.html#L107)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Opening a loan requires direction, party and terms to be understood together.  
**Page plan:** Use clear lender/borrower wording, validate required fields inline and preview the resulting money movement.

### Loans — Accounts — `accounts/loans`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/loans`.  
**Evidence:** template heading “Loans Derived, never stored” ([templates/hdc/accounts/loans.html:23](templates/hdc/accounts/loans.html#L23)); table headings “Loan”, “Party”, “Direction”, “Principal”, “Settled” ([templates/hdc/accounts/loans.html:113](templates/hdc/accounts/loans.html#L113)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Loan list mixes state, direction and balances that can be misread.  
**Page plan:** Separate lent versus borrowed, highlight overdue/closed and label outstanding amounts consistently.

### Record Money — `accounts/money_center`
**Priority:** P3 — review and polish.  
**Direct route(s) found:** `/hdc/accounts/money-center`.  
**Evidence:** template heading “Record Money” ([templates/hdc/accounts/money_center.html:17](templates/hdc/accounts/money_center.html#L17)). Source has 0 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The landing screen links to money actions and recent activity, creating a choice at a high-risk point.  
**Page plan:** Make New Transaction the primary action and show recent entries with clear date, direction and status.

### Record Money — `accounts/new_transaction`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/accounts/new-transaction`.  
**Evidence:** template and embedded/conditional content ([templates/hdc/accounts/new_transaction.html:1](templates/hdc/accounts/new_transaction.html#L1)). Source has 0 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The form is assembled from shared partials, so its actual complexity is not visible in this wrapper.  
**Page plan:** Audit the included form and modal states together; group required fields by intent and maintain draft/error context.

### Personal Expense Categories — `accounts/personal_expense_categories`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/personal-management/categories`.  
**Evidence:** template heading “Add Expense Category” ([templates/hdc/accounts/personal_expense_categories.html:94](templates/hdc/accounts/personal_expense_categories.html#L94)); table headings “Category Name”, “Description”, “Status”, “Created”, “Actions” ([templates/hdc/accounts/personal_expense_categories.html:31](templates/hdc/accounts/personal_expense_categories.html#L31)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Category management puts configuration and row actions together.  
**Page plan:** Provide clear active/suspended states, a visible add action and a confirmation for state changes.

### Void Personal Expense — `accounts/personal_expense_void`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/personal-management/expenses/<int:eid>/void`.  
**Evidence:** buttons “Confirm Void” ([templates/hdc/accounts/personal_expense_void.html:53](templates/hdc/accounts/personal_expense_void.html#L53)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Voiding a personal expense is irreversible in its immediate effect on reports.  
**Page plan:** Show entry identity, amount and reason requirement alongside a safe cancel and explicit void confirmation.

### Personal Expenses — `accounts/personal_expenses`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/personal-management/expenses`.  
**Evidence:** table headings “Date”, “Party / Purpose”, “Type”, “Category”, “Amount (PKR)” ([templates/hdc/accounts/personal_expenses.html:52](templates/hdc/accounts/personal_expenses.html#L52)); buttons “Filter”, “Go” ([templates/hdc/accounts/personal_expenses.html:31](templates/hdc/accounts/personal_expenses.html#L31)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Date, category and void-state controls can obscure which expenses contribute to the total.  
**Page plan:** Display active filters and clearly distinguish voided entries and totals.

### Personal Management — `accounts/personal_management`
**Priority:** P3 — review and polish.  
**Direct route(s) found:** `/hdc/personal-management`.  
**Evidence:** template and embedded/conditional content ([templates/hdc/accounts/personal_management.html:1](templates/hdc/accounts/personal_management.html#L1)). Source has 0 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The management hub requires users to choose between reviewing data and configuring categories.  
**Page plan:** Separate daily review from configuration and show a short description for each destination.

### Transaction Receipt — `accounts/transaction_receipt`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/transactions/<int:txn_id>/receipt`, `/hdc/office-management/staff/<int:sid>/payment/<int:lid>/receipt`, `/hdc/projects/<int:pid>/owner_payment/<int:oid>/receipt`, `/hdc/subcontractor/<int:sid>/payment/<int:pid>/receipt`, `/hdc/tool-rental/payment/<int:payment_id>/receipt`.  
**Evidence:** template heading “Receipt” ([templates/hdc/accounts/transaction_receipt.html:8](templates/hdc/accounts/transaction_receipt.html#L8)); table headings “Transaction Type”, “Category”, “Received FromPaid ToParty”, “Reference ID”, “Project” ([templates/hdc/accounts/transaction_receipt.html:102](templates/hdc/accounts/transaction_receipt.html#L102)). Source has 2 literal form(s) and 5 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The receipt mixes transaction summary, material purchase detail and print behavior in a large template.  
**Page plan:** Prioritize transaction identity and financial total; test print pagination and multi-item detail without hiding void status.

## Auth

### Your access — `auth/access_home`
**Priority:** P3 — review and polish.  
**Direct route(s) found:** `/hdc/access`.  
**Evidence:** template heading “Your workspace is limited to assigned access” ([templates/hdc/auth/access_home.html:7](templates/hdc/auth/access_home.html#L7)). Source has 0 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Restricted users see an access-specific landing page, which must explain what to do next.  
**Page plan:** Provide only permitted destinations and a clear route to request access.

### Login — `auth/login`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/login`.  
**Evidence:** template heading “HDC ERP” ([templates/hdc/auth/login.html:25](templates/hdc/auth/login.html#L25)); buttons “LOGIN” ([templates/hdc/auth/login.html:59](templates/hdc/auth/login.html#L59)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Login errors and authentication controls are the user’s first contact with the system.  
**Page plan:** Ensure labels, error feedback, password visibility and keyboard focus are clear; do not disclose account existence.

## Dashboard

### Dashboard — `dashboard/dashboard`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/`.  
**Evidence:** table headings “Code”, “Name”, “Contract”, “Received”, “Net Profit” ([templates/hdc/dashboard/dashboard.html:188](templates/hdc/dashboard/dashboard.html#L188)); buttons “More Insights” ([templates/hdc/dashboard/dashboard.html:66](templates/hdc/dashboard/dashboard.html#L66)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A dashboard with KPIs and a detail table risks mixing actionable work with informational metrics.  
**Page plan:** Group metrics by decision, show reporting period and link each figure to its source.

### Kpi Detail — `dashboard/kpi_detail`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/cost-entries/<string:scope>/<int:target_id>/<string:head>`, `/hdc/kpi/<string:metric>`.  
**Evidence:** buttons “Print / PDF” ([templates/hdc/dashboard/kpi_detail.html:15](templates/hdc/dashboard/kpi_detail.html#L15)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A shared KPI detail template can represent different metrics and scopes.  
**Page plan:** Show a precise metric name, unit and current scope; align detail and total labels.

### Workflow Guide — `dashboard/workflow_guide`
**Priority:** P3 — review and polish.  
**Route:** no direct literal render found by the static route scan; check dynamic rendering/legacy use.  
**Evidence:** template and embedded/conditional content ([templates/hdc/dashboard/workflow_guide.html:1](templates/hdc/dashboard/workflow_guide.html#L1)). Source has 0 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A static guide can become detached from actual routes and role permissions.  
**Page plan:** Organize by user goal, link to permitted destinations and keep the steps short and current.

## Estimation

### Estimation Engine — `estimation/estimation`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/estimation`.  
**Evidence:** buttons “Calculate” ([templates/hdc/estimation/estimation.html:72](templates/hdc/estimation/estimation.html#L72)). Source has 3 literal form(s) and 3 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Stages, formulas and estimates appear across multiple tables and forms.  
**Page plan:** Separate setup from calculation, show assumptions and preview the resulting estimate before saving.

### Custom Formulas — `estimation/formulas`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/estimation/formulas`.  
**Evidence:** table headings “Name”, “Category”, “Expression”, “Variables” ([templates/hdc/estimation/formulas.html:51](templates/hdc/estimation/formulas.html#L51)); buttons “Save Formula” ([templates/hdc/estimation/formulas.html:39](templates/hdc/estimation/formulas.html#L39)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Editing formulas is hard to verify without visible inputs and examples.  
**Page plan:** Use a focused editor, validate the expression and show a worked preview and clear error location.

### Project Estimation — `estimation/project_estimation`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/project-estimation`, `/project-estimation`.  
**Evidence:** table headings “Stage Name”, “Type”, “Rate”, “Quantity”, “Total” ([templates/hdc/estimation/project_estimation.html:47](templates/hdc/estimation/project_estimation.html#L47)); buttons “Auto”, “Add Row”, “Save as Estimation” ([templates/hdc/estimation/project_estimation.html:20](templates/hdc/estimation/project_estimation.html#L20)). Source has 1 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Estimating a project combines editable inputs and calculated results.  
**Page plan:** Separate inputs from derived values; explain units, show unsaved state and preserve context on validation errors.

## Expenses

### Alerts — `expenses/alerts`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/alerts`.  
**Evidence:** table headings “Date”, “Level”, “Message”, “Project”, “Stage” ([templates/hdc/expenses/alerts.html:11](templates/hdc/expenses/alerts.html#L11)); buttons “Resolve” ([templates/hdc/expenses/alerts.html:28](templates/hdc/expenses/alerts.html#L28)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Alert rows need to convey urgency and the next useful action.  
**Page plan:** Group by status/severity, explain why each alert exists and link directly to the underlying record.

### Expense Categories — `expenses/expense_categories`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/expense_categories`.  
**Evidence:** template heading “Add Expense Category” ([templates/hdc/expenses/expense_categories.html:104](templates/hdc/expenses/expense_categories.html#L104)); table headings “Category Name”, “Created”, “Actions” ([templates/hdc/expenses/expense_categories.html:41](templates/hdc/expenses/expense_categories.html#L41)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Adding and maintaining categories competes with reviewing existing categories.  
**Page plan:** Show status and usage, make create/edit prominent and guard suspend/delete actions.

### Edit Expense — `expenses/expense_edit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/expenses/<int:eid>/edit`.  
**Evidence:** buttons “Save Changes” ([templates/hdc/expenses/expense_edit.html:58](templates/hdc/expenses/expense_edit.html#L58)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Editing a posted expense can affect the project and ledger.  
**Page plan:** Show original entry, affected project/account and reason; clearly distinguish save from cancel.

### Expenses — `expenses/expenses`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/expenses`.  
**Evidence:** table headings “Date”, “Project”, “Stage”, “Category”, “Amount” ([templates/hdc/expenses/expenses.html:257](templates/hdc/expenses/expenses.html#L257)); buttons “Hide form”, “Add Expense Line”, “Save All Expenses” ([templates/hdc/expenses/expenses.html:173](templates/hdc/expenses/expenses.html#L173)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Entry, filters and the expense register share a large screen.  
**Page plan:** Place the primary add-expense task first; use compact filters, readable status and progressive disclosure for details.

## Materials

### Material Usage — `materials/material_usage`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/materials/usage`.  
**Evidence:** table headings “Date”, “Material”, “Project”, “Stage”, “Qty” ([templates/hdc/materials/material_usage.html:65](templates/hdc/materials/material_usage.html#L65)); buttons “Save” ([templates/hdc/materials/material_usage.html:54](templates/hdc/materials/material_usage.html#L54)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** This legacy template exists in source; its current route redirects to Purchase usage.  
**Page plan:** Keep the redirect explicit; do not redesign this unreachable screen without confirming a live entry point.

### Materials — `materials/materials`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/materials`.  
**Evidence:** template heading “Material Catalog ()” ([templates/hdc/materials/materials.html:7](templates/hdc/materials/materials.html#L7)); table headings “#”, “Name”, “Unit”, “Purchased”, “Consumed” ([templates/hdc/materials/materials.html:58](templates/hdc/materials/materials.html#L58)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** This legacy template exists in source; its current route redirects to Purchase materials.  
**Page plan:** Keep one authoritative material master and remove dead navigation only after route/usage verification.

### Material Purchases — `materials/purchases`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchases`.  
**Evidence:** table headings “Date”, “Type”, “Project”, “Stage”, “Material” ([templates/hdc/materials/purchases.html:127](templates/hdc/materials/purchases.html#L127)); buttons “Record Purchase”, “Save” ([templates/hdc/materials/purchases.html:90](templates/hdc/materials/purchases.html#L90)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** This legacy purchase template exists, while the legacy purchase route redirects to Purchase V2.  
**Page plan:** Confirm any remaining consumers before decommissioning; avoid presenting two competing purchase workflows.

## Office

### Allowance Categories — `office/allowance_categories`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/allowance-categories`.  
**Evidence:** template heading “Add Allowance Category” ([templates/hdc/office/allowance_categories.html:24](templates/hdc/office/allowance_categories.html#L24)); table headings “Name”, “Description”, “Status”, “Created”, “Actions” ([templates/hdc/office/allowance_categories.html:52](templates/hdc/office/allowance_categories.html#L52)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Allowances configuration and category status need clear separation from actual staff payments.  
**Page plan:** Expose state and explain category effects; keep create and suspend actions distinct.

### Edit Allowance Category — `office/allowance_category_edit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/allowance-categories/<int:cid>/edit`.  
**Evidence:** template heading “Edit Allowance Category” ([templates/hdc/office/allowance_category_edit.html:10](templates/hdc/office/allowance_category_edit.html#L10)); buttons “Update Category” ([templates/hdc/office/allowance_category_edit.html:24](templates/hdc/office/allowance_category_edit.html#L24)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A focused edit page still needs to distinguish changing a category from changing past allowances.  
**Page plan:** Show existing name/status and explain whether edits affect historical records.

### Edit Office Expense — `office/office_expense_edit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/expenses/<int:eid>/edit`.  
**Evidence:** buttons “Save Changes” ([templates/hdc/office/office_expense_edit.html:29](templates/hdc/office/office_expense_edit.html#L29)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A compact edit form can hide the project/account consequences of an expense correction.  
**Page plan:** Include record context, current values, validation and a clear cancel path.

### Office Expenses — `office/office_expenses`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/expenses`.  
**Evidence:** table headings “Date”, “Category”, “Source”, “Amount”, “Remarks” ([templates/hdc/office/office_expenses.html:94](templates/hdc/office/office_expenses.html#L94)); buttons “New”, “Save”, “Edit” ([templates/hdc/office/office_expenses.html:21](templates/hdc/office/office_expenses.html#L21)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Expense entry and register controls share a screen.  
**Page plan:** Prioritize the add flow, show date/category filter state and label voided entries.

### Office Management — `office/office_management`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management`.  
**Evidence:** template heading “Add Allowance Category” ([templates/hdc/office/office_management.html:58](templates/hdc/office/office_management.html#L58)); buttons “Cancel”, “Create Category” ([templates/hdc/office/office_management.html:73](templates/hdc/office/office_management.html#L73)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Office management combines destination navigation and configuration actions.  
**Page plan:** Group staff, attendance, allowances and expenses by workflow and clarify primary next steps.

### Office Staff Allowance Edit — `office/office_staff_allowance_edit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/staff/<int:sid>/allowances/<int:aid>/edit`.  
**Evidence:** template heading “Edit Allowance” ([templates/hdc/office/office_staff_allowance_edit.html:10](templates/hdc/office/office_staff_allowance_edit.html#L10)); buttons “Update Allowance” ([templates/hdc/office/office_staff_allowance_edit.html:34](templates/hdc/office/office_staff_allowance_edit.html#L34)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Changing an allowance needs visible staff and period context.  
**Page plan:** Keep staff name, current allowance and effect on future/historical amounts beside the form.

### Office Staff Allowances — `office/office_staff_allowances`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/staff/<int:sid>/allowances`.  
**Evidence:** template heading “Allowances for” ([templates/hdc/office/office_staff_allowances.html:10](templates/hdc/office/office_staff_allowances.html#L10)); table headings “Category”, “Amount”, “Effective Date”, “Added”, “Actions” ([templates/hdc/office/office_staff_allowances.html:88](templates/hdc/office/office_staff_allowances.html#L88)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The screen combines allowance records, add and remove actions.  
**Page plan:** Distinguish active from removed allowances and preview amount/period before save or removal.

### Office Attendance — `office/office_staff_attendance`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/staff/attendance`.  
**Evidence:** template heading “Office Staff Attendance” ([templates/hdc/office/office_staff_attendance.html:9](templates/hdc/office/office_staff_attendance.html#L9)); table headings “Staff”, “Role”, “Status”, “Notes”, “Date” ([templates/hdc/office/office_staff_attendance.html:59](templates/hdc/office/office_staff_attendance.html#L59)). Source has 1 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Attendance entry and summary tables must stay aligned by staff and day.  
**Page plan:** Keep date and staff visible, simplify status inputs and make save feedback unambiguous.

### Office Staff — `office/office_staff_home`
**Priority:** P3 — review and polish.  
**Direct route(s) found:** `/hdc/office-management/staff`.  
**Evidence:** template and embedded/conditional content ([templates/hdc/office/office_staff_home.html:1](templates/hdc/office/office_staff_home.html#L1)). Source has 0 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A staff landing page needs to make the next task obvious without exposing actions beyond permission.  
**Page plan:** Use clear staff directory and attendance links, with short descriptions and permission-aware empty states.

### Office Staff Ledger — `office/office_staff_ledger`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/staff/<int:sid>/ledger`.  
**Evidence:** template heading “()” ([templates/hdc/office/office_staff_ledger.html:7](templates/hdc/office/office_staff_ledger.html#L7)); table headings “Date”, “Type”, “Amount”, “Notes”, “Status” ([templates/hdc/office/office_staff_ledger.html:100](templates/hdc/office/office_staff_ledger.html#L100)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A staff ledger requires precise differentiation between salary, allowance and payment.  
**Page plan:** Show balance basis and date range, label transaction type and link each row to its source.

### Edit Office Ledger Entry — `office/office_staff_ledger_entry_edit`
**Priority:** P2 — focused follow-up.  
**Route:** no direct literal render found by the static route scan; check dynamic rendering/legacy use.  
**Evidence:** buttons “Save” ([templates/hdc/office/office_staff_ledger_entry_edit.html:25](templates/hdc/office/office_staff_ledger_entry_edit.html#L25)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A ledger correction can change balances but the form is compact.  
**Page plan:** Show original entry, reason and effect before save; keep cancellation prominent.

### Office Staff Ledger — `office/office_staff_ledger_list`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/staff/ledger`.  
**Evidence:** template heading “Office Staff ()” ([templates/hdc/office/office_staff_ledger_list.html:9](templates/hdc/office/office_staff_ledger_list.html#L9)); table headings “Code”, “Name”, “Role”, “Phone”, “Basic Pay” ([templates/hdc/office/office_staff_ledger_list.html:108](templates/hdc/office/office_staff_ledger_list.html#L108)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Directory table, filters and add/edit dialogs compete on one screen.  
**Page plan:** Prioritize staff lookup, keep key status and balance columns, move secondary actions into an accessible menu.

### Office Salary Payment — `office/office_staff_payment`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/staff/<int:sid>/payment`.  
**Evidence:** buttons “Record Payment” ([templates/hdc/office/office_staff_payment.html:41](templates/hdc/office/office_staff_payment.html#L41)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A staff payment must make account and outstanding amount unmistakable.  
**Page plan:** Show staff and current balance, require account and preview the posting before confirmation.

## Parties

### Parties — `parties/parties_directory`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/parties`.  
**Evidence:** template heading “Edit Party” ([templates/hdc/parties/parties_directory.html:469](templates/hdc/parties/parties_directory.html#L469)); table headings “Party”, “Category”, “Entries”, “Money In”, “Money Out” ([templates/hdc/parties/parties_directory.html:309](templates/hdc/parties/parties_directory.html#L309)). Source has 11 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Party list, categories and many create/edit forms share a large template.  
**Page plan:** Separate party search from category administration; display party type and give each row a labelled action menu.

### Party Ledger — `parties/party_ledger`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/parties/<int:party_id>`.  
**Evidence:** table headings “Code”, “Project”, “Location”, “Status”, “Contract” ([templates/hdc/parties/party_ledger.html:161](templates/hdc/parties/party_ledger.html#L161)). Source has 0 literal form(s) and 4 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A unified party ledger spans several financial relationships and multiple tables.  
**Page plan:** Show the selected party and explain each balance, then group projects, loans and rentals with source links.

### Party Ledger Print — `parties/party_ledger_print`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/parties/<int:party_id>/print`.  
**Evidence:** template heading “Party Ledger:” ([templates/hdc/parties/party_ledger_print.html:20](templates/hdc/parties/party_ledger_print.html#L20)); table headings “Date”, “Type”, “Description”, “Debit (PKR)”, “Credit (PKR)” ([templates/hdc/parties/party_ledger_print.html:24](templates/hdc/parties/party_ledger_print.html#L24)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The printable ledger needs legible widths and repeatable context across pages.  
**Page plan:** Print party identity, date range, currency and totals; repeat headers and avoid splitting rows.

## Payroll

### Payroll — `payroll/payroll`
**Priority:** P3 — review and polish.  
**Direct route(s) found:** `/hdc/payroll`.  
**Evidence:** template heading “Payroll Control Center” ([templates/hdc/payroll/payroll.html:11](templates/hdc/payroll/payroll.html#L11)). Source has 0 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The payroll hub is mostly navigation, so users may not know which step comes first.  
**Page plan:** Use a chronological Generate → Review → History flow and explain who can run payroll.

### Generate Payroll — `payroll/payroll_generate`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/payroll/generate`.  
**Evidence:** table headings “Worker”, “Hours”, “OT”, “Gross”, “Advance” ([templates/hdc/payroll/payroll_generate.html:123](templates/hdc/payroll/payroll_generate.html#L123)); buttons “Generate Payroll”, “Pay All Pending”, “Delete This Payroll Run” ([templates/hdc/payroll/payroll_generate.html:21](templates/hdc/payroll/payroll_generate.html#L21)). Source has 5 literal form(s) and 4 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Payroll generation combines data review and multiple forms in a high-impact workflow.  
**Page plan:** Show period, eligibility and calculated preview before generation; clearly surface warnings and duplicates.

### Payroll History — `payroll/payroll_history`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/payroll/history`.  
**Evidence:** table headings “Run #”, “From”, “To”, “Run Time”, “Total Net” ([templates/hdc/payroll/payroll_history.html:12](templates/hdc/payroll/payroll_history.html#L12)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** History must distinguish period, generation state and access to salary cards.  
**Page plan:** Make period and status scannable, add an informative no-history state and link to the full run.

### Salary Cards — `payroll/payroll_salary_cards`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/payroll/salary-cards`.  
**Evidence:** table headings “Period”, “Total”, “Worker”, “Net Pay” ([templates/hdc/payroll/payroll_salary_cards.html:12](templates/hdc/payroll/payroll_salary_cards.html#L12)); buttons “Delete”, “Apply” ([templates/hdc/payroll/payroll_salary_cards.html:21](templates/hdc/payroll/payroll_salary_cards.html#L21)). Source has 2 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Salary cards combine worker identity, amounts and actions that affect privacy.  
**Page plan:** Make the selected period explicit, prevent accidental bulk actions and show card totals with units.

### Payroll Salary Cards Print — `payroll/payroll_salary_cards_print`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/payroll/<int:run_id>/salary-cards`.  
**Evidence:** table headings “Work Entries”, “Total Days Worked”, “Per Day Wage”, “Overtime Total (Hours)”, “Total Wage” ([templates/hdc/payroll/payroll_salary_cards_print.html:189](templates/hdc/payroll/payroll_salary_cards_print.html#L189)); buttons “Print / Save PDF”, “Close” ([templates/hdc/payroll/payroll_salary_cards_print.html:145](templates/hdc/payroll/payroll_salary_cards_print.html#L145)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Multi-card printing risks splitting employee information across sheets.  
**Page plan:** Test page breaks, worker identity and confidential output for both single and multi-page runs.

## Projects

### Add Project — `projects/add_project`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/projects/add`.  
**Evidence:** buttons “Auto”, “Save Project” ([templates/hdc/projects/add_project.html:34](templates/hdc/projects/add_project.html#L34)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Project creation asks for client linkage and project data in the same flow.  
**Page plan:** Group client and project fields, explain automatic party creation and show required fields up front.

### Edit Project — `projects/edit_project`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/projects/<int:pid>/edit`.  
**Evidence:** buttons “Update” ([templates/hdc/projects/edit_project.html:86](templates/hdc/projects/edit_project.html#L86)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Editing project identity and financial details can have downstream effects.  
**Page plan:** Group fields by purpose, display existing links and clearly explain which changes affect reporting.

### Project Costs — `projects/project_costs`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/projects/<int:pid>/costs`.  
**Evidence:** template heading “Project Costs —” ([templates/hdc/projects/project_costs.html:29](templates/hdc/projects/project_costs.html#L29)); table headings “Material”, “Unit”, “Net quantity”, “Net average rate”, “Amount (PKR)” ([templates/hdc/projects/project_costs.html:172](templates/hdc/projects/project_costs.html#L172)). Source has 1 literal form(s) and 6 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** By Stage displays Category and Stage selectors but the stage-view query uses only date filters; the CSV query applies category/stage filters. KPI cards also have a broader scope than some view filters.  
**Page plan:** Apply the selected filters consistently to the stage view and CSV (or explicitly remove unsupported filters); label KPI scope, and add reconciliation tests for every view.

### Project Detail — `projects/project_detail`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/projects/<int:pid>`.  
**Evidence:** table headings “Stage”, “Status”, “Exec”, “Basis”, “Rate/sqft” ([templates/hdc/projects/project_detail.html:271](templates/hdc/projects/project_detail.html#L271)); buttons “More Insights”, “Restore”, “Expand all” ([templates/hdc/projects/project_detail.html:173](templates/hdc/projects/project_detail.html#L173)). Source has 18 literal form(s) and 9 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A 973-line template combines stage, financial, subcontractor, activity and supplier workflows.  
**Page plan:** Keep a concise overview; split detail areas into focused tabs/pages with consistent scope and clearly labelled actions.

### Project Report Print — `projects/project_report_print`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/reports/project/<int:pid>/pdf`.  
**Evidence:** template heading “Stage Breakdown” ([templates/hdc/projects/project_report_print.html:203](templates/hdc/projects/project_report_print.html#L203)); table headings “Cost Category”, “Amount (Rs)”, “#”, “Stage Name”, “Basis” ([templates/hdc/projects/project_report_print.html:180](templates/hdc/projects/project_report_print.html#L180)). Source has 0 literal form(s) and 7 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A long printable report spans stage, labour, material and payment tables.  
**Page plan:** Repeat project and date context, test page breaks and separate report sections without splitting rows.

### Projects — `projects/projects`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/projects`.  
**Evidence:** template heading “All Projects ()” ([templates/hdc/projects/projects.html:9](templates/hdc/projects/projects.html#L9)); table headings “Code”, “Name”, “Client / Owner”, “Location”, “Type” ([templates/hdc/projects/projects.html:26](templates/hdc/projects/projects.html#L26)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The project table must balance status, financial context and multiple row actions.  
**Page plan:** Prioritize searchable project identity/status; label icon actions and make the primary project link obvious.

### Projects Print — `projects/projects_print`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/projects/print`.  
**Evidence:** template heading “All Projects” ([templates/hdc/projects/projects_print.html:20](templates/hdc/projects/projects_print.html#L20)); table headings “Code”, “Name”, “Client / Owner”, “Location”, “Type” ([templates/hdc/projects/projects_print.html:25](templates/hdc/projects/projects_print.html#L25)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A printed project list has different layout needs from the interactive table.  
**Page plan:** Keep columns readable in landscape, print filters/units and repeat table headers.

### Stage Form — `projects/stage_form`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/projects/<int:pid>/stage/add`, `/hdc/stage/<int:sid>/edit`.  
**Evidence:** table headings “Date”, “Old Basis”, “Old Rate”, “New Basis”, “New Rate” ([templates/hdc/projects/stage_form.html:119](templates/hdc/projects/stage_form.html#L119)); buttons “Add StageSave Changes” ([templates/hdc/projects/stage_form.html:173](templates/hdc/projects/stage_form.html#L173)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Stage setup combines project context, costs and subcontractor choices.  
**Page plan:** Group stage identity, financial terms and assignment; show dependent fields only when relevant.

### Stage Ledger — `projects/stage_ledger`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/stage/<int:sid>/ledger`.  
**Evidence:** table headings “Date/Time”, “Type”, “Source”, “Ref”, “Amount” ([templates/hdc/projects/stage_ledger.html:159](templates/hdc/projects/stage_ledger.html#L159)); buttons “More Insights” ([templates/hdc/projects/stage_ledger.html:99](templates/hdc/projects/stage_ledger.html#L99)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A chronological ledger with summaries and export actions can obscure which totals are shown.  
**Page plan:** Keep project/stage and date basis visible, label running amounts and align print/export with the same scope.

### Stage Ledger Print — `projects/stage_ledger_print`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/stage/<int:sid>/ledger/print`.  
**Evidence:** template heading “Stage Ledger: →” ([templates/hdc/projects/stage_ledger_print.html:20](templates/hdc/projects/stage_ledger_print.html#L20)); table headings “Date”, “Type”, “Description”, “Qty”, “Amount (PKR)” ([templates/hdc/projects/stage_ledger_print.html:24](templates/hdc/projects/stage_ledger_print.html#L24)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The print version needs chronological context and legible totals.  
**Page plan:** Repeat stage/project identity, labels and table headers; test long descriptions and multi-page output.

### Stage Library — `projects/stage_library`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/stage-library`.  
**Evidence:** table headings “#”, “Stage Name”, “Order”, “Status”, “Used” ([templates/hdc/projects/stage_library.html:38](templates/hdc/projects/stage_library.html#L38)); buttons “Add to Library”, “Save” ([templates/hdc/projects/stage_library.html:24](templates/hdc/projects/stage_library.html#L24)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Stage definitions and editing actions need to be distinguishable from actual project stages.  
**Page plan:** Clearly label this as a template library, show status and explain impact on existing projects.

### Stage Overview — `projects/stage_overview`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/stages`.  
**Evidence:** table headings “Project”, “Stage”, “Status”, “Estimated”, “Actual” ([templates/hdc/projects/stage_overview.html:40](templates/hdc/projects/stage_overview.html#L40)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** An overview table needs clear project and stage context.  
**Page plan:** Show stage status, progress and next action consistently, with a useful empty state.

## Purchase

### Material hierarchy — `purchase/material_hierarchy`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/purchase-v2/categories/hierarchy`.  
**Evidence:** template heading “Material hierarchy” ([templates/hdc/purchase/material_hierarchy.html:6](templates/hdc/purchase/material_hierarchy.html#L6)); table headings “Material”, “Unit”, “Classification” ([templates/hdc/purchase/material_hierarchy.html:20](templates/hdc/purchase/material_hierarchy.html#L20)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Subcategory management is hidden behind Categories → Manage material hierarchy; each material has a separate save form and the add controls have labels without explicit for/id associations.  
**Page plan:** Expose the hierarchy from Materials, connect labels to controls, add search/filter and safe bulk classification, and explain current-versus-historical reporting.

### Purchases — `purchase/purchase_v2`
**Priority:** P3 — review and polish.  
**Direct route(s) found:** `/hdc/purchase-v2`.  
**Evidence:** template and embedded/conditional content ([templates/hdc/purchase/purchase_v2.html:1](templates/hdc/purchase/purchase_v2.html#L1)). Source has 0 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The purchase landing screen summarizes multiple purchase, delivery, usage and supplier workflows.  
**Page plan:** Organize actions in the actual purchase-to-site sequence and distinguish stock from project cost.

### Item Categories — `purchase/purchase_v2_categories`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/categories`.  
**Evidence:** template heading “Edit Category” ([templates/hdc/purchase/purchase_v2_categories.html:221](templates/hdc/purchase/purchase_v2_categories.html#L221)); table headings “Category”, “Status”, “Items”, “Purchase Rows”, “Purchased Qty” ([templates/hdc/purchase/purchase_v2_categories.html:126](templates/hdc/purchase/purchase_v2_categories.html#L126)). Source has 5 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Category setup, bulk assignment, re-sync and category totals appear together.  
**Page plan:** Separate taxonomy maintenance from financial reporting, explain re-sync consequences and make subcategories directly discoverable.

### Deliveries — `purchase/purchase_v2_delivered`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/purchase-v2/delivered`.  
**Evidence:** template heading “Record Delivery” ([templates/hdc/purchase/purchase_v2_delivered.html:38](templates/hdc/purchase/purchase_v2_delivered.html#L38)); table headings “#”, “Date”, “Recorded”, “Material”, “Item Category” ([templates/hdc/purchase/purchase_v2_delivered.html:346](templates/hdc/purchase/purchase_v2_delivered.html#L346)). Source has 5 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Delivery entry, pending purchases, edit and void flows are combined in a 1,133-line template.  
**Page plan:** Break into focused record/review views; show stock availability and irreversible consequences before confirmation.

### Purchase V2 Item Detail — `purchase/purchase_v2_item_detail`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/items/<int:material_id>`.  
**Evidence:** table headings “PO #”, “Date”, “Recorded”, “Supplier”, “Category” ([templates/hdc/purchase/purchase_v2_item_detail.html:133](templates/hdc/purchase/purchase_v2_item_detail.html#L133)); buttons “Filter” ([templates/hdc/purchase/purchase_v2_item_detail.html:112](templates/hdc/purchase/purchase_v2_item_detail.html#L112)). Source has 1 literal form(s) and 3 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** An item detail spans purchases, delivery and usage, which are different measures.  
**Page plan:** Show item and unit once, separate purchase/delivery/usage timelines and prevent summing unlike measures.

### Item-wise Register — `purchase/purchase_v2_items`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/items`.  
**Evidence:** table headings “Item”, “Category”, “Unit”, “Purchase Rows”, “Purchased Qty” ([templates/hdc/purchase/purchase_v2_items.html:135](templates/hdc/purchase/purchase_v2_items.html#L135)); buttons “Filter” ([templates/hdc/purchase/purchase_v2_items.html:118](templates/hdc/purchase/purchase_v2_items.html#L118)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** An item-wise register combines category and date filters with quantity/value columns.  
**Page plan:** Keep unit beside every quantity, show active filters and let users drill to item history.

### Materials Catalog — `purchase/purchase_v2_materials`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/materials`.  
**Evidence:** template heading “Edit Material” ([templates/hdc/purchase/purchase_v2_materials.html:158](templates/hdc/purchase/purchase_v2_materials.html#L158)); table headings “Material”, “Item Category”, “Unit”, “Status”, “Purchased” ([templates/hdc/purchase/purchase_v2_materials.html:89](templates/hdc/purchase/purchase_v2_materials.html#L89)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Materials, category, stock balances and edit actions share a table; subcategory is managed elsewhere.  
**Page plan:** Expose category → subcategory beside the material, link to hierarchy management and distinguish store versus site stock.

### Purchase Orders — `purchase/purchase_v2_purchases`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/purchases`.  
**Evidence:** template heading “Edit Purchase Order” ([templates/hdc/purchase/purchase_v2_purchases.html:260](templates/hdc/purchase/purchase_v2_purchases.html#L260)); table headings “ID”, “Date”, “Recorded”, “Supplier”, “Material” ([templates/hdc/purchase/purchase_v2_purchases.html:174](templates/hdc/purchase/purchase_v2_purchases.html#L174)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Purchase order list and edit flow include supplier, category, unit and payment state.  
**Page plan:** Separate creation/editing from review, label payment versus stock status and show category override explicitly.

### Stock View — `purchase/purchase_v2_stock`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/purchase-v2/stock`.  
**Evidence:** template heading “Edit Delivery” ([templates/hdc/purchase/purchase_v2_stock.html:201](templates/hdc/purchase/purchase_v2_stock.html#L201)); table headings “Material”, “Item Category”, “Unit”, “Sent to Project/Stage”, “Used at Project/Stage” ([templates/hdc/purchase/purchase_v2_stock.html:82](templates/hdc/purchase/purchase_v2_stock.html#L82)). Source has 4 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Stock positions, deliveries, transfers and void flows share a long screen.  
**Page plan:** Lead with the selected material and location balances; isolate transfer/void and preview effects before save.

### Purchase V2 Supplier Detail — `purchase/purchase_v2_supplier_detail`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/suppliers/<int:supplier_id>`.  
**Evidence:** template heading “Add New Material” ([templates/hdc/purchase/purchase_v2_supplier_detail.html:275](templates/hdc/purchase/purchase_v2_supplier_detail.html#L275)); table headings “Site supplied”, “Qty”, “Value”, “Last”, “#” ([templates/hdc/purchase/purchase_v2_supplier_detail.html:142](templates/hdc/purchase/purchase_v2_supplier_detail.html#L142)). Source has 7 literal form(s) and 3 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A supplier profile combines material, purchase, delivery and payment actions.  
**Page plan:** Use clear tabs for supplier profile, orders, deliveries and ledger; retain supplier context and totals.

### Suppliers — `purchase/purchase_v2_suppliers`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/suppliers`.  
**Evidence:** template heading “Edit Supplier” ([templates/hdc/purchase/purchase_v2_suppliers.html:251](templates/hdc/purchase/purchase_v2_suppliers.html#L251)); table headings “Supplier”, “Phone”, “Status”, “Deals In (stated)”, “Supplied Categories” ([templates/hdc/purchase/purchase_v2_suppliers.html:131](templates/hdc/purchase/purchase_v2_suppliers.html#L131)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Supplier directory has filtering and add/edit/status actions.  
**Page plan:** Make supplier search and category/site filters prominent; label statuses and place secondary actions in a menu.

### Suppliers by Site — `purchase/purchase_v2_suppliers_by_site`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/suppliers-by-site`.  
**Evidence:** table headings “Site”, “Supplier”, “Categories Supplied”, “Items”, “Deliveries” ([templates/hdc/purchase/purchase_v2_suppliers_by_site.html:95](templates/hdc/purchase/purchase_v2_suppliers_by_site.html#L95)); buttons “Filter” ([templates/hdc/purchase/purchase_v2_suppliers_by_site.html:79](templates/hdc/purchase/purchase_v2_suppliers_by_site.html#L79)). Source has 1 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Supplier/site reporting needs both relationship and actual delivery context.  
**Page plan:** Distinguish assigned supplier from actual supplier, show date filters and link to source records.

### Material Usage — `purchase/purchase_v2_usage`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/purchase-v2/usage`.  
**Evidence:** template heading “Record Usage” ([templates/hdc/purchase/purchase_v2_usage.html:33](templates/hdc/purchase/purchase_v2_usage.html#L33)); table headings “Material”, “Delivered”, “Used”, “Available”, “#” ([templates/hdc/purchase/purchase_v2_usage.html:132](templates/hdc/purchase/purchase_v2_usage.html#L132)). Source has 4 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Usage recording, editing and voiding sit beside the register in a long template.  
**Page plan:** Use a focused usage form with site/stock preview; show cost basis and make void consequences explicit.

### Supplier Ledger Print — `purchase/supplier_ledger_print`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/purchase-v2/suppliers/<int:supplier_id>/print`.  
**Evidence:** template heading “Supplier Ledger:” ([templates/hdc/purchase/supplier_ledger_print.html:20](templates/hdc/purchase/supplier_ledger_print.html#L20)); table headings “Date”, “Type”, “Description”, “Debit (PKR)”, “Credit (PKR)” ([templates/hdc/purchase/supplier_ledger_print.html:24](templates/hdc/purchase/supplier_ledger_print.html#L24)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A printable supplier ledger can lose identity or balance context on later pages.  
**Page plan:** Repeat supplier, date range and column headings; show opening/closing balances and currency.

## Reports

### Financial Position — `reports/financial_position`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/reports/position`.  
**Evidence:** table headings “Register”, “Period total”, “Date”, “Family”, “Counterparty” ([templates/hdc/reports/financial_position.html:154](templates/hdc/reports/financial_position.html#L154)); buttons “Apply” ([templates/hdc/reports/financial_position.html:22](templates/hdc/reports/financial_position.html#L22)). Source has 1 literal form(s) and 6 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Six tables represent different financial positions and could be confused with cash or profit.  
**Page plan:** Lead with definitions and as-of date; group assets and liabilities and link back to supporting ledgers.

### Reports — `reports/reports`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/reports`.  
**Evidence:** table headings “Stage”, “Status”, “Contract Value”, “Labour”, “Materials” ([templates/hdc/reports/reports.html:113](templates/hdc/reports/reports.html#L113)); buttons “Filter” ([templates/hdc/reports/reports.html:258](templates/hdc/reports/reports.html#L258)). Source has 6 literal form(s) and 7 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The reports page combines multiple filters, forms and tables in one long view.  
**Page plan:** Organize reports by question, keep date/scope visible and separate generation from results.

### Glance Report — `reports/reports_glance`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/reports/glance`.  
**Evidence:** table headings “Project”, “Net Profit”, “Receivable”, “Stage”, “Due” ([templates/hdc/reports/reports_glance.html:144](templates/hdc/reports/reports_glance.html#L144)). Source has 0 literal form(s) and 7 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A glance report includes several dense tables that can compete for attention.  
**Page plan:** Lead with decision-ready summaries, label time periods and let users expand detailed comparisons.

## Settings

### Settings — `settings/settings`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/settings`.  
**Evidence:** table headings “File”, “Modified”, “Size” ([templates/hdc/settings/settings.html:159](templates/hdc/settings/settings.html#L159)); buttons “Create Backup Now”, “Cleanup”, “Restore Uploaded Backup” ([templates/hdc/settings/settings.html:57](templates/hdc/settings/settings.html#L57)). Source has 9 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Settings includes multiple operational and potentially destructive actions in one template.  
**Page plan:** Group configuration, backups and maintenance; gate destructive actions with clear consequences and confirmation.

## Shared Expenses

### Expense Detail — `shared_expenses/expense_detail`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/shared/expenses/<int:expense_id>`.  
**Evidence:** template heading “Voided Not in Accounts” ([templates/hdc/shared_expenses/expense_detail.html:23](templates/hdc/shared_expenses/expense_detail.html#L23)); table headings “Sharing Party”, “Share”, “of Total”, “Paid the bill” ([templates/hdc/shared_expenses/expense_detail.html:64](templates/hdc/shared_expenses/expense_detail.html#L64)). Source has 6 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A shared expense combines split, Accounts state, audit and linked actions.  
**Page plan:** Use a concise status banner and separate split, payments and audit; make mismatch/reconciliation actions clear.

### Expense Form — `shared_expenses/expense_form`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/shared/expenses/<int:expense_id>/edit`, `/hdc/accounts/shared/expenses/new`.  
**Evidence:** template heading “What was spent” ([templates/hdc/shared_expenses/expense_form.html:71](templates/hdc/shared_expenses/expense_form.html#L71)); buttons “Add” ([templates/hdc/shared_expenses/expense_form.html:287](templates/hdc/shared_expenses/expense_form.html#L287)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The form combines spend details, Accounts posting and allocation splits.  
**Page plan:** Use stepwise sections and a live split-total check; retain values on errors and preview the posting.

### Shared Expenses — All Expenses — `shared_expenses/expenses`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/shared/expenses`.  
**Evidence:** template heading “Shared Expenses” ([templates/hdc/shared_expenses/expenses.html:20](templates/hdc/shared_expenses/expenses.html#L20)); table headings “Date”, “Expense”, “Category”, “Total”, “Paid By” ([templates/hdc/shared_expenses/expenses.html:109](templates/hdc/shared_expenses/expenses.html#L109)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A shared-expense register must distinguish total spend from each party’s share.  
**Page plan:** Label the amount basis, active filters and state; link to the split detail.

### Shared Expenses — Ledgers — `shared_expenses/ledger`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/shared`.  
**Evidence:** template heading “Shared Expense Ledgers Derived, never stored” ([templates/hdc/shared_expenses/ledger.html:28](templates/hdc/shared_expenses/ledger.html#L28)); table headings “Sharing Party”, “Share”, “Paid”, “Settled Out”, “Settled In” ([templates/hdc/shared_expenses/ledger.html:164](templates/hdc/shared_expenses/ledger.html#L164)). Source has 1 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Per-party and all-party running ledgers have different scopes.  
**Page plan:** Make the selected party and balance direction explicit; keep calculation basis alongside the results.

### Sharing Parties — Shared Expenses — `shared_expenses/parties`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/shared/parties`.  
**Evidence:** template heading “Sharing Parties” ([templates/hdc/shared_expenses/parties.html:23](templates/hdc/shared_expenses/parties.html#L23)); table headings “Party”, “Linked Account”, “Share”, “Balance”, “On New” ([templates/hdc/shared_expenses/parties.html:115](templates/hdc/shared_expenses/parties.html#L115)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Party setup and a directory of sharing parties occupy one screen.  
**Page plan:** Keep add and list distinct, show active state and prevent ambiguous party identities.

### Shared Expenses — Share Report — `shared_expenses/report`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/shared/report`.  
**Evidence:** template heading “Share Report” ([templates/hdc/shared_expenses/report.html:24](templates/hdc/shared_expenses/report.html#L24)); table headings “Date”, “Expense”, “Category”, “Total”, “Paid By” ([templates/hdc/shared_expenses/report.html:126](templates/hdc/shared_expenses/report.html#L126)). Source has 1 literal form(s) and 4 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A report combines allocation, party position, category and month views.  
**Page plan:** Show scope and reconciliation first, then separate the four views; explain allocated versus paid.

### Settlements — Shared Expenses — `shared_expenses/settlements`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/accounts/shared/settlements`.  
**Evidence:** template heading “Settlements” ([templates/hdc/shared_expenses/settlements.html:24](templates/hdc/shared_expenses/settlements.html#L24)); table headings “Date”, “From”, “To”, “Amount”, “Accounts” ([templates/hdc/shared_expenses/settlements.html:155](templates/hdc/shared_expenses/settlements.html#L155)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Settlement entry and history need a clear direction between parties.  
**Page plan:** Present From → To with currency and balance preview; label completed/voided status and confirm posting.

## Subcontractors

### Subcontractor Attendance — `subcontractors/subcontractor_attendance`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/subcontractor/<int:sid>/attendance_page`.  
**Evidence:** table headings “S.N”, “Worker Type”, “Date”, “Period”, “Days” ([templates/hdc/subcontractors/subcontractor_attendance.html:139](templates/hdc/subcontractors/subcontractor_attendance.html#L139)); buttons “Apply”, “Add Crew Entry”, “Open / Close” ([templates/hdc/subcontractors/subcontractor_attendance.html:35](templates/hdc/subcontractors/subcontractor_attendance.html#L35)). Source has 11 literal form(s) and 5 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Attendance, progress and related actions use five tables and eleven forms in one template.  
**Page plan:** Divide attendance entry, progress and history into focused sections, preserving worker, stage and date context.

### Subcontractor Ledger — `subcontractors/subcontractor_ledger`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/subcontractor/<int:sid>/ledger`.  
**Evidence:** table headings “Date”, “Type”, “Detail”, “Amount” ([templates/hdc/subcontractors/subcontractor_ledger.html:235](templates/hdc/subcontractors/subcontractor_ledger.html#L235)); buttons “Apply”, “Rebuild Missing History” ([templates/hdc/subcontractors/subcontractor_ledger.html:32](templates/hdc/subcontractors/subcontractor_ledger.html#L32)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A subcontractor ledger needs to distinguish contract value, earned amount and payments.  
**Page plan:** Explain balance basis and stage context; align detail, total and print output.

### Subcontractor Ledger Print — `subcontractors/subcontractor_ledger_print`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/subcontractors/<int:sid>/ledger/print`.  
**Evidence:** template heading “Subcontractor Ledger:” ([templates/hdc/subcontractors/subcontractor_ledger_print.html:20](templates/hdc/subcontractors/subcontractor_ledger_print.html#L20)); table headings “Date”, “Event Type”, “Description”, “Amount (PKR)” ([templates/hdc/subcontractors/subcontractor_ledger_print.html:24](templates/hdc/subcontractors/subcontractor_ledger_print.html#L24)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Printed entries need clear stage and subcontractor identity.  
**Page plan:** Show reporting period and balance basis, repeat headers and check long notes.

### Subcontractor Payments — `subcontractors/subcontractor_payment`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/subcontractor/<int:sid>/payments`.  
**Evidence:** table headings “Date”, “Type”, “Project”, “Stage”, “Notes” ([templates/hdc/subcontractors/subcontractor_payment.html:97](templates/hdc/subcontractors/subcontractor_payment.html#L97)); buttons “Pay Now”, “Pay” ([templates/hdc/subcontractors/subcontractor_payment.html:77](templates/hdc/subcontractors/subcontractor_payment.html#L77)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Payment entry must show the payee, source account and outstanding context together.  
**Page plan:** Preview the financial effect, label required fields and confirm before posting.

### Subcontractor Worker Ledger — `subcontractors/subcontractor_worker_ledger`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/subcontractor/<int:sid>/workers/<int:wid>/ledger`.  
**Evidence:** table headings “Date”, “Stage”, “Labours”, “Rate/day”, “Earned” ([templates/hdc/subcontractors/subcontractor_worker_ledger.html:67](templates/hdc/subcontractors/subcontractor_worker_ledger.html#L67)); buttons “Apply”, “Pay Now” ([templates/hdc/subcontractors/subcontractor_worker_ledger.html:23](templates/hdc/subcontractors/subcontractor_worker_ledger.html#L23)). Source has 2 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Worker and subcontractor balances can be mistaken for one another.  
**Page plan:** Keep both identities in the heading and distinguish attendance, earning and payment rows.

### Subcontractors — `subcontractors/subcontractors`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/subcontractors`.  
**Evidence:** template heading “Edit Subcontractor” ([templates/hdc/subcontractors/subcontractors.html:176](templates/hdc/subcontractors/subcontractors.html#L176)); table headings “Code”, “Name”, “Phone”, “Work Type”, “Project” ([templates/hdc/subcontractors/subcontractors.html:73](templates/hdc/subcontractors/subcontractors.html#L73)). Source has 4 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The directory combines registration, editing and worker/project associations.  
**Page plan:** Prioritize search and status, clearly label the owning project and group secondary actions.

## Timekeeping

### Attendance — `timekeeping/attendance`
**Priority:** P2 — focused follow-up.  
**Route:** no direct literal render found by the static route scan; check dynamic rendering/legacy use.  
**Evidence:** table headings “Date”, “Worker”, “Project”, “Stage”, “Hours” ([templates/hdc/timekeeping/attendance.html:77](templates/hdc/timekeeping/attendance.html#L77)); buttons “Save” ([templates/hdc/timekeeping/attendance.html:57](templates/hdc/timekeeping/attendance.html#L57)). Source has 2 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Attendance entry and history combine date, worker and status choices.  
**Page plan:** Keep selected date visible, make status labels explicit and show save/error feedback.

### Timekeeping — `timekeeping/timekeeping`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/attendance`, `/hdc/timekeeping`.  
**Evidence:** template heading “Add Site Allocation” ([templates/hdc/timekeeping/timekeeping.html:84](templates/hdc/timekeeping/timekeeping.html#L84)); table headings “S.N”, “Worker”, “Status”, “Site Allocations”, “Working Hrs” ([templates/hdc/timekeeping/timekeeping.html:30](templates/hdc/timekeeping/timekeeping.html#L30)). Source has 5 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Timekeeping combines allocations, entries and multiple actions in a long template.  
**Page plan:** Lead with date and project selection, simplify repeated worker entry and preview total hours before save.

### Edit Attendance Entry — `timekeeping/timekeeping_edit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/timekeeping/<int:tid>/edit`.  
**Evidence:** buttons “Save Changes” ([templates/hdc/timekeeping/timekeeping_edit.html:53](templates/hdc/timekeeping/timekeeping_edit.html#L53)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Editing a time record can affect hours and wages.  
**Page plan:** Show original time, worker, stage and recalculated wage before confirming.

### Timekeeping Status — `timekeeping/timekeeping_status`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/timekeeping/status`.  
**Evidence:** template heading “Worker Status Details” ([templates/hdc/timekeeping/timekeeping_status.html:9](templates/hdc/timekeeping/timekeeping_status.html#L9)); table headings “Code”, “Worker”, “Trade”, “Project”, “Stage” ([templates/hdc/timekeeping/timekeeping_status.html:75](templates/hdc/timekeeping/timekeeping_status.html#L75)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Worker status details can be hard to compare across dates.  
**Page plan:** Show worker and date range, highlight exceptions and link to the underlying entry.

## Tool Rental

### Tool Audit — `tool_rental/tool_audit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/audit`.  
**Evidence:** table headings “Tool”, “Total owned”, “Where the book says it is”, “Store”, “Sites” ([templates/hdc/tool_rental/tool_audit.html:284](templates/hdc/tool_rental/tool_audit.html#L284)); buttons “Apply” ([templates/hdc/tool_rental/tool_audit.html:151](templates/hdc/tool_rental/tool_audit.html#L151)). Source has 1 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Physical-audit setup and stock reconciliation involve multiple contexts.  
**Page plan:** Explain the audit scope and workflow from count to review to close; preserve unsaved counts.

### Tool Audit Sheet — `tool_rental/tool_audit_sheet`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/audit/<int:audit_id>`, `/hdc/tool-rental/audit/count`.  
**Evidence:** table headings “Tool”, “Book says”, “Why it should be here”, “Counted”, “Damaged” ([templates/hdc/tool_rental/tool_audit_sheet.html:180](templates/hdc/tool_rental/tool_audit_sheet.html#L180)); buttons “Save count”, “Save & adjust now”, “Adjust stock to the count” ([templates/hdc/tool_rental/tool_audit_sheet.html:117](templates/hdc/tool_rental/tool_audit_sheet.html#L117)). Source has 5 literal form(s) and 5 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** An audit sheet has five tables and multiple actions, increasing the risk of losing place.  
**Page plan:** Keep audit status/location visible, group counted items and validate differences before closing.

### HDC Tools — `tool_rental/tool_dashboard`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/dashboard`.  
**Evidence:** table headings “Tool Item”, “Code”, “Category”, “Total Owned”, “In Store” ([templates/hdc/tool_rental/tool_dashboard.html:112](templates/hdc/tool_rental/tool_dashboard.html#L112)); buttons “Filter” ([templates/hdc/tool_rental/tool_dashboard.html:101](templates/hdc/tool_rental/tool_dashboard.html#L101)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A tool overview has to distinguish owned, rented and available stock.  
**Page plan:** Group inventory versus rental actions, show the basis of stock totals and link to details.

### Tools Glance — `tool_rental/tool_glance`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/glance`.  
**Evidence:** table headings “#”, “Tool Name & Serial”, “Tool Code”, “Store / Site Status”, “In Store / On Site” ([templates/hdc/tool_rental/tool_glance.html:48](templates/hdc/tool_rental/tool_glance.html#L48)); buttons “Search” ([templates/hdc/tool_rental/tool_glance.html:26](templates/hdc/tool_rental/tool_glance.html#L26)). Source has 1 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A glance view has multiple tool summaries that may use different scopes.  
**Page plan:** Show location/date scope above metrics and label available, rented and lost quantities.

### Tool Inventory — `tool_rental/tool_inventory`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/inventory`.  
**Evidence:** table headings “Code”, “Tool”, “Owned”, “In Store”, “Rented” ([templates/hdc/tool_rental/tool_inventory.html:256](templates/hdc/tool_rental/tool_inventory.html#L256)); buttons “Add Category”, “Add Tool to Inventory”, “Purchase Stock” ([templates/hdc/tool_rental/tool_inventory.html:47](templates/hdc/tool_rental/tool_inventory.html#L47)). Source has 7 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Inventory list combines search, stock entry, purchase and edit forms.  
**Page plan:** Prioritize tool search and location balance; separate purchase/add-stock actions and expose category clearly.

### Tool New Rental — `tool_rental/tool_new_rental`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/tool-rental/<int:rental_id>/edit`, `/hdc/tool-rental/new`.  
**Evidence:** template heading “Edit Rental · New Rental” ([templates/hdc/tool_rental/tool_new_rental.html:58](templates/hdc/tool_rental/tool_new_rental.html#L58)); table headings “Rental”, “Site or customer”, “Charge”, “Rent still due”, “Tools to return” ([templates/hdc/tool_rental/tool_new_rental.html:693](templates/hdc/tool_rental/tool_new_rental.html#L693)). Source has 1 literal form(s) and 3 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A 2,339-line template contains rental creation/editing and multi-step tool selection.  
**Page plan:** Break the flow into party, location, tools and financial review; keep one persistent summary and validate each step.

### Tool Position — `tool_rental/tool_position`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/tool/<int:tool_id>`.  
**Evidence:** table headings “Location”, “Qty”, “How it got there”, “Days out”, “Rental” ([templates/hdc/tool_rental/tool_position.html:119](templates/hdc/tool_rental/tool_position.html#L119)); buttons “Change / remove photoAdd photo”, “Add Stock”, “Scrap” ([templates/hdc/tool_rental/tool_position.html:34](templates/hdc/tool_rental/tool_position.html#L34)). Source has 0 literal form(s) and 4 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The position screen presents several tables that can be confused across holders or sites.  
**Page plan:** Keep tool identity visible, label holder/location and distinguish quantity from value.

### Tool Rentals — `tool_rental/tool_rental`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental`.  
**Evidence:** template heading “Tool Rentals” ([templates/hdc/tool_rental/tool_rental.html:28](templates/hdc/tool_rental/tool_rental.html#L28)); table headings “Rental”, “Site or customer”, “Tools”, “Rent still due”, “Tools to return” ([templates/hdc/tool_rental/tool_rental.html:132](templates/hdc/tool_rental/tool_rental.html#L132)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Rental directory combines search, status and multiple row actions.  
**Page plan:** Make status, customer/site, dates and outstanding amount scannable; label actions for touch and assistive technology.

### Tool Rental Detail — `tool_rental/tool_rental_detail`
**Priority:** P1 — priority workflow.  
**Direct route(s) found:** `/hdc/tool-rental/<int:rental_id>`.  
**Evidence:** table headings “Tool & Out-of-Store Serial Markings”, “Qty Rented”, “Returned”, “Pending”, “Rate” ([templates/hdc/tool_rental/tool_rental_detail.html:94](templates/hdc/tool_rental/tool_rental_detail.html#L94)); buttons “Cancel”, “Void”, “Submit Return + Post to Cash/Bank” ([templates/hdc/tool_rental/tool_rental_detail.html:218](templates/hdc/tool_rental/tool_rental_detail.html#L218)). Source has 8 literal form(s) and 6 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Rental detail combines transfers, returns, payments and history in a large template.  
**Page plan:** Separate the timeline from each transaction flow; show pending quantities and balances beside every action.

### Tool Rental Reports — `tool_rental/tool_reports`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/reports`.  
**Evidence:** table headings “Date”, “Tool”, “Qty”, “Unit”, “Total” ([templates/hdc/tool_rental/tool_reports.html:68](templates/hdc/tool_rental/tool_reports.html#L68)); buttons “Generate”, “Restore”, “View” ([templates/hdc/tool_rental/tool_reports.html:54](templates/hdc/tool_rental/tool_reports.html#L54)). Source has 2 literal form(s) and 8 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Eight tables and filters put several reporting questions on one screen.  
**Page plan:** Use named report sections, keep filters and date range visible and support source drilldown.

### Track by Serial — `tool_rental/tool_serial_tracking`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/serials`.  
**Evidence:** table headings “Serial Piece”, “Photo”, “Tool”, “Current Location”, “Status” ([templates/hdc/tool_rental/tool_serial_tracking.html:79](templates/hdc/tool_rental/tool_serial_tracking.html#L79)); buttons “Rebuild missing markings”, “Search”, “View” ([templates/hdc/tool_rental/tool_serial_tracking.html:27](templates/hdc/tool_rental/tool_serial_tracking.html#L27)). Source has 2 literal form(s) and 2 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Serial tracking has filters and row actions that must preserve serial/tool identity.  
**Page plan:** Prioritize serial search and status, show current holder/location and expose traceable history.

### Tool Serials Create — `tool_rental/tool_serials_create`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/inventory/<int:tool_id>/serials/create`.  
**Evidence:** table headings “Tool No / Serial Marking”, “Photo”, “Availability”, “Current Location”, “Condition” ([templates/hdc/tool_rental/tool_serials_create.html:86](templates/hdc/tool_rental/tool_serials_create.html#L86)); buttons “Generate Serial Markings” ([templates/hdc/tool_rental/tool_serials_create.html:64](templates/hdc/tool_rental/tool_serials_create.html#L64)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Bulk serial creation can create many records in one action.  
**Page plan:** Preview the range/list, detect duplicates before posting and provide a clear cancel path.

### Tool Tracking — `tool_rental/tool_tracking`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/tracking`.  
**Evidence:** template heading “— Full Tool Details” ([templates/hdc/tool_rental/tool_tracking.html:122](templates/hdc/tool_rental/tool_tracking.html#L122)); table headings “Current Location”, “Tools at This Location”, “Qty”, “Rentals / Attention”, “Details” ([templates/hdc/tool_rental/tool_tracking.html:68](templates/hdc/tool_rental/tool_tracking.html#L68)). Source has 1 literal form(s) and 3 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Tracking mixes tool details with location and movement views.  
**Page plan:** Show selected tool and current location first, then a chronological movement history.

### HDC Tool Transaction — `tool_rental/tool_txn`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/tool-rental/transaction`.  
**Evidence:** template heading “HDC Tool Transaction” ([templates/hdc/tool_rental/tool_txn.html:136](templates/hdc/tool_rental/tool_txn.html#L136)); table headings “#”, “Tool”, “Pieces / serial”, “Qty”, “Rate (PKR)” ([templates/hdc/tool_rental/tool_txn.html:251](templates/hdc/tool_rental/tool_txn.html#L251)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Tool transactions combine multiple transaction types and conditional fields in one large form.  
**Page plan:** Start with a clear intent chooser, reveal only applicable fields and preview stock/money effects.

## Users

### Event Recorder — `users/event_recorder`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/event-recorder`.  
**Evidence:** table headings “Date/Time”, “User”, “Event”, “Entity”, “Description” ([templates/hdc/users/event_recorder.html:69](templates/hdc/users/event_recorder.html#L69)); buttons “Apply” ([templates/hdc/users/event_recorder.html:52](templates/hdc/users/event_recorder.html#L52)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The event list needs clear actor, time and action context.  
**Page plan:** Offer date/actor/action filters and a readable detail view without exposing sensitive fields.

### User Management — `users/users`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/users`.  
**Evidence:** table headings “#”, “Username”, “Password”, “Role / Access”, “Status” ([templates/hdc/users/users.html:66](templates/hdc/users/users.html#L66)); buttons “Create User”, “Access”, “Password / reset” ([templates/hdc/users/users.html:55](templates/hdc/users/users.html#L55)). Source has 5 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** User management includes several create/edit/access actions on one page.  
**Page plan:** Separate user identity, role, page access and record access; preview the effective permissions before save.

## Workers

### Labour Card — `workers/labour_card`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/labour-card`.  
**Evidence:** template heading “Select a worker — his card will appear here” ([templates/hdc/workers/labour_card.html:84](templates/hdc/workers/labour_card.html#L84)); table headings “#”, “Site”, “Days Worked”, “Overtime (hrs)”, “Amount (PKR)” ([templates/hdc/workers/labour_card.html:199](templates/hdc/workers/labour_card.html#L199)). Source has 1 literal form(s) and 5 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Labour card combines worker selection and several detailed tables in a large screen.  
**Page plan:** Keep worker and period visible; group attendance, wages and payments and label each balance.

### Trades — `workers/trades`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/trades`.  
**Evidence:** template heading “Add Trade” ([templates/hdc/workers/trades.html:98](templates/hdc/workers/trades.html#L98)); table headings “Trade Name”, “Created”, “Actions” ([templates/hdc/workers/trades.html:35](templates/hdc/workers/trades.html#L35)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Trade setup and row actions share a directory.  
**Page plan:** Clarify active state and usage; ensure rename/suspend consequences are visible.

### Worker Advance — `workers/worker_advance`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/workers/<int:wid>/advance`.  
**Evidence:** buttons “Record Advance” ([templates/hdc/workers/worker_advance.html:53](templates/hdc/workers/worker_advance.html#L53)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** An advance is a financial posting associated with a worker.  
**Page plan:** Show worker, available account and balance; require a reason where needed and preview the posting.

### Worker Ledger — `workers/worker_ledger`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/workers/<int:wid>/ledger`.  
**Evidence:** table headings “Date”, “Type”, “Project”, “Earned (+)”, “Advanced (-)” ([templates/hdc/workers/worker_ledger.html:168](templates/hdc/workers/worker_ledger.html#L168)); buttons “Apply filter”, “Restore”, “Void” ([templates/hdc/workers/worker_ledger.html:149](templates/hdc/workers/worker_ledger.html#L149)). Source has 3 literal form(s) and 4 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A worker ledger combines wage, advance and payment entries and multiple actions.  
**Page plan:** Make opening balance, type and direction explicit; show period and links to underlying records.

### Edit Ledger Entry — `workers/worker_ledger_entry_edit`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/office-management/staff/<int:sid>/ledger/<int:lid>/edit`, `/hdc/workers/<int:wid>/ledger/<int:lid>/edit`.  
**Evidence:** buttons “Save Changes” ([templates/hdc/workers/worker_ledger_entry_edit.html:103](templates/hdc/workers/worker_ledger_entry_edit.html#L103)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Editing a worker ledger entry can alter an outstanding balance.  
**Page plan:** Show original entry and impact; distinguish edit from reversal and preserve reason/context.

### Worker Ledger Print — `workers/worker_ledger_print`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/workers/<int:wid>/ledger/print`.  
**Evidence:** template heading “Worker Ledger: ()” ([templates/hdc/workers/worker_ledger_print.html:20](templates/hdc/workers/worker_ledger_print.html#L20)); table headings “Date”, “Type”, “Description”, “Amount (PKR)” ([templates/hdc/workers/worker_ledger_print.html:24](templates/hdc/workers/worker_ledger_print.html#L24)). Source has 0 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** The printed worker ledger needs correct identity and consistent amount direction.  
**Page plan:** Repeat worker name, period and table headings; include opening and closing totals.

### Worker Payment — `workers/worker_payment`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/workers/<int:wid>/payment`.  
**Evidence:** buttons “Record Payment” ([templates/hdc/workers/worker_payment.html:77](templates/hdc/workers/worker_payment.html#L77)). Source has 1 literal form(s) and 0 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Payment input needs clear worker, account and amount context.  
**Page plan:** Show outstanding balance and posting preview; clearly label payment direction and confirmation.

### Worker Rate — `workers/worker_rate`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/workers/<int:wid>/rate`.  
**Evidence:** table headings “Effective From”, “Old Rate”, “New Rate”, “Reason” ([templates/hdc/workers/worker_rate.html:58](templates/hdc/workers/worker_rate.html#L58)); buttons “Update Rate” ([templates/hdc/workers/worker_rate.html:48](templates/hdc/workers/worker_rate.html#L48)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Rates and changes need date/effective-period context.  
**Page plan:** Show current rate and effective dates; explain impact on existing versus future work.

### Worker Statement — `workers/worker_statement`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/workers/<int:wid>/statement`.  
**Evidence:** table headings “Date”, “Type”, “Project / Stage”, “Earned”, “Advance” ([templates/hdc/workers/worker_statement.html:162](templates/hdc/workers/worker_statement.html#L162)); buttons “Print / Save PDF”, “Apply” ([templates/hdc/workers/worker_statement.html:115](templates/hdc/workers/worker_statement.html#L115)). Source has 1 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** A statement combines filters and ledger information for an individual worker.  
**Page plan:** Show worker, date range and opening/closing position; align print/export with selected filters.

### Workers — `workers/workers`
**Priority:** P2 — focused follow-up.  
**Direct route(s) found:** `/hdc/workers`.  
**Evidence:** template heading “Workers ()” ([templates/hdc/workers/workers.html:9](templates/hdc/workers/workers.html#L9)); table headings “Code”, “Name”, “Role”, “Daily Wage”, “Hourly Rate” ([templates/hdc/workers/workers.html:178](templates/hdc/workers/workers.html#L178)). Source has 3 literal form(s) and 1 literal table(s); branches and included components may change the rendered screen.  
**Concern / bad practice to verify:** Worker directory combines listing, search, creation and editing.  
**Page plan:** Prioritize worker lookup and status; group create/edit fields and keep ledger/pay actions labelled.

## Shared components, partials and cross-page dependencies

These are not all standalone pages; changes here can affect every page that includes them.

### Shared transaction form — `accounts/_new_transaction_form`

**Evidence:** [templates/hdc/accounts/_new_transaction_form.html:1](templates/hdc/accounts/_new_transaction_form.html#L1); 1 literal form(s), 0 literal table(s).  
**Concern:** Required fields change with intent; material items and dependent controls need consistent labels and error messages.  
**Plan:** Test every direction/category/party combination, keyboard flow and recovery after server validation; expose exact monetary effect before save.

### Transaction modals — `accounts/_new_transaction_modals`

**Evidence:** [templates/hdc/accounts/_new_transaction_modals.html:1](templates/hdc/accounts/_new_transaction_modals.html#L1); 3 literal form(s), 0 literal table(s).  
**Concern:** Modal focus, cancellation and nested overlays are not verifiable from template text.  
**Plan:** Verify focus trap, escape/close and restoration while preserving the main form draft.

### Shared party fields — `parties/_party_form_fields`

**Evidence:** [templates/hdc/parties/_party_form_fields.html:1](templates/hdc/parties/_party_form_fields.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** The same fields appear in multiple contexts and need consistent naming and validation.  
**Plan:** Use persistent labels, normalized contact input and identical inline errors wherever embedded.

### Stage subcontractor picker — `projects/_stage_subcontractor_picker`

**Evidence:** [templates/hdc/projects/_stage_subcontractor_picker.html:1](templates/hdc/projects/_stage_subcontractor_picker.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** Dependent stage and subcontractor controls can hide invalid selections.  
**Plan:** Use searchable, labelled controls, clear dependent values on change and test keyboard-only selection.

### Searchable combo component — `shared/_combo_field`

**Evidence:** [templates/hdc/shared/_combo_field.html:1](templates/hdc/shared/_combo_field.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** Custom combos carry accessibility and keyboard-navigation risk despite a native fallback.  
**Plan:** Test screen readers, arrow/escape/enter, no-JS fallback, labels and dynamic updates.

### Cost print stylesheet — `shared/_cost_print_styles`

**Evidence:** [templates/hdc/shared/_cost_print_styles.html:1](templates/hdc/shared/_cost_print_styles.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** Print styles affect multiple cost views and can hide interactive context or closed details.  
**Plan:** Test A4/landscape, multipage totals, hierarchy, filters and intentionally collapsed item detail.

### Shared page header — `shared/_page_head`

**Evidence:** [templates/hdc/shared/_page_head.html:1](templates/hdc/shared/_page_head.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** Inconsistent adoption can produce multiple page-heading patterns.  
**Plan:** Standardize title, secondary context and one primary action across pages.

### Shared pagination — `shared/_pagination`

**Evidence:** [templates/hdc/shared/_pagination.html:1](templates/hdc/shared/_pagination.html#L1); 1 literal form(s), 0 literal table(s).  
**Concern:** Pagination can lose filter context or be difficult to use with a keyboard.  
**Plan:** Preserve query parameters and announce current page and previous/next state.

### Result feedback dialog — `shared/_result_dialog`

**Evidence:** [templates/hdc/shared/_result_dialog.html:1](templates/hdc/shared/_result_dialog.html#L1); 1 literal form(s), 0 literal table(s).  
**Concern:** Global success/error feedback may compete with inline errors or interrupt keyboard focus.  
**Plan:** Standardize severity, focus and dismiss behavior; keep field-specific errors beside inputs.

### Section navigation — `shared/_section_nav`

**Evidence:** [templates/hdc/shared/_section_nav.html:1](templates/hdc/shared/_section_nav.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** A horizontal rail may compete with sidebar navigation and overflow on smaller screens.  
**Plan:** Clarify active state, preserve keyboard access and test phone overflow and permission-filtered tabs.

### Shared UI macros — `shared/_ui`

**Evidence:** [templates/hdc/shared/_ui.html:1](templates/hdc/shared/_ui.html#L1); 1 literal form(s), 0 literal table(s).  
**Concern:** Shared controls propagate both improvements and defects to many pages.  
**Plan:** Document accessible names, responsive variants and consistent empty/error patterns, with component tests.

### Application shell — `shared/base`

**Evidence:** [templates/hdc/shared/base.html:1](templates/hdc/shared/base.html#L1); 1 literal form(s), 0 literal table(s).  
**Concern:** Sidebar, topbar, flashes, navigation, theme, scripts and global styles all meet in one shell.  
**Plan:** Simplify navigation hierarchy; test focus, theme contrast, responsive layout, sign-out and no-JS fallback across roles.

### Access denied page — `shared/forbidden`

**Evidence:** [templates/hdc/shared/forbidden.html:1](templates/hdc/shared/forbidden.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** A blocked screen needs an understandable recovery path without leaking protected data.  
**Plan:** Explain access is restricted and offer safe permitted navigation or an access request route.

### Shared-expense section navigation — `shared_expenses/_nav`

**Evidence:** [templates/hdc/shared_expenses/_nav.html:1](templates/hdc/shared_expenses/_nav.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** A local navigation bar can duplicate or disagree with global navigation.  
**Plan:** Keep the active tab and permission filtering consistent with the shared shell.

### Tool audit line — `tool_rental/_audit_line`

**Evidence:** [templates/hdc/tool_rental/_audit_line.html:1](templates/hdc/tool_rental/_audit_line.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** This shared fragment appears in multiple tool workflows, so inconsistent labels or state handling propagate.  
**Plan:** Test it in each host page for keyboard, mobile, empty/error state and permission consistency.

### Tool scope note — `tool_rental/_scope_note`

**Evidence:** [templates/hdc/tool_rental/_scope_note.html:1](templates/hdc/tool_rental/_scope_note.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** This shared fragment appears in multiple tool workflows, so inconsistent labels or state handling propagate.  
**Plan:** Test it in each host page for keyboard, mobile, empty/error state and permission consistency.

### Tool stock forms — `tool_rental/_stock_forms`

**Evidence:** [templates/hdc/tool_rental/_stock_forms.html:1](templates/hdc/tool_rental/_stock_forms.html#L1); 2 literal form(s), 0 literal table(s).  
**Concern:** This shared fragment appears in multiple tool workflows, so inconsistent labels or state handling propagate.  
**Plan:** Test it in each host page for keyboard, mobile, empty/error state and permission consistency.

### Tool photo — `tool_rental/_tool_photo`

**Evidence:** [templates/hdc/tool_rental/_tool_photo.html:1](templates/hdc/tool_rental/_tool_photo.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** This shared fragment appears in multiple tool workflows, so inconsistent labels or state handling propagate.  
**Plan:** Test it in each host page for keyboard, mobile, empty/error state and permission consistency.

### Tool photo dialogs — `tool_rental/_tool_photo_dialogs`

**Evidence:** [templates/hdc/tool_rental/_tool_photo_dialogs.html:1](templates/hdc/tool_rental/_tool_photo_dialogs.html#L1); 1 literal form(s), 0 literal table(s).  
**Concern:** This shared fragment appears in multiple tool workflows, so inconsistent labels or state handling propagate.  
**Plan:** Test it in each host page for keyboard, mobile, empty/error state and permission consistency.

### Tools navigation — `tool_rental/_tools_nav`

**Evidence:** [templates/hdc/tool_rental/_tools_nav.html:1](templates/hdc/tool_rental/_tools_nav.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** This shared fragment appears in multiple tool workflows, so inconsistent labels or state handling propagate.  
**Plan:** Test it in each host page for keyboard, mobile, empty/error state and permission consistency.

### Page-permission editor — `users/_permission_editor`

**Evidence:** [templates/hdc/users/_permission_editor.html:1](templates/hdc/users/_permission_editor.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** Permission matrices can be difficult to scan and errors can over-grant access.  
**Plan:** Group by task, show inherited/effective access and provide a clear review before saving.

### Record-permission editor — `users/_record_access_editor`

**Evidence:** [templates/hdc/users/_record_access_editor.html:1](templates/hdc/users/_record_access_editor.html#L1); 0 literal form(s), 0 literal table(s).  
**Concern:** Record-level access is easy to confuse with page-level access.  
**Plan:** Separate read/write/delete and show explicit selected records and effective access before save.

## Practical definition of done for each redesigned page

- A user can identify the page, current project/person/date and the single primary action without reading every card.
- Labels are programmatically associated; icon-only controls have names; focus order, keyboard operation and errors are verified in a real browser.
- Small screens can reach all data and actions; tables either scroll intentionally or use labelled cards, without hiding amounts or controls.
- Empty, loading, no-results, error, saved, voided and permission-limited states are clear where applicable.
- Every displayed total states its scope, unit and basis; exports and printed output use the intended filters and reconcile with the screen.
- Actions that move money, alter stock, change permissions or void records include an accurate preview/confirmation and retain server-side checks.
- Owners review before/after screenshots and test at least one realistic complete task; capture unresolved issues with screenshots and reproduction steps.
