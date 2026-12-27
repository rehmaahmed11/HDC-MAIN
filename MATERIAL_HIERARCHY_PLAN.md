# Material hierarchy and project reporting

## Scope

- Keep the existing Purchase item categories. Add user-managed subcategories owned by one category.
- Classify both legacy project materials and Purchase V2 materials independently; existing records stay unclassified until assigned. Existing material and transaction IDs, quantities and financial postings are unchanged.
- Show Project Costs → Material hierarchy as category → subcategory → material → underlying entries, with costs at each level and quantities and net average rates per item. Stage and date filters apply; CSV includes category and subcategory.
- Classifications describe the **current** master setup, not a historical snapshot. Changing a classification can reorganize past reports without changing their underlying amounts. Purchase-line category overrides remain authoritative; if the item's subcategory belongs to a different category, the line appears under Uncategorized subcategory.
- Project material costs use the same legacy purchases/returns and non-void site usage as the existing cost report. Purchase orders are not added a second time. Accounts cash-flow categories and their separately itemized purchases are not connected or silently included.
- Quantities are never summed across materials or units. No average is shown for zero net quantity or a nonzero cost with no quantity.

## Operation

Open Purchase → Categories → Manage material hierarchy, create subcategories, then assign each material. Add categories on the existing Categories page. Category changes made elsewhere may leave the stored subcategory incompatible; the report safely shows it as unclassified until reassigned. Historical legacy materials can be classified without changing their records.
