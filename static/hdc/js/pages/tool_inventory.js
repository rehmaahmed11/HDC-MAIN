/* HDC ERP — pages/tool_inventory.js
 *
 * Extracted verbatim from templates/hdc/tool_rental/tool_inventory.html
 * (PRD workstream C3: inline scripts move to static/hdc/js/pages/ so each
 * behaviour is testable with the existing jsdom harness, and so the browser
 * can cache and compress them like any other asset).
 *
 * Behaviour is unchanged.  The one Jinja conditional in the original block (a
 * deep-link scroll to the add-tool card) is now read from
 * body[data-tool-focus], so this file has no Jinja and is identical for every
 * request.
 */
document.addEventListener('DOMContentLoaded', function () {
    // Keep the named selects as the submitted values; the visible inputs search their options.
    if (window.HDCComboList) {
        window.HDCComboList.attach('toolCategoryInput', 'toolCategorySelect', {
            includeEmpty: true, strict: true, showToggle: true, emptyText: 'No matching categories'
        });
        window.HDCComboList.attach('inventoryCategoryInput', 'inventoryCategorySelect', {
            includeEmpty: true, strict: true, showToggle: true, emptyText: 'No matching categories'
        });
        document.querySelectorAll('.js-edit-tool-category-input').forEach(function (input) {
            window.HDCComboList.attach(input, document.getElementById(input.id.replace('Input', 'Select')), {
                includeEmpty: true, strict: true, showToggle: true, emptyText: 'No matching categories'
            });
        });
    }

    // Filter form: picking from the searchable list-style combos or changing
    // Show submits immediately so the operator does not need a second click.
    var filterForm = document.getElementById('inventoryFilterForm');
    if (filterForm) {
        var invSearchSelect = document.getElementById('inventorySearch');
        var invSearchInput = document.getElementById('inventorySearchInput');
        var invCatSelect = document.getElementById('inventoryCategorySelect');
        var invCatInput = document.getElementById('inventoryCategoryInput');
        var invViewSelect = document.getElementById('inventoryViewSelect');
        var initialCat = invCatSelect ? invCatSelect.value : '';
        if (invSearchSelect && invSearchInput) {
            invSearchSelect.addEventListener('change', function () {
                if (invSearchSelect.value && document.activeElement === invSearchInput) {
                    filterForm.submit();
                }
            });
        }
        if (invCatSelect) {
            invCatSelect.addEventListener('change', function () {
                if (invCatSelect.value !== initialCat &&
                    (!invCatInput || document.activeElement === invCatInput)) {
                    filterForm.submit();
                }
            });
        }
        if (invViewSelect) {
            invViewSelect.addEventListener('change', function () {
                filterForm.submit();
            });
        }
    }

    // "+ Create new category…" inside the tool form keeps the user in one flow.
    var catSelect = document.getElementById('toolCategorySelect');
    var catInput = document.getElementById('toolNewCategory');
    var catSearch = document.getElementById('toolCategoryInput');
    if (catSelect && catInput) {
        function syncNewCategory() {
            var isNew = catSelect.value === '__new';
            catInput.classList.toggle('d-none', !isNew);
            catInput.required = isNew;
            if (isNew) catInput.focus();
            else catInput.value = '';
        }
        catSelect.addEventListener('change', syncNewCategory);
        // Typing a different search clears the combo selection; do not leave
        // the new-category field visible/required if the user changes their mind.
        if (catSearch) catSearch.addEventListener('input', function () {
            if (catInput.required) syncNewCategory();
        });
        syncNewCategory();
    }
    // Deep-link scroll (was a Jinja conditional; now driven by a data attribute
    // so this file contains no Jinja and is identical for every request).
    if (document.body.dataset.toolFocus === 'tool') {
        var card = document.getElementById('addToolCard');
        if (card) { card.scrollIntoView({behavior: 'smooth', block: 'start'}); }
    }

    // ── Multi-item + On-the-Fly Purchase Stock modal ─────────────────────
    var purchaseModalEl = document.getElementById('purchaseModal');
    var purchaseLinesWrap = document.getElementById('purchaseModalLines');
    var purchaseLineTpl = document.getElementById('purchaseModalLineTemplate');
    var purchaseAddExistingBtn = document.getElementById('purchaseModalAddExistingBtn');
    var purchaseAddOnFlyBtn = document.getElementById('purchaseModalAddOnFlyBtn');
    var purchaseGrandEl = document.getElementById('purchaseModalGrandTotal');
    var purchaseCountEl = document.getElementById('purchaseModalItemCount');
    var purchaseRowSeq = 0;
    var openedFromRowBtn = false;

    function purchaseLines() {
        return purchaseLinesWrap
            ? Array.prototype.slice.call(purchaseLinesWrap.querySelectorAll('.js-purchase-line'))
            : [];
    }

    function updatePurchaseTotals() {
        var grand = 0;
        var activeCount = 0;
        purchaseLines().forEach(function (row) {
            var mode = (row.querySelector('.js-row-mode') || {}).value || 'existing';
            var sel = row.querySelector('.js-purchase-tool-select');
            var newName = row.querySelector('.js-new-tool-name');
            var qtyEl = row.querySelector('.js-purchase-qty');
            var costEl = row.querySelector('.js-purchase-cost');
            var lineEl = row.querySelector('.js-purchase-line-total');
            var qty = parseFloat(qtyEl ? qtyEl.value : '') || 0;
            var costRaw = costEl ? costEl.value.trim() : '';
            var cost = costRaw !== '' ? (parseFloat(costRaw) || 0) : 0;
            if (costRaw === '' && mode === 'existing' && sel && sel.value) {
                var opt = sel.options[sel.selectedIndex];
                cost = opt ? (parseFloat(opt.getAttribute('data-cost') || '0') || 0) : 0;
            }
            var lineTotal = (qty > 0 && cost > 0) ? (qty * cost) : 0;
            if (lineEl) {
                lineEl.value = lineTotal.toLocaleString('en-PK', { maximumFractionDigits: 2 });
            }
            var hasItem = mode === 'on_fly'
                ? !!(newName && newName.value.trim())
                : !!(sel && sel.value);
            if (hasItem || qty > 0) activeCount += 1;
            grand += lineTotal;
        });
        if (purchaseGrandEl) {
            purchaseGrandEl.textContent = grand.toLocaleString('en-PK', { maximumFractionDigits: 2 });
        }
        if (purchaseCountEl) {
            purchaseCountEl.textContent = activeCount + (activeCount === 1 ? ' item' : ' items');
        }
    }

    function switchPurchaseRowMode(row, mode, prefillName) {
        var modeInput = row.querySelector('.js-row-mode');
        var existingBlock = row.querySelector('.js-existing-block');
        var onFlyBlock = row.querySelector('.js-onfly-block');
        var toolSelect = row.querySelector('.js-purchase-tool-select');
        var toolInput = row.querySelector('.js-purchase-tool-input');
        var newName = row.querySelector('.js-new-tool-name');
        var costEl = row.querySelector('.js-purchase-cost');
        var isOnFly = mode === 'on_fly';

        if (modeInput) modeInput.value = isOnFly ? 'on_fly' : 'existing';
        if (existingBlock) existingBlock.classList.toggle('d-none', isOnFly);
        if (onFlyBlock) onFlyBlock.classList.toggle('d-none', !isOnFly);

        if (isOnFly) {
            var carried = (prefillName !== undefined ? String(prefillName) : (toolInput ? toolInput.value : '')).trim();
            if (toolSelect) {
                toolSelect.value = '';
                toolSelect.dispatchEvent(new Event('change', { bubbles: true }));
            }
            if (toolInput) toolInput.value = '';
            if (costEl && costEl.dataset.autoFilled === '1') {
                costEl.value = '';
                costEl.placeholder = '0.00';
                costEl.dataset.autoFilled = '0';
            }
            if (newName) {
                if (carried && !newName.value.trim()) newName.value = carried;
                newName.focus();
            }
        } else {
            if (newName) newName.value = '';
            var rateEl = row.querySelector('.js-new-tool-rate');
            if (rateEl) rateEl.value = '';
            if (toolInput) toolInput.focus();
        }
        updatePurchaseTotals();
    }

    function clearPurchaseRow(row) {
        var sel = row.querySelector('.js-purchase-tool-select');
        var inp = row.querySelector('.js-purchase-tool-input');
        if (sel) {
            sel.value = '';
            sel.dispatchEvent(new Event('change', { bubbles: true }));
        }
        if (inp) inp.value = '';
        row.querySelectorAll('.js-new-tool-name, .js-new-tool-rate, .js-purchase-qty, .js-purchase-cost, .js-serial-start, .js-custom-serials')
            .forEach(function (el) { el.value = ''; });
        var costEl = row.querySelector('.js-purchase-cost');
        if (costEl) {
            costEl.placeholder = '0.00';
            costEl.dataset.autoFilled = '0';
        }
        var catSel = row.querySelector('.js-new-tool-cat');
        if (catSel) catSel.selectedIndex = 0;
        var unitSel = row.querySelector('.js-new-tool-unit');
        if (unitSel) unitSel.value = 'pcs';
        switchPurchaseRowMode(row, 'existing', '');
    }

    function bindPurchaseRow(row, isInitialRow) {
        var input = row.querySelector('.js-purchase-tool-input');
        var select = row.querySelector('.js-purchase-tool-select');
        var qtyEl = row.querySelector('.js-purchase-qty');
        var costEl = row.querySelector('.js-purchase-cost');

        if (!isInitialRow && input && select) {
            purchaseRowSeq += 1;
            var selectId = 'purchaseModalTool_' + purchaseRowSeq;
            var inputId = selectId + 'Input';
            select.id = selectId;
            input.id = inputId;
            input.setAttribute('data-hdc-combo', selectId);
            var lbl = row.querySelector('.js-existing-block label');
            if (lbl) lbl.setAttribute('for', inputId);
        }

        if (window.HDCComboList && input && select && !input.__hdcCombo) {
            var handle = window.HDCComboList.attach(input, select, {
                strict: true,
                showToggle: true,
                emptyText: 'No matching tool — click below to add on the fly.',
                addLabel: '＋ Add new tool on the fly…',
                onAdd: function (inp) {
                    switchPurchaseRowMode(row, 'on_fly', inp ? inp.value : '');
                }
            });
            input.__hdcCombo = handle;
            row._comboHandle = handle;
        }

        if (select) {
            select.addEventListener('change', function () {
                var opt = select.options[select.selectedIndex];
                var defaultCost = opt && select.value ? (parseFloat(opt.getAttribute('data-cost') || '0') || 0) : 0;
                if (costEl) {
                    costEl.placeholder = defaultCost > 0 ? String(defaultCost) : '0.00';
                    if (costEl.value.trim() === '' || costEl.dataset.autoFilled === '1') {
                        costEl.value = defaultCost > 0 ? String(defaultCost) : '';
                        costEl.dataset.autoFilled = defaultCost > 0 ? '1' : '0';
                    }
                }
                updatePurchaseTotals();
            });
        }
        if (costEl) {
            costEl.addEventListener('input', function () {
                costEl.dataset.autoFilled = '0';
                updatePurchaseTotals();
            });
        }
        if (qtyEl) qtyEl.addEventListener('input', updatePurchaseTotals);
        var newNameEl = row.querySelector('.js-new-tool-name');
        if (newNameEl) newNameEl.addEventListener('input', updatePurchaseTotals);

        var onFlyBtn = row.querySelector('.js-switch-on-fly');
        if (onFlyBtn) {
            onFlyBtn.addEventListener('click', function () {
                switchPurchaseRowMode(row, 'on_fly', input ? input.value : '');
            });
        }
        var existingBtn = row.querySelector('.js-switch-existing');
        if (existingBtn) {
            existingBtn.addEventListener('click', function () {
                switchPurchaseRowMode(row, 'existing', '');
            });
        }
        var removeBtn = row.querySelector('.js-purchase-remove');
        if (removeBtn) {
            removeBtn.addEventListener('click', function () {
                var all = purchaseLines();
                if (all.length <= 1) {
                    clearPurchaseRow(row);
                    return;
                }
                if (row._comboHandle) row._comboHandle.destroy();
                row.remove();
                updatePurchaseTotals();
            });
        }
    }

    function addPurchaseRow(mode) {
        if (!purchaseLinesWrap || !purchaseLineTpl) return null;
        var frag = purchaseLineTpl.content.cloneNode(true);
        var row = frag.querySelector('.js-purchase-line');
        purchaseLinesWrap.appendChild(frag);
        bindPurchaseRow(row, false);
        if (mode === 'on_fly') {
            switchPurchaseRowMode(row, 'on_fly', '');
        } else {
            var inp = row.querySelector('.js-purchase-tool-input');
            if (inp) inp.focus();
        }
        updatePurchaseTotals();
        return row;
    }

    function resetPurchaseRowsToSingle() {
        var rows = purchaseLines();
        rows.slice(1).forEach(function (r) {
            if (r._comboHandle) r._comboHandle.destroy();
            r.remove();
        });
        if (rows[0]) clearPurchaseRow(rows[0]);
        updatePurchaseTotals();
    }

    purchaseLines().forEach(function (row, idx) { bindPurchaseRow(row, idx === 0); });
    updatePurchaseTotals();

    if (purchaseAddExistingBtn) {
        purchaseAddExistingBtn.addEventListener('click', function () { addPurchaseRow('existing'); });
    }
    if (purchaseAddOnFlyBtn) {
        purchaseAddOnFlyBtn.addEventListener('click', function () { addPurchaseRow('on_fly'); });
    }

    if (window.hdcDialog && document.getElementById('purchaseModalForm')) {
        window.hdcDialog.beforeSave('purchaseModalForm', function () {
            var problems = [];
            var complete = 0;
            var seenTools = {};
            var seenNames = {};
            purchaseLines().forEach(function (row, index) {
                var lineNo = index + 1;
                var mode = (row.querySelector('.js-row-mode') || {}).value || 'existing';
                var sel = row.querySelector('.js-purchase-tool-select');
                var inp = row.querySelector('.js-purchase-tool-input');
                var newName = row.querySelector('.js-new-tool-name');
                var qtyEl = row.querySelector('.js-purchase-qty');
                var costEl = row.querySelector('.js-purchase-cost');
                var serialsEl = row.querySelector('.js-custom-serials');

                var hasTool = !!(sel && sel.value);
                var nameVal = newName ? newName.value.trim() : '';
                var qtyRaw = qtyEl ? qtyEl.value.trim() : '';
                var costRaw = costEl ? costEl.value.trim() : '';
                var serialsRaw = serialsEl ? serialsEl.value.trim() : '';
                var qtyVal = parseFloat(qtyRaw) || 0;

                if (mode === 'on_fly') {
                    if (!nameVal && !qtyRaw && !costRaw && !serialsRaw) return;
                    if (!nameVal) {
                        problems.push({ message: 'Item ' + lineNo + ': enter the new tool name.', focus: newName });
                        return;
                    }
                    if (qtyVal <= 0 && !serialsRaw) {
                        problems.push({ message: 'Item ' + lineNo + ': enter a quantity greater than 0.', focus: qtyEl });
                        return;
                    }
                    if (costRaw !== '' && parseFloat(costRaw) < 0) {
                        problems.push({ message: 'Item ' + lineNo + ': unit price cannot be negative.', focus: costEl });
                        return;
                    }
                    var nameKey = nameVal.toLowerCase();
                    if (seenNames[nameKey]) {
                        problems.push({
                            message: 'Item ' + lineNo + ' repeats "' + nameVal + '" from item ' + seenNames[nameKey] + ' — combine quantities on one line.',
                            focus: newName
                        });
                        return;
                    }
                    seenNames[nameKey] = lineNo;
                    complete += 1;
                } else {
                    if (!hasTool && !qtyRaw && !costRaw && !serialsRaw) return;
                    if (!hasTool) {
                        problems.push({
                            message: 'Item ' + lineNo + ': pick an existing tool from the list, or click "On the fly (new tool)".',
                            focus: inp || sel
                        });
                        return;
                    }
                    if (qtyVal <= 0 && !serialsRaw) {
                        problems.push({ message: 'Item ' + lineNo + ': enter a quantity greater than 0.', focus: qtyEl });
                        return;
                    }
                    if (costRaw !== '' && parseFloat(costRaw) < 0) {
                        problems.push({ message: 'Item ' + lineNo + ': unit price cannot be negative.', focus: costEl });
                        return;
                    }
                    if (seenTools[sel.value]) {
                        problems.push({
                            message: 'Item ' + lineNo + ' repeats the same tool chosen on item ' + seenTools[sel.value] + ' — combine quantities on one line.',
                            focus: inp || sel
                        });
                        return;
                    }
                    seenTools[sel.value] = lineNo;
                    complete += 1;
                }
            });
            if (!complete && !problems.length) {
                var firstRow = purchaseLines()[0];
                problems.push({
                    message: 'Add at least one tool (existing or on the fly) with a quantity greater than 0.',
                    focus: firstRow ? (firstRow.querySelector('.js-purchase-tool-input') || firstRow.querySelector('.js-new-tool-name')) : null
                });
            }
            return problems;
        });
    }

    // Row buttons pre-fill the shared Purchase / Scrap modals.
    function preselect(modalId, button) {
        var modal = document.getElementById(modalId);
        if (!modal) return;
        if (modalId === 'purchaseModal') {
            openedFromRowBtn = true;
            resetPurchaseRowsToSingle();
        }
        var select = modal.querySelector('select[name="tool_id"]');
        if (select && button.dataset.toolId) {
            select.value = button.dataset.toolId;
            select.dispatchEvent(new Event('change', {bubbles:true}));
        }
        var qty = modal.querySelector('input[name="qty"]');
        if (qty) { qty.value = ''; }
        if (modalId === 'purchaseModal') updatePurchaseTotals();
    }
    var openPurchaseHeaderBtn = document.getElementById('openPurchaseModalBtn');
    if (openPurchaseHeaderBtn) {
        openPurchaseHeaderBtn.addEventListener('click', function () {
            if (openedFromRowBtn) {
                openedFromRowBtn = false;
                resetPurchaseRowsToSingle();
            }
        });
    }
    document.querySelectorAll('.js-stock-btn').forEach(function (btn) {
        btn.addEventListener('click', function () { preselect('purchaseModal', btn); });
    });
    document.querySelectorAll('.js-scrap-btn').forEach(function (btn) {
        btn.addEventListener('click', function () { preselect('scrapModal', btn); });
    });

    // Serial status modal handler
    var serialStatusModal = document.getElementById('serialStatusModal');
    var serialStatusBody = document.getElementById('serialStatusModalBody');
    var serialStatusTitle = document.getElementById('serialStatusModalTitle');

    function showSerialStatus(toolId, toolName, serialCount) {
        serialStatusTitle.textContent = 'Serial Markings: ' + toolName;
        serialStatusBody.innerHTML = '<div class="text-center py-4"><div class="spinner-border text-mint" role="status"></div><p class="text-muted mt-2">Loading serial markings...</p></div>';
        serialStatusModal.querySelector('.modal-dialog').classList.add('modal-lg');
        var bsModal = bootstrap.Modal.getOrCreateInstance(serialStatusModal);
        bsModal.show();

        // Fetch full serial list & summary from API
        fetch('/hdc/api/tool-rental/tools/' + toolId + '/summary')
            .then(response => response.json())
            .then(data => {
                if (data && !data.error) {
                    renderSerialStatus(toolId, toolName, data);
                } else {
                    serialStatusBody.innerHTML = '<div class="alert alert-info">No serial information available for this tool.</div>';
                }
            })
            .catch(err => {
                serialStatusBody.innerHTML = '<div class="alert alert-danger">Error loading serial data: ' + err.message + '</div>';
            });
    }

    function renderSerialStatus(toolId, toolName, data) {
        let html = '';
        const serials = data.serials || [];
        const total = serials.length;
        const inStore = data.in_store || 0;
        const rented = data.rented || 0;

        html += '<div class="row g-3 mb-3">';
        html += '<div class="col-6 col-md-4"><div class="card hdc-card border-0"><div class="card-body text-center py-2"><small class="text-muted d-block">Total Markings</small><h5 class="mb-0">' + total + '</h5></div></div></div>';
        html += '<div class="col-6 col-md-4"><div class="card hdc-card border-success border-0"><div class="card-body text-center py-2"><small class="text-success d-block">In Store (Available)</small><h5 class="mb-0">' + inStore + '</h5></div></div></div>';
        html += '<div class="col-6 col-md-4"><div class="card hdc-card border-warning border-0"><div class="card-body text-center py-2"><small class="text-warning d-block">Out of Store (At Site)</small><h5 class="mb-0">' + rented + '</h5></div></div></div>';
        html += '</div>';

        html += '<div class="d-flex justify-content-between align-items-center mb-2">';
        html += '<span class="fw-semibold small"><i class="fas fa-hashtag me-1"></i>Individual Tool No / Serial Markings</span>';
        html += '<a href="/hdc/tool-rental/inventory/' + toolId + '/serials/create" class="btn btn-sm btn-outline-primary"><i class="fas fa-sliders me-1"></i>Manage / Add Serial Markings</a>';
        html += '</div>';

        html += '<div class="card hdc-card mb-3"><div class="card-body p-0"><div class="table-responsive" style="max-height:360px; overflow-y:auto;"><table class="table table-sm mb-0 align-middle"><thead><tr><th>Tool No / Serial Marking</th><th>Availability</th><th>Current Location</th><th>Condition</th></tr></thead><tbody>';

        if (total === 0) {
            html += '<tr><td colspan="4" class="text-center text-muted py-3">No serial markings yet.</td></tr>';
        } else {
            serials.forEach(function(s) {
                const badgeCls = s.is_in_store ? 'bg-success-subtle text-success border border-success-subtle' : 'bg-warning-subtle text-warning-emphasis border border-warning-subtle';
                const availLabel = s.is_in_store ? 'In Store' : 'Out of Store';
                html += '<tr>';
                html += '<td><span class="badge bg-dark">' + s.serial_number + '</span></td>';
                html += '<td><span class="badge ' + badgeCls + '">' + availLabel + '</span></td>';
                html += '<td>' + (s.current_location || 'Warehouse / Store') + '</td>';
                html += '<td><span class="badge bg-light text-dark border">' + (s.condition || 'good') + '</span></td>';
                html += '</tr>';
            });
        }

        html += '</tbody></table></div></div></div>';
        serialStatusBody.innerHTML = html;
    }

    // Handle serial status button clicks
    document.querySelectorAll('.serial-status-btn').forEach(function (btn) {
        btn.addEventListener('click', function () {
            showSerialStatus(
                btn.dataset.toolId,
                btn.dataset.toolName,
                btn.dataset.serialCount
            );
        });
    });

    // Global function for create serials (can be called from modal)
    window.createSerials = function(toolId, toolName) {
        if (confirm('Create serial-numbered pieces for ' + toolName + '?')) {
            // Redirect to a serial creation flow
            window.location.href = '/hdc/tool-rental/inventory/' + toolId + '/serials/create';
        }
    };
});
