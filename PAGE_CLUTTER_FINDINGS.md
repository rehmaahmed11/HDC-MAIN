# Page clutter and mess — findings list

**Scope:** review of the current page templates and the earlier UI audit. This is a source-based list of clutter candidates, not a visual inspection of every page in a browser. Some sections appear only for certain records, permissions or states. No item below is a recommendation to delete a feature or data. Pages not listed do not have a specific clutter finding confirmed by this review; that does not guarantee they are visually clean.

## Shared across the app

1. **Navigation:** the main sidebar, top bar and separate section navigation rails can appear together, so users have several places to look for navigation. Source: `templates/hdc/shared/base.html`, `templates/hdc/shared/_section_nav.html`.
2. **Long data tables:** project costs, purchases, payroll, tools and reports contain wide, multi-column tables, sometimes with actions and detailed text in the same row. Whether any content is clipped needs browser testing.
3. **Explanations mixed with work areas:** some pages put long informational alerts or helper text alongside filters, buttons and tables, adding to the amount a user must scan.
4. **Many differently labelled totals:** cost, cash flow, stock, usage, balances and profit are shown in several modules. These are different measures, but their labels and context vary across screens.
5. **Page and modal actions together:** many list pages also contain add forms and edit/void dialogs. Template counts do not mean all dialogs are visible at once, but the combination makes the workflow harder to inspect and maintain.

## Projects

6. **Project detail:** stage controls, financial breakdown, owner payments, subcontractors, time entries, material purchases and supplier information share one long page. The template contains 9 tables and 18 forms, including conditional content. Source: `templates/hdc/projects/project_detail.html`.
7. **Project detail header:** client identity, party links, client ledger information, status badges, action buttons and the project section navigation can all appear near the top.
8. **Project costs:** four KPI cards, an explanatory summary note, view tabs, several filters, data tables and a material-scope note share the screen. Which controls appear depends on the selected view. Source: `templates/hdc/projects/project_costs.html`.
9. **Project costs → Material hierarchy:** category and subcategory sections contain material tables, and each material can contain another entry table. Large projects may require repeated expanding and scanning.
10. **Project costs → By stage:** stage cards contain category totals and expandable item tables, while unassigned costs are summarized separately below. This separates related information across the page.
11. **Stage form:** stage identity, financial details and subcontractor-related controls share the same editing flow. Source: `templates/hdc/projects/stage_form.html`.
12. **Stage ledger:** summary cards, chronological records and export controls share a page; users must distinguish the overall figures from individual entries. Source: `templates/hdc/projects/stage_ledger.html`.

## Purchase and materials

13. **Categories:** the top contains category/material/purchase badges and links, followed by an “All Categories” row repeating links to other Purchase screens. Source: `templates/hdc/purchase/purchase_v2_categories.html`.
14. **Categories:** adding a category, bulk assigning items, re-applying purchase categories, category totals and edit actions are collected on the same page.
15. **Material hierarchy:** subcategory creation and management sit above separate Purchase-material and legacy-material tables; each material row contains category and subcategory selectors plus its own Save button. Search is now available. Source: `templates/hdc/purchase/material_hierarchy.html`.
16. **Material hierarchy:** the same material name may appear in both Purchase and legacy lists, with separate classifications and record IDs. This requires careful scanning to identify which record is being edited.
17. **Materials catalog:** add-material fields, a hierarchy-management link, category filters, stock columns and row actions appear together. Source: `templates/hdc/purchase/purchase_v2_materials.html`.
18. **Purchase orders:** the page combines a multi-item purchase form, purchase-order list, filters and editing controls. Source: `templates/hdc/purchase/purchase_v2_purchases.html`.
19. **Deliveries:** recording a delivery, shifting stock, delivery history, pending purchases, and edit/void dialogs belong to the same page template. Source: `templates/hdc/purchase/purchase_v2_delivered.html`.
20. **Stock:** a totals summary, filters, material summary, delivery log and delivery edit/shift/void controls share one screen. Source: `templates/hdc/purchase/purchase_v2_stock.html`.
21. **Usage:** recording usage, stock summary, log filters, usage records and edit/void dialogs share the page. Source: `templates/hdc/purchase/purchase_v2_usage.html`.
22. **Supplier detail:** category assignments, site associations, record-purchase and record-payment forms, material creation and purchase history are combined. Source: `templates/hdc/purchase/purchase_v2_supplier_detail.html`.
23. **Item detail:** purchase, delivery/stock movement and usage history appear as separate tables on the same page; their quantities represent different events. Source: `templates/hdc/purchase/purchase_v2_item_detail.html`.
24. **Suppliers by site:** supplier/site relationships and actual supplied categories/items are shown together with filters and multiple tables. Source: `templates/hdc/purchase/purchase_v2_suppliers_by_site.html`.

## Accounts and cash flow

25. **Accounts:** quick actions, account and transaction creation, transaction editing, suspended accounts and the ledger workspace coexist in one large template. Source: `templates/hdc/accounts/accounts.html`.
26. **Manage Accounts:** account groups, status views and account actions appear together, adding multiple levels of selection to one page. Source: `templates/hdc/accounts/accounts_manage.html`.
27. **All Entries:** a detailed ledger, filters and transaction-editing controls coexist. Source: `templates/hdc/accounts/accounts_entries.html`.
28. **Books Check:** five tables are defined in the reconciliation template; the user may need to scan multiple comparison sections to identify a mismatch. Source: `templates/hdc/accounts/accounts_reconciliation.html`.
29. **Cash-flow history:** search, advanced filters, transaction rows, status and row actions share one register. Source: `templates/hdc/accounts/cashflow_register.html`.
30. **Cash-flow report:** report filters, daily cash flow, category and account breakdowns are on one page. Source: `templates/hdc/accounts/cashflow_report.html`.
31. **Loan detail:** loan status, record-movement form, movement history, terms and write-off controls share a page; some controls are conditional. Source: `templates/hdc/accounts/loan_detail.html`.
32. **Transaction receipt:** transaction details, material purchase details, cash movement and posting breakdown are present in a single receipt template. Source: `templates/hdc/accounts/transaction_receipt.html`.

## Shared expenses

33. **Shared-expense detail:** split, Accounts-side information, status/audit, traceability and several actions appear together. Source: `templates/hdc/shared_expenses/expense_detail.html`.
34. **Shared-expense form:** spend details, account posting and allocation splits are part of the same form. Source: `templates/hdc/shared_expenses/expense_form.html`.
35. **Share report:** “Who Shares What,” party position, category and month sections are shown together in multiple tables. Source: `templates/hdc/shared_expenses/report.html`.
36. **Settlements:** settlement entry and settlement history share the screen. Source: `templates/hdc/shared_expenses/settlements.html`.

## Workforce, subcontractors and payroll

37. **Timekeeping:** the daily attendance sheet, site allocation controls, filters and recent attendance are combined. Source: `templates/hdc/timekeeping/timekeeping.html`.
38. **Subcontractor attendance:** crew attendance, new-worker controls, earned/paid/payable information and a daily register are in one template with multiple forms and tables. Source: `templates/hdc/subcontractors/subcontractor_attendance.html`.
39. **Labour card:** worker/date selection, site-wise work, summaries and several detail tables appear together. Source: `templates/hdc/workers/labour_card.html`.
40. **Worker ledger:** worker information, attendance records, tip trace, settlement trace and ledger actions share the page. Source: `templates/hdc/workers/worker_ledger.html`.
41. **Worker directory:** the worker list and add/edit controls share the screen. Source: `templates/hdc/workers/workers.html`.
42. **Payroll generation:** generation, selected run, quick links, report window, payroll items, day-wise status and worker/calendar reports appear in one template. Source: `templates/hdc/payroll/payroll_generate.html`.
43. **Office staff:** staff list and add/edit controls share the same screen. Source: `templates/hdc/office/office_staff_ledger_list.html`.
44. **Office expenses:** expense entry, saved categories and expense records are shown together. Source: `templates/hdc/office/office_expenses.html`.

## Tools

45. **Tool inventory:** adding tools/categories, categories, inventory, purchase stock, scrap, tracking and rental links share the page. Source: `templates/hdc/tool_rental/tool_inventory.html`.
46. **New/edit tool rental:** rental details, current location, movement history, tool selection and serial-related interactions are implemented within one very large template. Template length alone does not establish a visible defect. Source: `templates/hdc/tool_rental/tool_new_rental.html`.
47. **Tool rental detail:** return history, payment history, transfers and controls for return, payment, discount and moving tools share the page; some actions are conditional. Source: `templates/hdc/tool_rental/tool_rental_detail.html`.
48. **Tool transaction:** several transaction types and their conditional fields live in one form. Source: `templates/hdc/tool_rental/tool_txn.html`.
49. **Tool position:** current location, serial markings, purchase history, scrap and movement history appear in multiple sections. Source: `templates/hdc/tool_rental/tool_position.html`.
50. **Tool reports:** purchase, scrap, rental summary and per-tool breakdown are among the sections in a template containing eight tables. Source: `templates/hdc/tool_rental/tool_reports.html`.
51. **Tool audit sheet:** count entry, count history and audit actions use several tables and forms on the same page. Source: `templates/hdc/tool_rental/tool_audit_sheet.html`.
52. **Tool tracking:** search and full tool details, including multiple tables, share the screen. Source: `templates/hdc/tool_rental/tool_tracking.html`.

## Reports and administration

53. **Reports:** project, worker, material, time tracking, stage cost and expense report sections are collected in one template containing multiple forms and tables. Source: `templates/hdc/reports/reports.html`.
54. **Glance report:** cash pulse, subcontractor snapshot, project risks, delayed stages, stock, budget overruns and alerts compete for attention on one page. Source: `templates/hdc/reports/reports_glance.html`.
55. **Financial position:** several financial-position tables appear in one report; users must track which figure is cash, asset, liability or another measure. Source: `templates/hdc/reports/financial_position.html`.
56. **Settings:** backup status, backup, restore, maintenance, accounts backfill, granular wipe and saved backups are together on one page. Source: `templates/hdc/settings/settings.html`.
57. **Users:** adding users, user listing and access-related editing controls share a page, with detailed permission editors supplied by separate fragments. Source: `templates/hdc/users/users.html`, `templates/hdc/users/_permission_editor.html`, `templates/hdc/users/_record_access_editor.html`.
58. **Event recorder:** date/actor/action information is presented in a filterable event table; dense event descriptions are a candidate for visual review with realistic data. Source: `templates/hdc/users/event_recorder.html`.
