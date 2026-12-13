"""Helpers shared by more than one tool-rental route module.

Nothing here renders a page; these are the small pieces (page args, access
checks, purchase/scrap posting, transfer assembly, audit helpers) that the
route modules call into.  They are module-level so other modules can import
them, and `register()` installs the one context processor.

Split out of the former 4,418-line `register()` in PRD workstream A1 with
no behaviour change."""

"""HDC Tool Rental routes - dashboard, hub, inventory, rentals, returns, transfers, tracking, reports.
Now includes Accounts integration: payment receiving in Cash/Bank accounts.
"""

from datetime import datetime
from functools import wraps
import posixpath

from urllib.parse import quote, unquote, urlsplit
from flask import (
    flash, g, jsonify, make_response, redirect, render_template, request, session, url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from hdc.extensions import _money_write_required, db
from hdc.models.accounts import Account
from hdc.models.projects import Project, Stage
from hdc.models.tool_rental import (
    TOOL_SCRAP_REASONS, Tool, ToolAudit, ToolCategory, ToolMovementLog, ToolPurchase,
    ToolRental, ToolRentalDiscount, ToolRentalItem, ToolRentalPayment, ToolRentalReturn,
    ToolRentalReturnItem, ToolRentalTransfer, ToolRentalTransferItem,
    ToolSerial, ToolSerialMovement
)
from hdc.services.cashflow_register import ensure_party
from hdc.services.tool_txn_types import (
    NEW_RENTAL_TXN_TYPES, TXN_GROUPS, BILLING_MODES, rental_eligible,
)
from hdc.services.tool_txn_entry import (
    MAINTENANCE_LABEL, record_damage_loss, record_return, return_from_maintenance,
    send_to_maintenance, stamp_reference, txn_form_context, txn_reference_seen,
)
from hdc.services.tool_rental import (
    _ensure_tool_category, _next_rental_code, _next_tool_code,
    _parse_date, create_movement_log, discount_reason_options, get_rental_tracking_chain,
    get_receiving_accounts, global_tool_locations,
    known_tool_customers, known_tool_suppliers,
    post_tool_rental_payment_to_accounts, recalc_rental_totals,
    record_tool_purchase, record_tool_purchase_batch, record_tool_scrap,
    record_tool_rental_discount, rental_discount_rows, rental_transfer_chain,
    rental_outcome_filter, rental_outcomes, search_rentals, tool_available_for_integrity, tool_kpis, tool_purchases,
    tool_scraps, tool_stock_aggregates, void_discounts_for_payment,
    void_tool_rental_discount, void_tool_rental_payment_in_accounts,
    # Serial management functions
    assign_serials_to_rental, create_tool_serials, create_serial_movement,
    ensure_all_tools_serials, ensure_tool_serials,
    archive_tool, restore_tool, archived_tool_rows, reconcile_tool_serial_stock,
    void_tool_rental, restore_tool_rental,
    get_all_tool_serials_summary, get_available_serials, get_out_of_store_serials,
    get_serial_status, get_serials_by_tool_for_rental, get_serials_for_rental,
    get_serials_in_store_summary, get_serials_out_of_store_summary,
    parse_custom_serial_list, rename_tool_serial,
    return_serials_from_rental, transfer_serials, update_serial_status,
    all_tool_serials_tracking, get_tool_serials_tracking_kpis, SERIAL_STATUSES,
    serial_tracking_page, SERIALS_PER_PAGE,
    tool_glance_rows,
)
from hdc.services.tool_audit import (
    AUDIT_LOSS_REASONS, AUDIT_REASON_CHOICES, audit_history, audit_locations, audit_matrix,
    audit_movement,
    audit_rows_for_json, audit_sheet, audit_summary, close_audit, open_audit_count,
    parse_location_key, pending_audit_for, plan_adjustments, post_adjustments,
    posted_adjustment_lines, reopen_audit, save_counts, start_audit, void_audit,
)
from hdc.services.tool_photos import (
    discard_tool_photo, photo_progress, remove_photo, remove_tool_photo,
    save_photo, save_tool_photo, stored_photo_names, tool_photo_path,
)
from hdc.services.tool_tracking import (
    LOC_CUSTOMER, LOC_OWN_PROJECT, LOC_STORE, WAREHOUSE_LABEL,
    allocate_transfer_qty, dashboard_summary, inventory_rows, location_summary,
    record_transfer_items, rental_return_sources, serials_at_holding, holding_key,
    tool_item_summary, tool_ledger,
    tool_position, tracking_location_groups, viewer_scope_limited,
)
from hdc.utils.dates import _pkt_now_naive, _pkt_today
from hdc.utils.sqlite import begin_sqlite_write
from hdc.utils.format import _flt, _amount_to_words
from hdc.services.receipts import _receipt_company_profile
from hdc.services.record_permissions import integrity_message
from hdc.services.timekeeping import _has_recent_duplicate
from hdc.services.permissions import may_access_path


#: How many rentals the create page lists *below* the form.  The newest are
#: always on top, so a rental the operator just made is the first row and the
#: page never grows into a second hub — the full searchable list stays on the
#: Rentals page.
RECENT_RENTALS_ON_NEW = 10

#: How many still-open rentals the "Transfer Rental" picker offers as a source.
#: A picker, not a list — the full searchable Rentals page is elsewhere.
TRANSFER_SOURCE_LIMIT = 60


def _transfer_location_key(loc_type, project_id=None, stage_id=None, customer_name=None):
    """Encode one actual holding location (shared by several rentals)."""
    return '|'.join((
        str(loc_type or ''),
        str(int(project_id or 0)),
        str(int(stage_id or 0)),
        quote((customer_name or '').strip(), safe=''),
    ))


def _transfer_source_key(rental_id, loc_type, project_id=None, stage_id=None, customer_name=None):
    """Encode one rental + one actual holding location for the From picker."""
    return f"{int(rental_id)}|{_transfer_location_key(loc_type, project_id, stage_id, customer_name)}"


def _tool_project_option_label(project):
    """Show enough context to find a site by either its name or its client."""
    if not project:
        return ''
    label = (project.name or '').strip()
    code = (project.project_code or '').strip()
    client = (project.client or '').strip()
    if code:
        label += f' ({code})'
    if client:
        label += f' — Client: {client}'
    return label


def _tool_project_combo_options(projects):
    return [(project.id, _tool_project_option_label(project))
            for project in projects]


def _new_rental_txn_type_context():
    """The New Rental page's registry, ready for its template.

    Each entry gets the ``action`` its form posts to.  Rental-bound types get a
    URL with a ``__RENTAL_ID__`` placeholder that the page fills from the
    rental picker, so the route list is never duplicated in JavaScript.
    """
    rows = []
    for entry in NEW_RENTAL_TXN_TYPES:
        row = dict(entry)
        url = url_for(entry['endpoint'], rental_id=0) if entry['needs_rental'] \
            else url_for(entry['endpoint'])
        row['action'] = url.replace('/0/', '/__RENTAL_ID__/', 1) if entry['needs_rental'] else url
        rows.append(row)
    return rows


def _txn_group_context():
    """The three transaction groups, each with its options and their URLs.

    Rental-bound options carry ``__RENTAL_ID__`` for the page to fill from its
    rental picker; everything else posts to a fixed endpoint.  This is the
    whole contract the page script works from — groups, options, panels,
    checks, pickers, labels — so the script needs no list of its own.
    """
    groups = []
    for group in TXN_GROUPS:
        row = {
            'key': group['key'],
            'label': group['label'],
            'icon': group['icon'],
            'help': group['help'],
            'options': [],
        }
        for option in group['options']:
            entry = dict(option)
            entry['panels'] = list(option['panels'])
            entry['checks'] = list(option['checks'])
            if option['needs_rental']:
                url = url_for(option['endpoint'], rental_id=0)
                entry['action'] = url.replace('/0/', '/__RENTAL_ID__/', 1)
            else:
                entry['action'] = url_for(option['endpoint'])
            row['options'].append(entry)
        groups.append(row)
    return groups


def _txn_page_config(context, groups):
    """The JSON block the transaction page's script reads.

    Everything here is *data*: the three groups with their options and the
    panels/checks each one declares, the store's issuable tools with their
    serial markings, the holders tools are currently out with, and the pieces
    waiting at the workshop.  The static script in
    ``static/hdc/js/pages/tool_txn.js`` renders from this and nothing else, so
    the server stays the single source of truth for what can be posted.
    """
    tools = [{
        'id': t['id'],
        'name': t['name'],
        'code': t['code'],
        'categoryId': t['category_id'],
        'categoryName': t['category_name'],
        'unit': t['unit'],
        'rate': t['rate'],
        'availableQty': t['available_qty'],
        'ownedQty': t['owned_qty'],
        'serials': t['serials'],
    } for t in context['in_store_tools']]

    sources = [{
        'key': s['key'],
        'rentalId': s['rental_id'],
        'rentalCode': s['rental_code'],
        'locationKey': s['location_key'],
        'holder': s['holder'],
        'locType': s['loc_type'],
        'pending': s['pending'],
        'billingType': s['billing_type'],
        'amountDue': s['amount_due'],
        'lines': [{
            'itemId': line['item_id'],
            'toolId': line['tool_id'],
            'name': line['name'],
            'code': line['code'],
            'unit': line['unit'],
            'qty': line['qty'],
            'rate': line['rate'],
            'dailyRate': line['daily_rate'],
            'serials': line['serials'],
        } for line in s['lines']],
    } for s in context['transfer_sources']]

    def _reason_rows(rows):
        return [{'key': key, 'label': label} for key, label in rows]

    return {
        'groups': groups,
        'billingModes': BILLING_MODES,
        'today': context['today'],
        'txnReference': context['txn_reference'],
        'storeLabel': context['store_label'],
        'maintenanceLabel': context['maintenance_label'],
        'tools': tools,
        'transferSources': sources,
        'returnRows': context.get('return_rows') or [],
        'maintenancePieces': [{
            'serialId': row['serial_id'],
            'serialNumber': row['serial_number'],
            'toolId': row['tool_id'],
            'toolName': row['tool_name'],
            'toolCode': row['tool_code'],
            'unit': row['unit'],
            'since': row['since'],
        } for row in context['maintenance_pieces']],
        'damageReasons': _reason_rows(context['damage_reasons']),
        'adjustmentReasons': _reason_rows(context['adjustment_reasons']),
    }


def _txn_note_text(default=''):
    """Fold the transaction page's reference (and responsible person) into notes.

    The record a transaction creates *is* its audit trail, so the reference on
    the printed form has to live on that record — and it must get there from
    the server, not from the page script, so a no-JS post is covered too.
    Posts from the older pages carry no ``txn_reference`` and are unchanged.
    """
    reference = (request.form.get('txn_reference') or '').strip()
    if not reference:
        return default
    return stamp_reference(default, reference,
                           responsible=(request.form.get('responsible_person') or '').strip())


def _txn_billing_notes(default=''):
    """Billing terms, with the agreement / rental reference folded in."""
    terms = (request.form.get('billing_notes') or '').strip()
    agreement = (request.form.get('rental_reference') or '').strip()
    if agreement:
        terms = (terms + ' | ' if terms else '') + f'Agreement: {agreement}'
    return (terms or default).strip()[:300]


def _posted_return_lines():
    """The tool lines a return sheet posted, in the order it rendered them.

    The sheet posts four parallel lists (issue, tool line, quantity, condition)
    plus the ticked piece markings under ``return_serial_ids_<item>[]`` — the
    same field names the per-rental return route already reads.  A row that
    brings nothing back is dropped here, so the service only ever sees real
    lines.  The rental each row belongs to rides along, because one submission
    may bring tools home from several of a holder's issues at once.
    """
    rental_ids = (request.form.getlist('return_rental_id[]')
                  or request.form.getlist('return_rental_id'))
    item_ids = (request.form.getlist('rental_item_id[]')
                or request.form.getlist('rental_item_id'))
    quantities = request.form.getlist('qty_returned[]') or request.form.getlist('qty_returned')
    conditions = request.form.getlist('condition_notes[]') or request.form.getlist('condition_notes')
    from_keys = request.form.getlist('from_location_key[]') or request.form.getlist('from_location_key')
    # New sheets post one serial list per row, so the same split rental line
    # can appear at two stages without form-field name collisions. Old sheets
    # still use return_serial_ids_<item>[] below.
    serial_lists = request.form.getlist('return_serial_ids[]')
    use_parallel_serials = bool(serial_lists)

    lines = []
    for index, item_raw in enumerate(item_ids):
        try:
            item_id = int(item_raw)
        except (TypeError, ValueError):
            continue
        try:
            rental_id = int(rental_ids[index]) if index < len(rental_ids) else 0
        except (TypeError, ValueError):
            rental_id = 0
        serial_ids = []
        chunks = ([serial_lists[index]] if use_parallel_serials and index < len(serial_lists)
                  else (request.form.getlist(f'return_serial_ids_{item_id}[]')
                        or request.form.getlist(f'return_serial_ids_{item_id}')))
        for chunk in chunks:
            for token in str(chunk or '').split(','):
                token = token.strip()
                if token.isdigit() and token not in serial_ids:
                    serial_ids.append(token)
        lines.append({
            'rental_id': rental_id,
            'rental_item_id': item_id,
            'qty': _flt(quantities[index]) if index < len(quantities) else 0.0,
            'condition': conditions[index] if index < len(conditions) else '',
            'serial_ids': serial_ids,
            'from_location_key': from_keys[index] if index < len(from_keys) else '',
        })
    return lines


def _txn_return_url(default_url):
    """Where a post goes once its handler has finished.

    The transaction page is one form for every transaction, but each
    transaction is handled by the route that already implements it.  A post that
    came from that page must land back on it (with its success or error flash)
    instead of being thrown onto the page of whichever route handled it.  Posts
    from the older pages carry no ``txn_source`` and are unaffected.
    """
    if (request.form.get('txn_source') or '').strip() == 'transaction':
        return url_for('hdc_tool_txn')
    return default_url


#: Header the transaction page sends with the posts it makes in the background.
#: Only a post that carries it is answered with data (see
#: ``_txn_post_answers_as_data`` in :func:`register`).
TXN_DIALOG_HEADER = 'X-HDC-Entry-Dialog'
#: The flash categories the entry-result dialogue box understands.
TXN_RESULT_KINDS = ('success', 'danger', 'warning', 'info')


def _txn_reference_blocked(default_redirect):
    """Refuse a re-posted transaction.

    The transaction form carries one generated ``txn_reference``.  That reference is
    written onto the record the transaction produces, so if it is already in the
    database the post in hand is a duplicate (double click, browser resend,
    back-and-resubmit) and must not move tools or money a second time.

    Returns a response when the post is a duplicate, else ``None``.  Posts from
    the older pages carry no reference and are unaffected.
    """
    reference = (request.form.get('txn_reference') or '').strip()
    if not reference or not txn_reference_seen(reference):
        return None
    g.txn_duplicate = True
    flash(f'Transaction {reference} was already recorded. This submission was '
          f'ignored, so nothing was posted twice.', 'warning')
    from_txn_page = (request.form.get('txn_source') or '').strip() == 'transaction'
    return redirect(url_for('hdc_tool_txn') if from_txn_page else default_redirect)



def _txn_answer(response):
    """Answer a transaction-page post with its result instead of a redirect.

    The transaction page posts in the background (``tool_txn.js``), so a
    refused entry leaves the form exactly as the operator filled it in.  Each
    endpoint still does what it always did: it records the transaction, or
    refuses it with a flash and a redirect.  When the post declares it came from
    the transaction page (``TXN_DIALOG_HEADER`` plus ``txn_source=transaction``),
    that redirect is swapped for a JSON answer — the outcome and the flash
    messages — which the page shows in the entry-result dialogue box.  The
    flashes are taken out of the session here so the next page does not show
    them a second time.  Any other response passes through untouched.

    Outcomes: ``saved``, ``duplicate`` (the reference was already recorded),
    ``failed`` (a refusal), ``signed_out`` (the session ended) and ``notice``
    (nothing was posted, for a reason that is only a warning or information).
    """
    response = make_response(response)
    # The duplicate flag belongs to this request only; take it off here.
    duplicate = g.pop('txn_duplicate', False)
    if (request.headers.get(TXN_DIALOG_HEADER) != '1'
            or (request.form.get('txn_source') or '').strip() != 'transaction'
            or not 300 <= response.status_code < 400):
        return response
    location = response.headers.get('Location', '')
    items = []
    for category, message in (session.pop('_flashes', None) or []):
        text = str(message or '').strip()
        if text:
            kind = category if category in TXN_RESULT_KINDS else 'info'
            items.append({'kind': kind, 'text': text})
    kinds = {item['kind'] for item in items}
    if url_for('hdc_login') in location:
        outcome = 'signed_out'
    elif duplicate:
        outcome = 'duplicate'
    elif 'danger' in kinds:
        outcome = 'failed'
    elif 'success' in kinds:
        outcome = 'saved'
    else:
        outcome = 'notice'
    answer = jsonify(outcome=outcome, items=items)
    answer.headers['Cache-Control'] = 'no-store'
    return answer


def _answers_txn_post_as_data(view):
    """Mark a POST endpoint the transaction page posts to (see ``_txn_answer``).

    Put it directly above ``@login_required`` so the sign-in redirect is
    answered as data too.
    """
    @wraps(view)
    def answered(*args, **kwargs):
        return _txn_answer(view(*args, **kwargs))
    return answered


def _tool_txn_rental_options(eligible_for, limit=300):
    """Rentals a transaction may pick from, as combo options with their dues.

    Each option carries ``data-amount`` (rent still owed) and ``data-tools``
    (qty still out) so the page can show the balance without another request.
    """
    rentals = (ToolRental.query
               .filter(ToolRental.is_void == False)
               .order_by(ToolRental.rental_date.desc(), ToolRental.id.desc())
               .limit(limit).all())
    options = []
    for rental in rentals:
        tools_out = float(rental.total_pending_tools or 0)
        amount_due = float(rental.total_pending_amount or 0)
        if not rental_eligible(eligible_for, pending_tools=tools_out,
                               pending_amount=amount_due,
                               billing_type=rental.billing_type or ''):
            continue
        holder = (rental.project.name if rental.renter_type == 'internal' and rental.project
                  else (rental.customer_name or 'Outside customer'))
        label = f"{rental.rental_code} · {holder} · {tools_out:,.0f} out · {amount_due:,.0f} PKR due"
        options.append((rental.id, label, {
            'amount': f'{amount_due:.2f}',
            'tools': f'{tools_out:.2f}',
        }))
    return options


def _tool_stage_combo_options(stages):
    return [
        (stage.id,
         f"{stage.name} — {_tool_project_option_label(stage.project)}",
         {'project-id': stage.project_id})
        for stage in stages
    ]


def _tool_picker_options(tools):
    return [
        (tool.id, f'{tool.name} ({tool.tool_code})' if tool.tool_code else tool.name)
        for tool in tools
    ]


def _parse_transfer_source_key(value):
    """Return ``(rental_id, location)``; numeric keys are legacy rental-only posts."""
    raw = (value or '').strip()
    if not raw:
        return None, None
    parts = raw.split('|', 4)
    try:
        rental_id = int(parts[0])
    except (TypeError, ValueError):
        return None, None
    if len(parts) == 1:
        return rental_id, None
    if len(parts) != 5:
        return None, None
    loc_type = parts[1].strip().lower()
    if loc_type not in (LOC_OWN_PROJECT, LOC_CUSTOMER, LOC_STORE):
        return None, None
    try:
        project_id = int(parts[2] or 0)
        stage_id = int(parts[3] or 0)
    except (TypeError, ValueError):
        return None, None
    return rental_id, {
        'loc_type': loc_type,
        'project_id': project_id,
        'stage_id': stage_id,
        'customer_name': unquote(parts[4]).strip(),
    }


def _holding_is_at_transfer_source(holding, source_location):
    if not source_location:
        return True
    return (
        holding.get('loc_type') == source_location.get('loc_type')
        and int(holding.get('project_id') or 0) == int(source_location.get('project_id') or 0)
        and int(holding.get('stage_id') or 0) == int(source_location.get('stage_id') or 0)
        and (holding.get('customer_name') or '').strip().lower()
            == (source_location.get('customer_name') or '').strip().lower()
    )


def _apply_rental_item_edit(rental, rows, billing_type, to_label, old_location_label,
                            actor_id=None):
    """Reconcile a rental's tool lines with what the edit form posted.

    The caller only runs this while the rental has no return or transfer yet,
    so every piece is still at the rental's first destination and each line's
    ``qty_rented`` is the whole story.  Lines the form kept are resized (and
    their serial markings moved with them), lines it dropped come back to the
    store, and lines it added go out exactly like the create form sends them —
    so the stock ledger, the serial chain and the movement log stay intact.
    """
    claimed_serial_ids = set()

    def out_serials_for(item):
        serials = (ToolSerial.query
                   .filter(ToolSerial.current_rental_id == rental.id,
                           ToolSerial.current_rental_item_id == item.id,
                           ToolSerial.is_in_store == False)
                   .all())
        kept = [s for s in serials
                if not (getattr(s, 'is_scrapped', False) or s.status == 'scrapped')]
        return sorted(kept, key=lambda s: (s.tool_id, s.sort_key))

    def release_serials(item, qty, reason):
        """Bring ``qty`` pieces of this line back to the store."""
        if qty <= 0:
            return
        taking = out_serials_for(item)[:max(0, int(round(qty)))]
        if taking:
            return_serials_from_rental(
                rental.id, [s.id for s in taking], return_id=None,
                notes=f'Rental {rental.rental_code} edited: {reason}',
                created_by=actor_id, when=rental.rental_date, commit=False)
        create_movement_log(
            tool_id=item.tool_id, rental_id=rental.id,
            movement_type='return_in',
            from_label=old_location_label or 'Site',
            to_label='Warehouse / Store',
            qty=float(qty),
            notes=f'Rental {rental.rental_code} edited: {reason}',
        )

    def claim_serials(item, tool, qty, reason):
        """Send ``qty`` in-store pieces of ``tool`` out on this line."""
        if qty <= 0:
            return
        ensure_tool_serials(tool=tool, created_by=actor_id, commit=False)
        candidates = [s for s in tool.in_store_serials
                      if s.id not in claimed_serial_ids]
        taking = candidates[:max(0, int(round(qty)))]
        for s in taking:
            claimed_serial_ids.add(s.id)
        if taking:
            assign_serials_to_rental(
                rental.id, [s.id for s in taking], rental_item_id=item.id,
                location_label=to_label,
                notes=f'Rental {rental.rental_code} edited',
                created_by=actor_id, when=rental.rental_date, commit=False)
        create_movement_log(
            tool_id=tool.id, rental_id=rental.id,
            movement_type='rental_out',
            from_label='Warehouse / Store', to_label=to_label,
            qty=float(qty),
            notes=f'Rental {rental.rental_code} edited: {reason}',
        )

    existing_items = {int(item.id): item for item in rental.items}
    referenced = {row['item_id'] for row in rows
                  if row['item_id'] in existing_items}

    # Lines the form no longer lists give their pieces back to the store.
    for item_id, item in existing_items.items():
        if item_id in referenced:
            continue
        release_serials(item, float(item.qty_rented or 0), 'line removed')
        db.session.delete(item)
    db.session.flush()

    for row in rows:
        tool = row['tool']
        qty = row['qty']
        rate = 0.0 if billing_type == 'no_charge' else row['rate']
        amount = 0.0 if billing_type == 'no_charge' else qty * row['rate']
        note = (row['note'] or '')[:300]
        item = existing_items.get(row['item_id']) if row['item_id'] else None

        if item is not None:
            old_qty = float(item.qty_rented or 0)
            if int(item.tool_id) != int(tool.id):
                # The line swapped its tool: old pieces come home, new ones go out.
                old_name = item.tool.name if item.tool else f'Tool#{item.tool_id}'
                release_serials(item, old_qty, f'{old_name} swapped out')
                item.tool_id = tool.id
                item.qty_rented = qty
                item.qty_returned = 0.0
                item.qty_pending = qty
                claim_serials(item, tool, qty, f'{tool.name} swapped in')
            elif qty < old_qty - 0.001:
                release_serials(item, old_qty - qty, 'quantity reduced')
                item.qty_rented = qty
                item.qty_pending = qty
            elif qty > old_qty + 0.001:
                item.qty_rented = qty
                item.qty_pending = qty
                claim_serials(item, tool, qty - old_qty, 'quantity increased')
            item.rate = rate
            item.amount = amount
            if note:
                item.notes = note
        else:
            item = ToolRentalItem(
                rental_id=rental.id,
                tool_id=tool.id,
                qty_rented=qty,
                qty_returned=0.0,
                qty_pending=qty,
                rate=rate,
                amount=amount,
                notes=note or None,
            )
            db.session.add(item)
            db.session.flush()
            claim_serials(item, tool, qty, 'line added')
    db.session.flush()


def _posted_text(key, current, default=''):
    """A posted text field, falling back to what the row already holds.

    ``(request.form.get(key) or current).strip()`` looks harmless but 500s the
    moment both sides are empty: a tool saved without a description has
    ``NULL`` there, and an edit form that posts ``description=''`` evaluates to
    ``None.strip()``.  Editing such a tool was impossible from the UI.
    """
    raw = request.form.get(key)
    if raw is None:
        raw = current
    if raw is None:
        raw = default
    return str(raw).strip()



def _strict_form_date(raw, label):
    """Parse an optional YYYY-MM-DD form field without guessing.

    Blank means "today" (the form's own default).  A value that is present but
    unparseable returns ``(None, message)`` so the caller can refuse the save
    instead of silently posting on today's date.
    """
    raw = (raw or '').strip()
    if not raw:
        return _pkt_today(), None
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date(), None
    except ValueError:
        return None, f'{label} "{raw}" is not a valid date. Use the date picker (YYYY-MM-DD).'


def _tool_photo_redirect_target(raw):
    """Where the photo dialog returns to after saving: only another tools page.

    The dialog is opened from three screens, so the form carries the page it
    came from.  A posted ``next`` is a redirect an attacker could aim anywhere,
    so anything that is not a same-app ``/hdc/tool-rental`` path is dropped and
    the operator lands on the inventory list instead.
    """
    fallback = url_for('hdc_tool_rental_inventory')
    path = (raw or '').strip()
    if not path or any(ch in path for ch in '\\\r\n\t '):
        return fallback
    parts = urlsplit(path)
    if parts.scheme or parts.netloc:
        return fallback
    # ``/hdc/tool-rental/../../hdc/settings`` starts with the right prefix but
    # is not the right page once a browser folds the dot segments away.
    folded = posixpath.normpath(parts.path)
    if not (folded == '/hdc/tool-rental' or folded.startswith('/hdc/tool-rental/')):
        return fallback
    return folded + (f'?{parts.query}' if parts.query else '')


def _page_args(total, default_per_page=50, max_per_page=250):
    """Current page / per-page / page-count from the querystring."""
    try:
        per_page = int(request.args.get('per_page') or default_per_page)
    except (TypeError, ValueError):
        per_page = default_per_page
    per_page = max(10, min(max_per_page, per_page))
    try:
        page = int(request.args.get('page') or 1)
    except (TypeError, ValueError):
        page = 1
    pages = max(1, -(-int(total or 0) // per_page))
    page = max(1, min(page, pages))
    return page, per_page, pages

def _page_context(page, per_page, pages, total, endpoint, query=None, label='entries'):
    """Context for ``shared/_pagination.html``."""
    clean = {str(k): v for k, v in (query or {}).items() if v not in (None, '')}
    return {
        'pg_page': int(page), 'pg_total_pages': int(pages),
        'pg_total_items': int(total or 0), 'pg_per_page': int(per_page),
        'pg_endpoint': endpoint, 'pg_url_kwargs': {}, 'pg_query': clean,
        'pg_label': label,
    }

def _rental_form_access_allowed():
    """Same write gate for the rental form, whether it creates or edits."""
    role = (current_user.role or '').strip().lower()
    write_access = may_access_path(current_user, '/hdc/tool-rental/new', 'write')
    return (write_access if write_access is not None else
            role in ('admin', 'accountant'))

def _can_manage_tools():
    """Same write gate the New Rental page uses for its form."""
    role = (current_user.role or '').strip().lower()
    write_access = may_access_path(current_user, '/hdc/tool-rental/new', 'write')
    return (write_access if write_access is not None else role in ('admin', 'accountant'))

def _do_tool_purchase(tool_id):
    """Buy more of a tool we already own: +qty, audit row, movement log.

    Shared by the per-tool route and the generic "Purchase Stock" modal so
    both behave identically.
    """
    tool = Tool.query.get_or_404(tool_id)
    custom_serials = (request.form.get('custom_serials') or '').strip() or None
    serial_start_no = request.form.get('serial_start_no', type=int)
    qty = max(0.0, _flt(request.form.get('qty')))
    if qty <= 0 and custom_serials:
        qty = float(len(parse_custom_serial_list(custom_serials)))
    if qty <= 0:
        flash('Purchase quantity must be greater than 0.', 'danger')
        return redirect(url_for('hdc_tool_rental_inventory'))
    purchase_date = _parse_date(request.form.get('purchase_date'))
    if _has_recent_duplicate(ToolPurchase, tool_id=tool.id, qty=qty,
                             purchase_date=purchase_date):
        flash('Duplicate purchase prevented (same tool + qty + date submitted twice).', 'warning')
        return redirect(url_for('hdc_tool_rental_inventory'))

    ok, msg, purchase = record_tool_purchase(
        tool_id=tool.id,
        qty=qty,
        unit_cost=_flt(request.form.get('unit_cost'), tool.purchase_cost),
        supplier=(request.form.get('supplier') or '').strip(),
        purchase_date=(request.form.get('purchase_date') or '').strip() or None,
        reference=(request.form.get('reference') or '').strip(),
        notes=(request.form.get('notes') or '').strip(),
        update_cost=(request.form.get('update_cost') == '1'),
        created_by=current_user.id if hasattr(current_user, 'id') else None,
        serial_numbers=custom_serials,
        start_no=serial_start_no,
    )
    if not ok:
        flash(msg or 'Could not record purchase.', 'danger')
        return redirect(url_for('hdc_tool_rental_inventory'))
    flash(f'Stock in: {qty:g} {tool.unit} of {tool.name} ({purchase.purchase_code}) — '
          f'now owning {tool.total_quantity:g} {tool.unit}.', 'success')
    return redirect(url_for('hdc_tool_rental_inventory'))

def _do_tool_scrap(tool_id):
    """Throw away broken / lost tools: -qty, audit row, movement log."""
    tool = Tool.query.get_or_404(tool_id)
    duplicate = _txn_reference_blocked(
        url_for('hdc_tool_rental_inventory', q=tool.tool_code))
    if duplicate:
        return duplicate
    serial_ids = (
        request.form.getlist('scrap_serial_ids[]')
        or request.form.getlist('scrap_serial_ids')
        or (request.form.get('scrap_serial_ids_csv') or '').strip()
        or None
    )
    qty = max(0.0, _flt(request.form.get('qty')))
    if qty <= 0 and serial_ids:
        if isinstance(serial_ids, str):
            qty = float(len([x for x in serial_ids.split(',') if x.strip()]))
        else:
            qty = float(len([x for x in serial_ids if str(x).strip()]))
    if qty <= 0:
        flash('Scrap quantity must be greater than 0.', 'danger')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_inventory', q=tool.tool_code)))

    ok, msg, scrap = record_tool_scrap(
        tool_id=tool.id,
        qty=qty,
        reason=(request.form.get('reason') or 'damaged').strip(),
        scrap_date=(request.form.get('scrap_date') or '').strip() or None,
        reference=((request.form.get('reference') or '').strip()
                   or (request.form.get('txn_reference') or '').strip()),
        notes=_txn_note_text((request.form.get('notes') or '').strip()),
        created_by=current_user.id if hasattr(current_user, 'id') else None,
        serial_ids=serial_ids,
    )
    if not ok:
        flash(msg or 'Could not record scrap.', 'danger')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_inventory', q=tool.tool_code)))
    flash(f'Scrapped {scrap.qty:g} {tool.unit} of {tool.name} ({scrap.scrap_code}, '
          f'{scrap.reason_label}) — written off {scrap.value_written_off:,.0f}. '
          f'{tool.total_quantity:g} {tool.unit} left.', 'warning')
    return redirect(_txn_return_url(url_for('hdc_tool_rental_inventory', q=tool.tool_code)))

def _new_rental_page_context(edit_rental=None):
    """Everything the rental form page renders from.

    One builder feeds both faces of the form: the New Rental page
    (``edit_rental=None``) and the Edit Rental page (``edit_rental`` set),
    so the two can never drift apart — editing a rental shows exactly the
    fields that created it, prefilled with what was saved.
    """
    recent_rentals = search_rentals({})[:RECENT_RENTALS_ON_NEW]

    # For "Transfer Rental": offer each actual holder/location within the
    # latest active rentals, not just a rental-wide "current location". A
    # rental may have been split by earlier site transfers, so the list of
    # tools must reflect the qty really sitting at the chosen From location.
    active_rentals = (ToolRental.query
                      .filter(ToolRental.is_void == False,
                              ToolRental.status.in_(['active', 'partially_returned', 'overdue']))
                      .order_by(ToolRental.rental_date.desc(), ToolRental.id.desc())
                      .limit(TRANSFER_SOURCE_LIMIT).all())
    active_rental_ids = {int(r.id) for r in active_rentals}
    active_rental_order = {int(r.id): index for index, r in enumerate(active_rentals)}
    source_groups = {}
    positions = tool_ledger()
    for tool_row in positions['tools']:
        for holding in tool_row['holdings']:
            rental = holding['rental']
            rental_id = int(rental.id)
            if rental_id not in active_rental_ids:
                continue
            loc_type = holding['loc_type']
            project_id = int(holding.get('project_id') or 0)
            stage_id = int(holding.get('stage_id') or 0)
            customer_name = (holding.get('customer_name') or '').strip()
            source_key = _transfer_source_key(
                rental_id, loc_type, project_id, stage_id, customer_name)
            source = source_groups.setdefault(source_key, {
                'key': source_key,
                'id': rental_id,
                'code': rental.rental_code,
                'holder': holding['label'],
                'loc_type': loc_type,
                'project_id': project_id,
                'stage_id': stage_id,
                'customer_name': customer_name,
                'location_key': _transfer_location_key(
                    loc_type, project_id, stage_id, customer_name),
                'pending': 0.0,
                'billing': rental.billing_type,
                'lines_by_id': {},
            })
            item = holding['rental_item']
            tool = holding['tool']
            item_id = int(item.id)
            source_rate = float(item.rate or 0)
            daily_rate = float(tool.rental_rate_per_day or 0) if tool else 0.0
            if source_rate <= 0:
                source_rate = daily_rate
            cat_name = (tool.category.name if tool and tool.category else (tool.name if tool else f'Tool#{item.tool_id}'))
            line = source['lines_by_id'].setdefault(item_id, {
                'item_id': item_id,
                'tool_id': int(item.tool_id),
                'category_id': int(tool.category_id) if tool and tool.category_id else None,
                'category_name': cat_name,
                'name': tool.name if tool else f'Tool#{item.tool_id}',
                'code': tool.tool_code if tool else '',
                'qty': 0.0,
                'rate': source_rate,
                'daily_rate': daily_rate or source_rate,
                'unit': (tool.unit if tool else '') or '',
                'serials': [],
            })
            available_here = float(holding['qty'] or 0)
            line['qty'] += available_here
            source['pending'] += available_here

    # Attach only pieces actually at this source, never fall back to a
    # different site on the same rental.  The ledger was already built
    # above; reuse it instead of synchronizing once per picker row.
    for source in source_groups.values():
        for line in source['lines_by_id'].values():
            item = db.session.get(ToolRentalItem, int(line['item_id']))
            for serial in serials_at_holding(
                    item, location_key=holding_key(
                        source['loc_type'], source['project_id'],
                        source['stage_id'], source['customer_name']),
                    ledger=positions):
                line['serials'].append({
                    'id': int(serial.id), 'serial_number': serial.serial_number,
                    'condition': serial.condition or 'good',
                    'location': source['holder'],
                })

    transfer_sources = []
    for source in source_groups.values():
        source['lines'] = sorted(source.pop('lines_by_id').values(),
                                 key=lambda line: (line['name'].lower(), line['code']))
        if source['pending'] > 0.001:
            transfer_sources.append(source)
    transfer_sources.sort(key=lambda source: (
        active_rental_order.get(source['id'], TRANSFER_SOURCE_LIMIT),
        source['holder'].lower(),
    ))
    # The transfer form can now be searched from either direction: start
    # with a current site/location and then choose its holders/tools, or
    # start with a tool and narrow the location list to places that
    # actually hold it. The exact rental+location source keys above stay on
    # the page (as ``TRANSFER_SOURCES``) so the holder checkboxes can post
    # the precise source of every moved tool; the grouped lists below are
    # only a convenient way to find those sources.
    transfer_location_groups = {}
    transfer_tool_groups = {}
    for source in transfer_sources:
        location = transfer_location_groups.setdefault(source['location_key'], {
            'key': source['location_key'],
            'label': source['holder'],
            'pending': 0.0,
            'tool_ids': set(),
            'tool_qtys': {},
        })
        location['pending'] += float(source['pending'] or 0)
        for line in source['lines']:
            tool_id = int(line['tool_id'])
            location['tool_ids'].add(tool_id)
            location['tool_qtys'][str(tool_id)] = (
                location['tool_qtys'].get(str(tool_id), 0.0) + float(line['qty'] or 0)
            )
            tool_group = transfer_tool_groups.setdefault(tool_id, {
                'id': tool_id,
                'name': line['name'],
                'code': line['code'],
                'category_id': line.get('category_id'),
                'category_name': line.get('category_name') or line['name'],
                'qty': 0.0,
                'location_keys': set(),
                'serials': [],
            })
            tool_group['qty'] += float(line['qty'] or 0)
            tool_group['location_keys'].add(source['location_key'])
            for s_info in line.get('serials', []):
                tool_group['serials'].append({
                    **s_info,
                    'source_key': source['key'],
                    'rental_id': source['id'],
                    'rental_code': source['code'],
                    'item_id': line['item_id'],
                    'holder': source['holder'],
                })

    transfer_locations = sorted(
        ({**location, 'tool_ids': sorted(location['tool_ids'])}
         for location in transfer_location_groups.values()),
        key=lambda location: location['label'].lower(),
    )
    transfer_location_options = [
        (location['key'], f"{location['label']} ({location['pending']:g} available)")
        for location in transfer_locations
    ]
    transfer_tools = sorted(
        ({**tool, 'location_keys': sorted(tool['location_keys'])}
         for tool in transfer_tool_groups.values()),
        key=lambda tool: (tool['name'].lower(), tool['code']),
    )
    transfer_tool_options = [
        (tool['id'], f"{tool['name']}" +
         (f" ({tool['code']})" if tool['code'] else '') +
         f" — {tool['qty']:g} out at {len(tool['location_keys'])} location" +
         ('' if len(tool['location_keys']) == 1 else 's'))
        for tool in transfer_tools
    ]
    receiving_accounts = get_receiving_accounts()
    receiving_account_options = [
        (a.id, f"{a.name} ({a.type})") for a in receiving_accounts
    ]
    projects = Project.query.order_by(Project.name.asc()).all()
    stages = Stage.query.options(joinedload(Stage.project)).order_by(Stage.name.asc()).all()
    all_tools = Tool.query.filter(Tool.is_void == False).order_by(Tool.name.asc()).all()
    # For New Rental: only show tools that are currently IN STORE (available > 0)
    tools = [t for t in all_tools if t.available_qty > 0.001 or len(t.issuable_serials) > 0]
    categories = ToolCategory.query.order_by(ToolCategory.name.asc()).all()

    # Edit mode: the rental's own tools stay in the picker even when the
    # store is empty of them — the existing lines keep their tool choice,
    # and their still-out pieces count as available to the form (reducing
    # a line gives them back to the store).
    edit_items = []
    edit_items_locked = False
    edit_billing_locked = False
    extra_pending_by_tool = {}
    if edit_rental is not None:
        listed_ids = {int(t.id) for t in tools}
        rental_tool_ids = sorted({int(item.tool_id) for item in edit_rental.items}
                                 - listed_ids)
        if rental_tool_ids:
            extra_tools = (Tool.query
                           .filter(Tool.id.in_(rental_tool_ids),
                                   Tool.is_void == False)
                           .order_by(Tool.name.asc()).all())
            tools = tools + extra_tools
        for item in edit_rental.items:
            extra_pending_by_tool[int(item.tool_id)] = (
                extra_pending_by_tool.get(int(item.tool_id), 0.0)
                + float(item.qty_pending or 0))
        out_serials = (ToolSerial.query
                       .filter(ToolSerial.current_rental_id == edit_rental.id,
                               ToolSerial.is_in_store == False)
                       .all())
        serials_by_item = {}
        for s in out_serials:
            if getattr(s, 'is_scrapped', False) or s.status == 'scrapped':
                continue
            serials_by_item.setdefault(int(s.current_rental_item_id or 0), []).append(s)
        for serial_list in serials_by_item.values():
            serial_list.sort(key=lambda s: s.sort_key)
        for item in sorted(edit_rental.items, key=lambda i: i.id):
            tool = item.tool
            slot = serials_by_item.get(int(item.id), [])
            edit_items.append({
                'item_id': item.id,
                'tool_id': int(item.tool_id),
                'name': tool.name if tool else f'Tool#{item.tool_id}',
                'code': tool.tool_code if tool else '',
                'qty': float(item.qty_rented or 0),
                'pending': float(item.qty_pending or 0),
                'rate': float(item.rate or 0),
                'amount': float(item.amount or 0),
                'notes': item.notes or '',
                'serials': [s.serial_number for s in slot],
            })
        edit_items_locked = bool(edit_rental.returns or edit_rental.transfers)
        edit_billing_locked = bool(
            any(not p.is_void for p in edit_rental.payments)
            or any(not d.is_void for d in edit_rental.discounts))

    in_store_tools_json = []
    for t in tools:
        cat_name = t.category.name if t.category else t.name
        in_store_list = t.issuable_serials
        in_store_tools_json.append({
            'id': t.id,
            'name': t.name,
            'code': t.tool_code,
            'category_id': t.category_id,
            'category_name': cat_name,
            'rate': float(t.rental_rate_per_day or 0.0),
            'available_qty': float(t.available_qty)
                             + extra_pending_by_tool.get(int(t.id), 0.0),
            'unit': t.unit or 'pcs',
            'serials': [
                {
                    'id': s.id,
                    'serial_number': s.serial_number,
                    'condition': s.condition or 'good',
                }
                for s in in_store_list
            ],
        })

    return {
        'projects': projects,
        'project_options': _tool_project_combo_options(projects),
        'stages': stages,
        'stage_options': _tool_stage_combo_options(stages),
        'tools': tools,
        'categories': categories,
        'in_store_tools_json': in_store_tools_json,
        'known_customers': known_tool_customers(),
        'recent_rentals': recent_rentals,
        'transfer_sources': transfer_sources,
        'transfer_locations': transfer_locations,
        'transfer_location_options': transfer_location_options,
        'transfer_tools': transfer_tools,
        'transfer_tool_options': transfer_tool_options,
        'receiving_account_options': receiving_account_options,
        'txn_types': _new_rental_txn_type_context(),
        'discount_reason_options': discount_reason_options(),
        'return_rental_options': _tool_txn_rental_options('pending_tools'),
        'payment_rental_options': _tool_txn_rental_options('pending_amount'),
        'today': _pkt_today().isoformat(),
        'edit_rental': edit_rental,
        'edit_items': edit_items,
        'edit_items_locked': edit_items_locked,
        'edit_billing_locked': edit_billing_locked,
    }

def _transfer_from_parts(rental, location):
    """Where one source rental's tools are physically leaving from.

    Returns ``(from_type, project_id, stage_id, customer_name, label)``.
    """
    if location:
        if location['loc_type'] == LOC_OWN_PROJECT:
            project = db.session.get(Project, location['project_id'])
            stage = (db.session.get(Stage, location['stage_id'])
                     if location['stage_id'] else None)
            label = project.name if project else f"Project #{location['project_id']}"
            if stage:
                label += f' > {stage.name}'
            return ('site', location['project_id'] or None,
                    location['stage_id'] or None, None, label)
        if location['loc_type'] == LOC_CUSTOMER:
            label = location['customer_name'] or 'External Customer'
            return ('customer', None, None,
                    location['customer_name'] or None, label)
        return 'warehouse', None, None, None, WAREHOUSE_LABEL

    # No exact location posted (legacy forms): fall back to the rental's own
    # last hand-over target, else where the rental was originally opened.
    last_transfer = (ToolRentalTransfer.query
                     .filter_by(rental_id=rental.id)
                     .order_by(ToolRentalTransfer.transfer_date.desc(),
                               ToolRentalTransfer.id.desc())
                     .first())
    label = rental.current_location_label or 'Unknown'
    if last_transfer:
        return (last_transfer.to_type or 'site', last_transfer.to_project_id,
                last_transfer.to_stage_id, last_transfer.to_customer_name,
                label)
    return ('site' if rental.renter_type == 'internal' else 'customer',
            rental.project_id, rental.stage_id,
            rental.customer_name if rental.renter_type == 'external' else None,
            label)

def _create_transfer_rental(force_renter_type=None):
    """Transfer selected tools from one or more holders into a new rental.

    A site can hold tools under more than one active rental (holder), so the
    source is one *or several* rentals at once: the operator ticks the
    holders — all ticked by default — and then the tool lines to move.
    Unselected lines stay on their source rental; selected lines are
    recorded as per-tool transfers and receive the destination rate entered
    on the form. Every contributing rental is settled, and ONE new rental
    is opened for the destination with all the moved lines.

    ``force_renter_type`` lets the transaction page's explicit transfer types
    (transfer_site / transfer_customer) state the destination type without
    posting a second renter-type control that could contradict them.
    """
    ensure_all_tools_serials(commit=False)

    # Parse any global out-of-store serial markings chosen from the
    # Category -> Out-of-Store Tool No selector
    global_transfer_serial_ids = []
    raw_global_serials = (
        request.form.getlist('transfer_selected_serials[]')
        or request.form.getlist('transfer_selected_serials')
        or [(request.form.get('transfer_selected_serials_csv') or '').strip()]
    )
    for chunk in raw_global_serials:
        for tok in str(chunk or '').split(','):
            tok = tok.strip()
            if tok.isdigit():
                sid = int(tok)
                if sid not in global_transfer_serial_ids:
                    global_transfer_serial_ids.append(sid)

    # ---- the "from" side: a single holder, or every ticked holder ----
    raw_sources = [raw for raw in
                   (request.form.getlist('source_rental_id[]')
                    or request.form.getlist('source_rental_id')
                    or request.form.getlist('from_source_key[]')
                    or request.form.getlist('from_source_key'))
                   if (raw or '').strip()]

    # If the user selected out-of-store serials directly from the cascading
    # Category -> Tool No picker without ticking source_rental_id, derive
    # the source rentals automatically from those serials.
    if not raw_sources and global_transfer_serial_ids:
        for sid in global_transfer_serial_ids:
            s_obj = db.session.get(ToolSerial, sid)
            if s_obj and not s_obj.is_in_store and s_obj.current_rental_id:
                raw_sources.append(str(int(s_obj.current_rental_id)))

    sources = []                       # [(rental, location)] in posted order
    seen_rental_ids = set()
    cancelled = []                     # cancelled rentals somebody ticked
    for raw in raw_sources:
        rental_id, location = _parse_transfer_source_key(raw)
        if not rental_id or rental_id in seen_rental_ids:
            continue
        rental = db.session.get(ToolRental, rental_id)
        if not rental:
            continue
        if rental.is_void:
            cancelled.append(rental.rental_code)
            continue
        seen_rental_ids.add(rental_id)
        sources.append((rental, location))
    if cancelled:
        flash(f'{", ".join(cancelled)} is cancelled — reinstate it before '
              f'transferring its tools.', 'danger')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
    if not sources:
        flash('Select the rental you are transferring from.', 'danger')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
    closed = [rental.rental_code for rental, _ in sources
              if rental.status in ('returned', 'closed')]
    if closed:
        if len(closed) == 1:
            flash(f'{closed[0]} is already closed — nothing left to transfer.',
                  'warning')
        else:
            flash(f"{', '.join(closed)} are already closed — nothing left "
                  f'to transfer.', 'warning')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))

    # One ledger pass powers the availability check for every source: a
    # rental split across sites by an earlier move may only offer what
    # really sits at the chosen From location.
    ledger_rows = (tool_ledger()['tools']
                   if any(location for _, location in sources) else [])

    pending_by_id = {}
    available_by_item = {}
    source_by_item = {}
    location_by_item = {}
    for rental, location in sources:
        pending_items = [item for item in
                         ToolRentalItem.query.filter_by(rental_id=rental.id).all()
                         if float(item.qty_pending or 0) > 0.001]
        availability = {int(item.id): max(0.0, float(item.qty_pending or 0))
                        for item in pending_items}
        if location:
            availability = {}
            for tool_row in ledger_rows:
                for holding in tool_row['holdings']:
                    if (int(holding['rental'].id) == int(rental.id)
                            and _holding_is_at_transfer_source(holding, location)):
                        item_id = int(holding['rental_item'].id)
                        availability[item_id] = (
                            availability.get(item_id, 0.0)
                            + float(holding['qty'] or 0))
        for item in pending_items:
            item_id = int(item.id)
            pending_by_id[item_id] = item
            source_by_item[item_id] = rental
            location_by_item[item_id] = location
            available_by_item[item_id] = availability.get(item_id, 0.0)

    if not pending_by_id:
        if len(sources) == 1:
            flash(f'{sources[0][0].rental_code} has no tools still out to '
                  f'transfer.', 'warning')
        else:
            flash('The selected holders have no tools still out to transfer.',
                  'warning')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))

    # The new form posts an explicit marker, so an empty checkbox selection
    # can never silently move every tool. An unmarked legacy post keeps its
    # former behaviour and transfers every pending line of the source(s).
    raw_item_ids = (request.form.getlist('transfer_item_id[]')
                    or request.form.getlist('transfer_item_id'))
    if not raw_item_ids and global_transfer_serial_ids:
        derived_item_ids = []
        for sid in global_transfer_serial_ids:
            s_obj = db.session.get(ToolSerial, sid)
            if not s_obj or s_obj.is_in_store:
                continue
            if s_obj.current_rental_item_id and int(s_obj.current_rental_item_id) in pending_by_id:
                iid = str(int(s_obj.current_rental_item_id))
                if iid not in derived_item_ids:
                    derived_item_ids.append(iid)
            else:
                for iid_cand, it_cand in pending_by_id.items():
                    if it_cand.rental_id == s_obj.current_rental_id and it_cand.tool_id == s_obj.tool_id:
                        if str(iid_cand) not in derived_item_ids:
                            derived_item_ids.append(str(iid_cand))
                        break
        raw_item_ids = derived_item_ids

    explicit_selection = (request.form.get('transfer_selection_enabled') == '1'
                          or bool(raw_item_ids))
    if explicit_selection:
        if not raw_item_ids:
            flash('Select at least one tool to transfer.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
        try:
            selected_ids = [int(raw_id) for raw_id in raw_item_ids]
        except (TypeError, ValueError):
            flash('The selected tools are invalid. Please choose them again.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
        if len(selected_ids) != len(set(selected_ids)):
            flash('A tool line was selected more than once. Please choose the tools again.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
        if any(item_id not in pending_by_id or available_by_item.get(item_id, 0) <= 0.001
               for item_id in selected_ids):
            flash('One of the selected tools is no longer available at this holder. Please refresh and try again.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
        selected_items = [(pending_by_id[item_id], available_by_item[item_id])
                          for item_id in selected_ids]
    else:
        selected_items = [
            (item, available_by_item.get(item_id, 0.0))
            for item_id, item in pending_by_id.items()
            if available_by_item.get(item_id, 0.0) > 0.001
        ]

    # ---- rent type for the new holder ----
    billing_type = (request.form.get('billing_type') or 'fixed_fee').strip().lower()
    if billing_type not in ('no_charge', 'fixed_fee', 'per_day', 'per_hour'):
        billing_type = 'fixed_fee'

    # ---- destination (the "to" holder) ----
    to_type = ((force_renter_type or request.form.get('renter_type') or 'internal')
               .strip().lower())
    if to_type not in ('internal', 'external'):
        to_type = 'internal'
    to_project_id = request.form.get('project_id', type=int) if to_type == 'internal' else None
    to_stage_id = request.form.get('stage_id', type=int) if to_type == 'internal' else None
    to_customer_name = (request.form.get('customer_name') or '').strip() if to_type == 'external' else None
    to_customer_phone = (request.form.get('customer_phone') or '').strip() if to_type == 'external' else None
    to_customer_address = (request.form.get('customer_address') or '').strip() if to_type == 'external' else None

    if to_type == 'internal' and not to_project_id:
        flash('Select the destination site/project for the transfer.', 'danger')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
    if to_type == 'internal' and not db.session.get(Project, to_project_id):
        flash('The destination site/project could not be found. Please choose it again.', 'danger')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
    if to_type == 'external' and not to_customer_name:
        flash('Enter the destination customer name for the transfer.', 'danger')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
    if to_type == 'internal' and to_stage_id:
        st = db.session.get(Stage, to_stage_id)
        if not st or st.project_id != to_project_id:
            flash('Selected stage does not belong to the destination site.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))

    date_raw = (request.form.get('rental_date') or '').strip()
    try:
        txn_date = datetime.strptime(date_raw, '%Y-%m-%d').date() if date_raw else _pkt_today()
    except Exception:
        txn_date = _pkt_today()
    exp_raw = (request.form.get('expected_return_date') or '').strip()
    try:
        exp_date = datetime.strptime(exp_raw, '%Y-%m-%d').date() if exp_raw else None
    except Exception:
        exp_date = None
    operator_notes = _txn_note_text((request.form.get('notes') or '').strip())

    # Snapshot the chosen lines, out-of-store serial markings, and destination
    # rates before touching the source rentals.
    moved = []
    claimed_serial_ids = set()
    for item, available_qty in selected_items:
        max_avail = min(max(0.0, float(available_qty or 0)),
                        max(0.0, float(item.qty_pending or 0)))
        if max_avail <= 0.001:
            continue

        # Check if explicit out-of-store serial IDs were selected for this item
        raw_item_serials = (
            request.form.getlist(f'transfer_serial_ids_{item.id}[]')
            or request.form.getlist(f'transfer_serial_ids_{item.id}')
        )
        item_serial_ids = []
        for chunk in raw_item_serials:
            for tok in str(chunk or '').split(','):
                tok = tok.strip()
                if tok.isdigit():
                    sid = int(tok)
                    if sid not in item_serial_ids:
                        item_serial_ids.append(sid)

        if not item_serial_ids and global_transfer_serial_ids:
            for sid in global_transfer_serial_ids:
                s_obj = db.session.get(ToolSerial, sid)
                if (s_obj and not s_obj.is_in_store
                        and s_obj.current_rental_id == item.rental_id
                        and s_obj.tool_id == item.tool_id
                        and sid not in claimed_serial_ids):
                    item_serial_ids.append(sid)

        chosen_serials = []
        if item_serial_ids:
            for sid in item_serial_ids:
                s_obj = db.session.get(ToolSerial, sid)
                if not s_obj or s_obj.tool_id != item.tool_id or getattr(s_obj, 'is_scrapped', False):
                    flash(f'Invalid tool serial selected for {item.tool.name if item.tool else "tool"}.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                if s_obj.is_in_store:
                    flash(f'{s_obj.serial_number} is currently in store — only tools out at a site/customer can be transferred.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                if s_obj.current_rental_id and int(s_obj.current_rental_id) != int(item.rental_id):
                    flash(f'{s_obj.serial_number} belongs to a different rental.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                if s_obj.current_rental_item_id not in (None, int(item.id)):
                    flash(f'{s_obj.serial_number} is on a different line of the same rental. Pick the piece from its own row.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                _, _, _, _, selected_source_label = _transfer_from_parts(
                    source_by_item[int(item.id)], location_by_item.get(int(item.id)))
                if (s_obj.current_location_label or '') != selected_source_label:
                    flash(f'{s_obj.serial_number} is not at {selected_source_label}; choose its actual holder.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                if sid not in claimed_serial_ids:
                    chosen_serials.append(s_obj)
                    claimed_serial_ids.add(sid)
            qty = min(max_avail, float(len(chosen_serials)))
            chosen_serials = chosen_serials[:int(round(qty))]
        else:
            qty_raw = request.form.get(f'transfer_qty_{item.id}')
            if qty_raw is not None and str(qty_raw).strip():
                qty = min(max_avail, max(0.0, _flt(qty_raw, max_avail)))
            else:
                qty = max_avail
            if qty > 0.001:
                # Auto-pick matching out-of-store serials for this source rental/tool
                loc_info = location_by_item.get(int(item.id))
                _, _, _, _, src_loc_label = _transfer_from_parts(source_by_item[int(item.id)], loc_info)
                candidates = get_out_of_store_serials(
                    tool_id=item.tool_id,
                    rental_id=item.rental_id,
                    rental_item_id=item.id,
                    location_label=src_loc_label,
                )
                for s_obj in candidates:
                    if s_obj.id not in claimed_serial_ids and len(chosen_serials) < int(round(qty)):
                        chosen_serials.append(s_obj)
                        claimed_serial_ids.add(s_obj.id)

        if qty <= 0.001:
            continue
        source_rate = float(item.rate or 0)
        daily_rate = float(item.tool.rental_rate_per_day or 0) if item.tool else 0.0
        if billing_type in ('per_day', 'per_hour'):
            default_rate = daily_rate or source_rate
        else:
            default_rate = source_rate or daily_rate
        rate_raw = request.form.get(f'transfer_rate_{item.id}')
        if rate_raw is None or not str(rate_raw).strip():
            rate = default_rate
        else:
            rate = max(0.0, _flt(rate_raw, default_rate))
        if billing_type == 'no_charge':
            rate = 0.0
        moved.append({
            'item': item,
            'source': source_by_item[int(item.id)],
            'tool_id': int(item.tool_id),
            'name': item.tool.name if item.tool else f'Tool#{item.tool_id}',
            'qty': qty,
            'rate': rate,
            'amount': qty * rate if billing_type != 'no_charge' else 0.0,
            'serials': chosen_serials,
        })
    if not moved:
        flash('Select at least one tool with a quantity still out to transfer.', 'danger')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
    moved_qty = sum(line['qty'] for line in moved)
    new_amount = sum(line['amount'] for line in moved)

    # Everything leaving one rental travels as that rental's own hand-over,
    # so each contributing holder keeps its own row in its own history.
    moved_by_source = {}
    for line in moved:
        moved_by_source.setdefault(int(line['source'].id), []).append(line)
    from_parts = {}
    for rental, location in sources:
        if int(rental.id) in moved_by_source:
            from_parts[int(rental.id)] = _transfer_from_parts(rental, location)

    if to_type == 'internal':
        project = db.session.get(Project, to_project_id)
        to_label = project.name
        if to_stage_id:
            stage = db.session.get(Stage, to_stage_id)
            if stage:
                to_label += f' > {stage.name}'
    else:
        to_label = to_customer_name or 'External Customer'

    # ---- settle the previous holder(s)' outstanding rent ----
    settle_choice = (request.form.get('settle_choice') or
                     ('add_credit' if request.form.get('txn_source') == 'transaction' else 'pay_now')).strip().lower()
    if settle_choice not in ('pay_now', 'add_credit'):
        settle_choice = 'pay_now'
    finalized_amount = 0.0
    credit_amount = 0.0
    recv_acc = None
    for rental, _location in sources:
        if int(rental.id) not in moved_by_source:
            continue
        recalc_rental_totals(rental.id)
        outstanding = (0.0 if (rental.billing_type or '').lower() == 'no_charge'
                       else float(rental.total_pending_amount or 0))
        if outstanding <= 0.001:
            continue
        if settle_choice == 'add_credit':
            # Nothing is collected now: the previous holder keeps the full
            # balance owed, even when some tools stay with them.
            rental.payment_status = 'credit'
            credit_amount += outstanding
            continue
        if recv_acc is None:
            from hdc.services.accounts import _accounts_default_company_cash
            acc_id = request.form.get('received_to_account_id', type=int)
            candidate = db.session.get(Account, int(acc_id)) if acc_id else None
            if (not candidate) or candidate.is_void \
                    or str(candidate.status or 'active').lower() != 'active' \
                    or str(candidate.type or '').lower() not in ('company', 'cash', 'bank'):
                # Never silently post cash to a default account from the
                # new transaction form. Legacy transfer forms keep theirs.
                candidate = (None if request.form.get('txn_source') == 'transaction'
                             else _accounts_default_company_cash())
            if not candidate:
                db.session.rollback()
                flash('Choose a Cash/Bank account to receive the finalised rent before transferring.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
            recv_acc = candidate
        payment = ToolRentalPayment(
            rental_id=rental.id, return_id=None, payment_date=txn_date,
            amount=outstanding,
            payment_mode=(request.form.get('payment_mode') or 'cash').strip().lower(),
            received_to_account_id=int(recv_acc.id),
            reference=(request.form.get('payment_reference') or '').strip(),
            notes=f'Rent finalised on transfer to {to_label}',
            created_by=current_user.id if hasattr(current_user, 'id') else None,
        )
        db.session.add(payment)
        db.session.flush()
        ok_acc, msg_acc, _ = post_tool_rental_payment_to_accounts(
            payment, rental=rental, commit=False)
        if not ok_acc:
            db.session.rollback()
            flash(msg_acc or 'Unable to post the finalised rent to the party ledger.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
        finalized_amount += outstanding

    # ---- record the hand-overs, including their per-tool splits ----
    handovers = {}
    for rental, location in sources:
        source_id = int(rental.id)
        lines = moved_by_source.get(source_id)
        if not lines:
            continue
        from_type, from_project_id, from_stage_id, from_customer_name, from_label = \
            from_parts[source_id]
        transfer = ToolRentalTransfer(
            rental_id=rental.id,
            from_type=from_type,
            from_project_id=from_project_id,
            from_stage_id=from_stage_id,
            from_customer_name=from_customer_name,
            from_location_label=from_label,
            to_type='site' if to_type == 'internal' else 'customer',
            to_project_id=to_project_id,
            to_stage_id=to_stage_id,
            to_customer_name=to_customer_name,
            to_location_label=to_label,
            qty_transferred=sum(line['qty'] for line in lines),
            transfer_date=txn_date,
            notes=(operator_notes or 'Selected tools transferred to a new rental cycle'),
            created_by=current_user.id if hasattr(current_user, 'id') else None,
        )
        db.session.add(transfer)
        db.session.flush()
        record_transfer_items(transfer, [(line['item'], line['qty']) for line in lines])
        handovers[source_id] = (transfer, from_label)

    # Selected lines leave their holder; unselected lines remain pending
    # there and can be transferred or returned later.
    for line in moved:
        item = line['item']
        rental = line['source']
        transfer, from_label = handovers[int(rental.id)]
        take = min(line['qty'], max(0.0, float(item.qty_pending or 0)))
        item.qty_returned = float(item.qty_returned or 0) + take
        item.qty_pending = max(0.0, float(item.qty_rented or 0) - item.qty_returned)
        movement_type = 'external_transfer' if to_type == 'external' else 'site_transfer'
        create_movement_log(
            tool_id=line['tool_id'], rental_id=rental.id,
            movement_type=movement_type,
            from_label=from_label, to_label=to_label, qty=take,
            transfer_id=transfer.id,
            notes=f'Transferred out of {rental.rental_code} to {to_label}',
        )

    # ---- start the destination's new rental cycle with every moved line ----
    source_codes = ' + '.join(lines[0]['source'].rental_code
                              for lines in moved_by_source.values())
    new_code = _next_rental_code()
    new_rental = ToolRental(
        rental_code=new_code, renter_type=to_type,
        project_id=to_project_id, stage_id=to_stage_id,
        customer_name=to_customer_name, customer_phone=to_customer_phone,
        customer_address=to_customer_address,
        rental_date=txn_date, expected_return_date=exp_date,
        billing_type=billing_type,
        billing_notes=(request.form.get('billing_notes') or '').strip(),
        total_rented_qty=moved_qty,
        total_amount=new_amount,
        total_paid=0.0, total_returned_qty=0.0,
        status='active',
        payment_status='no_charge' if billing_type == 'no_charge' else 'unpaid',
        notes=(f'{operator_notes} | Transferred from {source_codes}'
               if operator_notes else f'Transferred from {source_codes}'),
        created_by=current_user.id if hasattr(current_user, 'id') else None,
    )
    db.session.add(new_rental)
    db.session.flush()
    for line in moved:
        rental = line['source']
        transfer, from_label = handovers[int(rental.id)]
        sn_list = [s.serial_number for s in line.get('serials', [])]
        item_note = f'From transfer of {rental.rental_code}'
        if sn_list:
            item_note += f" [{', '.join(sn_list)}]"
        new_item = ToolRentalItem(
            rental_id=new_rental.id,
            tool_id=line['tool_id'],
            qty_rented=line['qty'], qty_returned=0.0, qty_pending=line['qty'],
            rate=line['rate'], amount=line['amount'],
            notes=item_note[:300],
        )
        db.session.add(new_item)
        db.session.flush()
        movement_type = 'external_transfer' if to_type == 'external' else 'site_transfer'
        if line.get('serials'):
            transfer_serials(
                serial_ids=[s.id for s in line['serials']],
                from_label=from_label,
                to_label=to_label,
                transfer_id=transfer.id,
                rental_id=new_rental.id,
                rental_item_id=new_item.id,
                movement_type=movement_type,
                notes=f'Transferred from {rental.rental_code} ({from_label}) to {new_code} ({to_label})',
                created_by=current_user.id if hasattr(current_user, 'id') else None,
                when=txn_date, commit=False,
            )
        create_movement_log(
            tool_id=line['tool_id'], rental_id=new_rental.id,
            movement_type='rental_out',
            from_label=from_label, to_label=to_label, qty=line['qty'],
            transfer_id=transfer.id,
            notes=f'New rental {new_code} from transfer of {rental.rental_code}',
        )

    for lines in moved_by_source.values():
        rental = lines[0]['source']
        transfer = handovers[int(rental.id)][0]
        transfer.to_rental_id = new_rental.id
        transfer.notes = (f'{operator_notes} | Transferred selected tools to new rental {new_code}'
                          if operator_notes else
                          f'Transferred selected tools to new rental {new_code}')

    if to_type == 'external' and to_customer_name:
        ensure_party(to_customer_name, party_type='rental', phone=to_customer_phone)

    for lines in moved_by_source.values():
        rental = lines[0]['source']
        recalc_rental_totals(rental.id)
        if credit_amount > 0 and float(rental.total_pending_amount or 0) > 0.001:
            rental.payment_status = 'credit'
        line_qty = sum(line['qty'] for line in lines)
        add = f'Transferred {line_qty:g} tools to {to_label} (new rental {new_code}).'
        src_note = (rental.notes or '').strip()
        rental.notes = (src_note + ' ' + add).strip() if src_note else add

    marked = [lines[0]['source'] for lines in moved_by_source.values()]
    moved_desc_parts = []
    for line in moved:
        sn_list = [s.serial_number for s in line.get('serials', [])]
        if sn_list and len(sn_list) <= 5:
            moved_desc_parts.append(f"{line['name']} x{line['qty']:g} ({', '.join(sn_list)})")
        else:
            moved_desc_parts.append(f"{line['name']} x{line['qty']:g}")
    moved_desc = ', '.join(moved_desc_parts)
    # Both sides of every hand-over now exist.  Reconcile exact identities
    # once, after to_rental_id is set, so no source piece is left orphaned.
    ensure_all_tools_serials(
        tools=list({db.session.get(Tool, line['tool_id']) for line in moved}),
        created_by=getattr(current_user, 'id', None), commit=False)
    db.session.commit()

    chain_str = ' > '.join(rental_transfer_chain(new_rental.id))
    holder_word = 'holder' if len(marked) == 1 else 'holders'
    if credit_amount > 0:
        settle_txt = f' {credit_amount:,.0f} PKR moved to credit for the previous {holder_word}.'
    elif finalized_amount > 0:
        settle_txt = f' Finalised {finalized_amount:,.0f} PKR rent from the previous {holder_word}.'
    else:
        settle_txt = ''
    flash(f'Transfer complete: {source_codes} → {new_code} for {to_label} '
          f'({moved_qty:g} tools: {moved_desc}).{settle_txt} '
          f'Chain: {chain_str}. New rental shown below.', 'success')
    return redirect(_txn_return_url(url_for('hdc_tool_rental_new', created=new_rental.id)))

def _audit_write_allowed():
    """Who may post an adjustment: finance roles, or an explicit grant."""
    role = (getattr(current_user, 'role', '') or '').strip().lower()
    granted = may_access_path(current_user, request.path, 'write')
    if granted is None:
        return role in ('admin', 'accountant')
    return bool(granted)

def _audit_redirect(audit_id):
    return redirect(url_for('hdc_tool_rental_audit_sheet', audit_id=int(audit_id)))

def _audit_counts_from_form(form):
    """Turn ``counted[<tool_id>]`` boxes into the service payload.

    A blank box and a typed ``0`` mean different things: blank is "nobody
    counted this yet", zero is "we counted the shelf and it is empty".  Only
    the second one produces a shortage, so the two are kept apart all the way
    into ``hdc_tool_audit_line.counted_qty``.
    """
    counts = {}
    for name, value in (form.items() if hasattr(form, 'items') else []):
        name = name or ''
        if '[' not in name:
            continue
        field, _, raw_id = name.partition('[')
        raw_id = raw_id.rstrip(']')
        if not raw_id.isdigit():
            continue
        text = (value or '').strip()
        slot = counts.setdefault(int(raw_id), {})
        if field == 'counted':
            slot['counted'] = text or None
        elif field == 'damaged':
            slot['damaged'] = text or 0
        elif field == 'notes':
            slot['notes'] = text
    return counts

def _audit_adjust_flash(ok, message, summary):
    """One wording for every adjust action, so the flash never undersells a loss."""
    summary = summary or {}
    if ok and not summary.get('done'):
        flash(summary.get('message') or message or
              'No discrepancy to adjust — the count is closed as verified.', 'info')
        return True
    if not ok:
        flash(message or 'Nothing could be adjusted on this count.', 'danger')
        return False
    parts = []
    if summary.get('losses'):
        parts.append(f"{summary.get('lost_qty', 0):g} piece(s) written off "
                     f"({summary.get('write_off_value', 0):,.0f} PKR)")
    if summary.get('returned_qty'):
        parts.append(f"{summary.get('returned_qty', 0):g} piece(s) back in store "
                     f"(not written off)")
    if summary.get('gains'):
        parts.append(f"+{summary.get('found_qty', 0):g} pcs added to stock")
    tail = (f"The sheet stays open — {summary.get('remaining')} finding(s) left unposted."
            if summary.get('remaining') else 'Owned stock now matches the count.')
    flash(f"Adjustments posted: {', '.join(parts) or 'stock corrected'}. {tail}", 'success')
    for remark in summary.get('remarks') or []:
        flash(remark, 'warning')
    return True


def register(app):
    """Install the one shared hook (the tools-scope context flag)."""
    @app.context_processor
    def _inject_tools_scope_flag():
        return {'tools_scope_limited': viewer_scope_limited}
