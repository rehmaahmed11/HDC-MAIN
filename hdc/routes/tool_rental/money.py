"""Rental money: payments, receipts, discounts, void and restore."""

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

def register(app):
    @app.route('/hdc/tool-rental/<int:rental_id>/payment', methods=['POST'])
    @_answers_txn_post_as_data
    @login_required
    @_money_write_required()
    def hdc_tool_rental_payment(rental_id):
        rental = ToolRental.query.get_or_404(rental_id)
        if rental.billing_type=='no_charge':
            flash('This rental is No Charge (contract included) - no payment needed.', 'info')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
        duplicate = _txn_reference_blocked(
            url_for('hdc_tool_rental_detail', rental_id=rental.id))
        if duplicate:
            return duplicate
        amount = max(0.0, _flt(request.form.get('amount')))
        if amount <=0:
            flash('Payment amount must be >0.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        # Cash may never exceed what is still owed.  An overpayment used to be
        # accepted silently: the rental flipped to 'paid', the surplus landed on
        # the customer's ledger as a credit and no KPI, report or receivable view
        # ever surfaced it again.
        outstanding_now = float(rental.total_pending_amount or 0.0)
        if amount > outstanding_now + 0.001:
            flash(f'Payment {amount:,.2f} PKR exceeds the outstanding balance '
                  f'{outstanding_now:,.2f} PKR on {rental.rental_code}. Record the '
                  f'exact amount due, or grant the difference as a discount.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        received_to_account_id = request.form.get('received_to_account_id', type=int)
        recv_acc = None
        if received_to_account_id:
            recv_acc = Account.query.get(int(received_to_account_id))
        if (not recv_acc) or recv_acc.is_void or str(recv_acc.status or 'active').lower() != 'active' or str(recv_acc.type or '').lower() not in ('company','cash','bank'):
            flash('Select a valid Cash/Bank receiving account (Company/Cash/Bank).', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        pay_date, _date_err = _strict_form_date(request.form.get('payment_date'), 'Payment date')
        if _date_err:
            flash(_date_err, 'danger')
            return redirect(request.referrer or url_for('hdc_tool_rental'))

        if _has_recent_duplicate(ToolRentalPayment, rental_id=rental.id, amount=amount, payment_date=pay_date, received_to_account_id=recv_acc.id):
            flash('Duplicate payment prevented.', 'warning')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        payment_mode = (request.form.get('payment_mode') or 'cash').strip().lower()
        reference = (request.form.get('reference') or '').strip()
        notes = _txn_note_text((request.form.get('notes') or '').strip())

        # Optional discount granted in the same settlement: cash + discount
        # together clear the balance, but only the cash reaches an account.
        discount_amt = max(0.0, _flt(request.form.get('discount')))
        discount_reason = (request.form.get('discount_reason') or 'goodwill').strip().lower()
        discount_notes = (request.form.get('discount_notes') or '').strip()
        if discount_amt > 0:
            # Cash + concession together may not exceed the bill.
            outstanding = float(rental.total_pending_amount or 0.0)
            if discount_amt > max(0.0, outstanding - amount) + 0.001:
                flash(f'Discount {discount_amt:,.2f} plus this {amount:,.2f} payment exceeds '
                      f'the outstanding {outstanding:,.2f} PKR.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        pay = ToolRentalPayment(
            rental_id=rental.id,
            payment_date=pay_date,
            amount=amount,
            discount=discount_amt,
            payment_mode=payment_mode,
            received_to_account_id=int(recv_acc.id),
            reference=reference,
            notes=notes,
            created_by=current_user.id if hasattr(current_user,'id') else None
        )
        db.session.add(pay)
        db.session.flush()

        ok_acc, msg_acc, _ = post_tool_rental_payment_to_accounts(pay, rental=rental, commit=False)
        if not ok_acc:
            db.session.rollback()
            flash(msg_acc or 'Unable to post payment in accounts.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        disc_row = None
        if discount_amt > 0:
            disc_row, ok_disc, msg_disc = record_tool_rental_discount(
                rental.id, discount_amt, discount_date=pay_date,
                reason=discount_reason, notes=discount_notes,
                payment_id=pay.id,
                created_by=current_user.id if hasattr(current_user,'id') else None,
                commit=False)
            if not ok_disc:
                db.session.rollback()
                flash(msg_disc or 'Unable to post discount in accounts.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        recalc_rental_totals(rental.id)
        db.session.commit()
        msg = f'Payment {amount:.2f} PKR received in {recv_acc.name} (Cash/Bank).'
        if disc_row is not None:
            msg += f' Discount {disc_row.amount:,.2f} PKR granted ({disc_row.reason_label}).'
        msg += f' Pending: {rental.total_pending_amount:.2f}'
        flash(msg, 'success')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

    @app.route('/hdc/tool-rental/payment/<int:payment_id>/void', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_payment_void(payment_id):
        pay = ToolRentalPayment.query.get_or_404(payment_id)
        if pay.is_void:
            flash('Payment already voided.', 'info')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=pay.rental_id)))
        reason = (request.form.get('void_reason') or '').strip() or 'Voided by user'
        pay.is_void = True
        pay.void_reason = reason
        pay.voided_at = _pkt_now_naive()
        void_tool_rental_payment_in_accounts(pay.id)
        # A discount granted alongside this payment goes with it: leaving it
        # alive would keep the bill settled for money the customer never paid.
        voided_discounts = void_discounts_for_payment(pay.id, reason=reason)
        recalc_rental_totals(pay.rental_id)
        db.session.commit()
        msg = 'Payment voided and removed from accounts.'
        if voided_discounts:
            msg += f' {voided_discounts} linked discount(s) voided with it.'
        flash(msg, 'warning')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=pay.rental_id)))

    @app.route('/hdc/tool-rental/payment/<int:payment_id>/receipt')
    @login_required
    def hdc_tool_rental_payment_receipt(payment_id):
        pay = ToolRentalPayment.query.get_or_404(payment_id)
        rental = pay.rental
        receipt_id = f"RCPT-TR-{pay.id:08d}"
        party_name = rental.customer_name if rental.renter_type=='external' else (rental.project.name if rental.project else 'Internal Site')
        return render_template('accounts/transaction_receipt.html',
            company_profile=_receipt_company_profile(),
            receipt_id=receipt_id,
            created_at=(pay.created_at or _pkt_now_naive()),
            tx_type='Tool Rental Payment Receipt',
            party_name=party_name,
            project_name=(rental.project.name if rental.project else '-'),
            stage_name=(rental.stage.name if rental.stage else '-'),
            account_used=(pay.received_to_account.name if pay.received_to_account else 'Company Cash'),
            amount=float(pay.amount or 0.0),
            amount_words=_amount_to_words(pay.amount or 0.0),
            note=((pay.notes or f'Rental {rental.rental_code}')
                  + (f' | Discount granted: {float(pay.discount or 0.0):,.2f} PKR (no cash)'
                     if float(pay.discount or 0.0) > 0 else '')),
            reference_id=f'tool_rental_payment#{pay.id}',
            recent_entries=[],
            recent_entries_title='',
            back_url=url_for('hdc_tool_rental_detail', rental_id=rental.id),
            print_label='Print / Save PDF'
        )

    @app.route('/hdc/tool-rental/<int:rental_id>/discount', methods=['POST'])
    @_answers_txn_post_as_data
    @login_required
    @_money_write_required()
    def hdc_tool_rental_add_discount(rental_id):
        """Grant a standalone discount (no cash involved) on a rental.

        This is the "waive off the rest" action: the bill shrinks, nothing is
        received into Cash/Bank, and the concession is posted to Accounts on
        its own so the ledger can always explain the missing money.
        """
        rental = ToolRental.query.get_or_404(rental_id)
        if rental.billing_type == 'no_charge':
            flash('This rental is No Charge (contract included) - there is nothing to discount.', 'info')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
        if rental.is_void:
            flash('Rental is voided.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
        duplicate = _txn_reference_blocked(
            url_for('hdc_tool_rental_detail', rental_id=rental.id))
        if duplicate:
            return duplicate

        amount = max(0.0, _flt(request.form.get('amount')))
        if amount <= 0:
            flash('Discount amount must be greater than zero.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        disc_date, _date_err = _strict_form_date(request.form.get('discount_date'), 'Discount date')
        if _date_err:
            flash(_date_err, 'danger')
            return redirect(request.referrer or url_for('hdc_tool_rental'))

        reason = (request.form.get('reason') or 'goodwill').strip().lower()
        notes = _txn_note_text((request.form.get('notes') or '').strip())

        row, ok_disc, msg_disc = record_tool_rental_discount(
            rental.id, amount, discount_date=disc_date, reason=reason, notes=notes,
            created_by=current_user.id if hasattr(current_user, 'id') else None,
            commit=False)
        if not ok_disc:
            db.session.rollback()
            flash(msg_disc or 'Unable to record discount.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        recalc_rental_totals(rental.id)
        db.session.commit()
        flash(f'Discount {row.amount:,.2f} PKR granted ({row.reason_label}). '
              f'Outstanding is now {rental.total_pending_amount:,.2f} PKR.', 'success')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

    @app.route('/hdc/tool-rental/discount/<int:discount_id>/void', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_discount_void(discount_id):
        """Take a granted discount back — the amount is owed again."""
        row = db.session.get(ToolRentalDiscount, discount_id)
        if row is None:
            flash('Discount not found.', 'danger')
            return redirect(url_for('hdc_tool_rental'))
        rental_id = int(row.rental_id)
        if row.is_void:
            flash('Discount is already voided.', 'info')
            return redirect(url_for('hdc_tool_rental_detail', rental_id=rental_id))
        _row, ok_disc, msg_disc = void_tool_rental_discount(
            discount_id,
            reason=(request.form.get('void_reason') or '').strip(),
            commit=False)
        if not ok_disc:
            db.session.rollback()
            flash(msg_disc or 'Unable to void discount.', 'danger')
            return redirect(url_for('hdc_tool_rental_detail', rental_id=rental_id))
        recalc_rental_totals(rental_id)
        db.session.commit()
        flash(f'Discount of {row.amount:,.2f} PKR voided — it is owed again and '
              f'removed from accounts.', 'warning')
        return redirect(url_for('hdc_tool_rental_detail', rental_id=rental_id))

    @app.route('/hdc/tool-rental/<int:rental_id>/void', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_void(rental_id):
        """Cancel a rental that should never have existed.

        Every piece still out goes back to the store and the rental leaves the
        books.  Money is deliberately *not* reversed here: a rental with a live
        payment or discount has to have those voided first, from this same page,
        so cash never disappears as a side-effect of a stock action.
        """
        rental = ToolRental.query.get_or_404(rental_id)
        detail_url = url_for('hdc_tool_rental_detail', rental_id=rental.id)
        reason = (request.form.get('void_reason') or '').strip()
        if not reason:
            flash('Give a reason for cancelling this rental.', 'danger')
            return redirect(_txn_return_url(detail_url))
        if _has_recent_duplicate(ToolRental, id=rental.id, is_void=True):
            flash('This rental was already cancelled.', 'info')
            return redirect(_txn_return_url(detail_url))
        ok, message, _row = void_tool_rental(
            rental.id, reason=reason,
            actor_id=getattr(current_user, 'id', None), commit=True)
        flash(message, 'success' if ok else 'danger')
        return redirect(_txn_return_url(detail_url))

    @app.route('/hdc/tool-rental/<int:rental_id>/restore', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_restore(rental_id):
        """Reinstate a cancelled rental (its pieces go out again)."""
        rental = ToolRental.query.get_or_404(rental_id)
        ok, message, _row = restore_tool_rental(
            rental.id, actor_id=getattr(current_user, 'id', None), commit=True)
        if not ok:
            db.session.rollback()
        flash(message, 'success' if ok else 'danger')
        return redirect(_txn_return_url(
            url_for('hdc_tool_rental_detail', rental_id=rental.id)))
