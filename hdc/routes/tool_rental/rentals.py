"""Rental lifecycle: new, edit, create, update, detail, return, transfer."""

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
from . import shared as _shared


def register(app):
    _create_transfer_rental = _shared._create_transfer_rental
    _new_rental_page_context = _shared._new_rental_page_context
    _rental_form_access_allowed = _shared._rental_form_access_allowed

    @app.route('/hdc/tool-rental/new')
    @login_required
    def hdc_tool_rental_new():
        """The rental creation form lives on its own page.

        The Rentals hub keeps the summary, the search and the list; its
        "New Rental" action opens this form.  Only users who may write the
        tools page can open it — the same users who could ever see the form.
        """
        if not _rental_form_access_allowed():
            flash('You do not have permission to create rentals.', 'danger')
            return redirect(url_for('hdc_tool_rental'))

        # Landing back here after a create (or a rejected create) keeps the
        # operator in one place: the form up top, the rentals they just made
        # *below* it.  ``created`` highlights the fresh rental so "where did my
        # rental go?" is answered on the same screen instead of a jump away.
        created_rental_id = request.args.get('created', type=int)
        created_rental = db.session.get(ToolRental, created_rental_id) if created_rental_id else None
        context = _new_rental_page_context()
        return render_template('tool_rental/tool_new_rental.html',
                               created_rental=created_rental, **context)

    @app.route('/hdc/tool-rental/<int:rental_id>/edit')
    @login_required
    def hdc_tool_rental_edit(rental_id):
        """Edit a rental on the very form that created it.

        The page is ``tool_new_rental.html`` in edit mode: every field the
        operator filled in to make the rental is here again, prefilled —
        renter type, site/customer, tools with their quantities and rates,
        rent type, dates and notes.  Nothing is left out, because nothing is
        duplicated: one template, one set of fields.
        """
        if not _rental_form_access_allowed():
            flash('You do not have permission to edit rentals.', 'danger')
            return redirect(url_for('hdc_tool_rental'))
        rental = ToolRental.query.get_or_404(rental_id)
        if rental.is_void:
            flash('This rental is voided — it cannot be edited.', 'danger')
            return redirect(url_for('hdc_tool_rental_detail', rental_id=rental.id))
        # Completed (returned / closed) rentals stay editable: their header
        # details can be corrected, while the tool lines and rent type lock
        # automatically once a return or payment exists.
        context = _new_rental_page_context(edit_rental=rental)
        return render_template('tool_rental/tool_new_rental.html',
                               created_rental=None, **context)

    @app.route('/hdc/tool-rental/create', methods=['POST'])
    @_answers_txn_post_as_data
    @login_required
    @_money_write_required()
    def hdc_tool_rental_create():
        # Serialize availability checks with cancellation/restoration and other issues.
        begin_sqlite_write(db.session.connection())
        # One form, two jobs: a brand-new rental, or a transfer that settles the
        # previous holder and starts a fresh cycle for the destination.
        duplicate = _txn_reference_blocked(url_for('hdc_tool_rental_new'))
        if duplicate:
            return duplicate
        txn_type = (request.form.get('txn_type') or 'new_rental').strip().lower()
        # The transaction page names the four create/transfer flows directly
        # (rent_out_customer, issue_own_site, transfer_site,
        # transfer_customer); the older page posts 'new_rental' / 'transfer'.
        # Both are first-class here, and the page's keys decide the renter type
        # so the destination panel cannot disagree with the transaction.
        if txn_type.startswith('transfer'):
            forced_renter = {'transfer_site': 'internal',
                             'transfer_customer': 'external'}.get(txn_type)
            return _create_transfer_rental(force_renter_type=forced_renter)

        forced_renter = {'rent_out_customer': 'external',
                         'issue_own_site': 'internal'}.get(txn_type)
        renter_type = (forced_renter or request.form.get('renter_type') or 'internal').strip().lower()
        if renter_type not in ('internal','external'):
            renter_type = 'internal'
        project_id = request.form.get('project_id', type=int) if renter_type=='internal' else None
        stage_id = request.form.get('stage_id', type=int) if renter_type=='internal' else None
        customer_name = (request.form.get('customer_name') or '').strip() if renter_type=='external' else None
        customer_phone = (request.form.get('customer_phone') or '').strip() if renter_type=='external' else None
        customer_address = (request.form.get('customer_address') or '').strip() if renter_type=='external' else None

        if renter_type=='internal' and not project_id:
            flash('Select a project/site for internal rental.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
        if renter_type=='external' and not customer_name:
            flash('Customer name required for external rental.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
        if renter_type == 'internal' and stage_id:
            stage = db.session.get(Stage, stage_id)
            if not stage or stage.project_id != project_id:
                flash('Selected stage does not belong to the selected project/site.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))

        billing_type = (request.form.get('billing_type') or 'fixed_fee').strip().lower()
        if billing_type not in ('no_charge','fixed_fee','per_day','per_hour'):
            billing_type = 'fixed_fee'

        rental_date, _date_err = _strict_form_date(request.form.get('rental_date'), 'Rental date')
        if _date_err:
            flash(_date_err, 'danger')
            return redirect(request.referrer or url_for('hdc_tool_rental'))
        expected_date, _date_err = _strict_form_date(request.form.get('expected_return_date'), 'Expected return date')
        if _date_err:
            flash(_date_err, 'danger')
            return redirect(request.referrer or url_for('hdc_tool_rental'))
        if not (request.form.get('expected_return_date') or '').strip():
            expected_date = None

        tool_ids = request.form.getlist('tool_id[]') or request.form.getlist('tool_id')
        qtys = request.form.getlist('qty[]') or request.form.getlist('qty')
        rates = request.form.getlist('rate[]') or request.form.getlist('rate')
        notes_list = request.form.getlist('item_notes[]') or request.form.getlist('item_notes')
        row_serials_list = request.form.getlist('row_serial_ids[]') or request.form.getlist('row_serial_ids')
        selected_serials_raw = (request.form.get('selected_serials') or '').strip()

        # Parse global selected_serials (if submitted from Individual Serials picker)
        global_serial_ids = []
        if selected_serials_raw:
            for tok in selected_serials_raw.split(','):
                tok = tok.strip()
                if tok.isdigit():
                    sid = int(tok)
                    if sid not in global_serial_ids:
                        global_serial_ids.append(sid)

        # If the user submitted via the Individual Serials picker and left tool_id[] empty,
        # build rows grouped by tool_id from the selected serials.
        non_empty_tool_ids = [t for t in tool_ids if str(t or '').strip()]
        if not non_empty_tool_ids and global_serial_ids:
            grouped_by_tid = {}
            for sid in global_serial_ids:
                s_obj = db.session.get(ToolSerial, sid)
                if not s_obj or getattr(s_obj, 'is_scrapped', False):
                    flash('One of the selected tool serials is invalid.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                if not s_obj.is_in_store:
                    flash(f'{s_obj.serial_number} is not available in store (currently at {s_obj.current_location_label}).', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                grouped_by_tid.setdefault(int(s_obj.tool_id), []).append(sid)
            tool_ids = [str(tid) for tid in grouped_by_tid.keys()]
            qtys = [str(len(sids)) for sids in grouped_by_tid.values()]
            rates = []
            notes_list = []
            row_serials_list = [','.join(str(sid) for sid in sids) for sids in grouped_by_tid.values()]

        if not tool_ids or len(tool_ids)!=len(qtys):
            flash('Add at least one tool item.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))

        parsed_items = []
        requested_by_tool = {}
        claimed_serial_ids = set()
        total_rented_qty = 0.0
        total_amount = 0.0
        for idx, (tid_raw, qty_raw) in enumerate(zip(tool_ids, qtys)):
            # Skip completely blank extra rows if at least one row is valid
            if not str(tid_raw or '').strip() and len(tool_ids) > 1:
                continue
            try:
                tid = int(tid_raw)
            except (TypeError, ValueError):
                flash(f'Invalid tool at row {idx+1}.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
            tool = Tool.query.get(tid)
            if not tool or tool.is_void:
                flash(f'Tool not found at row {idx+1}.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))

            ensure_tool_serials(tool=tool, commit=False)

            # Parse explicit serial markings selected for this row (e.g. Shovel No 5, Shovel No 6)
            raw_row_sids = row_serials_list[idx] if idx < len(row_serials_list) else ''
            explicit_sids = []
            for tok in str(raw_row_sids or '').split(','):
                tok = tok.strip()
                if tok.isdigit():
                    sid = int(tok)
                    if sid not in explicit_sids:
                        explicit_sids.append(sid)

            row_serials = []
            if explicit_sids:
                for sid in explicit_sids:
                    s_obj = db.session.get(ToolSerial, sid)
                    if not s_obj or s_obj.tool_id != tool.id or getattr(s_obj, 'is_scrapped', False):
                        flash(f'Invalid serial number selected for {tool.name} at row {idx+1}.', 'danger')
                        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                    if not s_obj.is_in_store:
                        flash(f'{s_obj.serial_number} is not available in store (currently out at {s_obj.current_location_label}).', 'danger')
                        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                    if sid in claimed_serial_ids:
                        flash(f'{s_obj.serial_number} was selected more than once.', 'danger')
                        return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                    claimed_serial_ids.add(sid)
                    row_serials.append(s_obj)
                qty = float(len(row_serials))
            else:
                qty = max(0.0, _flt(qty_raw))
                if qty <= 0:
                    flash(f'Quantity must be >0 at row {idx+1}.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
                # Auto-assign the first `qty` available in-store serial markings
                in_store_candidates = [s for s in tool.issuable_serials if s.id not in claimed_serial_ids]
                need_cnt = max(0, int(round(qty)))
                for s_obj in in_store_candidates[:need_cnt]:
                    claimed_serial_ids.add(s_obj.id)
                    row_serials.append(s_obj)

            available = tool_available_for_integrity(tool)
            requested_by_tool[tid] = requested_by_tool.get(tid, 0) + qty
            if requested_by_tool[tid] > available + 0.001:
                flash(integrity_message('Not enough available tool stock.', f'Not enough stock for {tool.name}: available {available}, requested {qty}.'), 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))
            rate_raw = rates[idx] if idx < len(rates) else tool.rental_rate_per_day
            rate = max(0.0, _flt(rate_raw, tool.rental_rate_per_day))
            if billing_type == 'no_charge':
                rate = 0.0
            amount = qty * rate
            note = (notes_list[idx] if idx < len(notes_list) else '').strip()
            if row_serials:
                sn_str = ', '.join(s.serial_number for s in row_serials)
                if sn_str not in note:
                    note = f"{note} [Serials: {sn_str}]".strip() if note else f"Serials: {sn_str}"
            parsed_items.append((tool, qty, rate, amount, note[:300], row_serials))
            total_rented_qty += qty
            total_amount += amount

        if not parsed_items:
            flash('Add at least one tool item.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_new')))

        rental_code = _next_rental_code()
        rental = ToolRental(
            rental_code=rental_code,
            renter_type=renter_type,
            project_id=project_id,
            stage_id=stage_id,
            customer_name=customer_name,
            customer_phone=customer_phone,
            customer_address=customer_address,
            rental_date=rental_date,
            expected_return_date=expected_date,
            billing_type=billing_type,
            billing_notes=_txn_billing_notes(),
            total_rented_qty=total_rented_qty,
            total_amount=total_amount if billing_type!='no_charge' else 0.0,
            total_paid=0.0,
            total_returned_qty=0.0,
            status='active',
            payment_status='no_charge' if billing_type=='no_charge' else 'unpaid',
            notes=_txn_note_text((request.form.get('notes') or '').strip()),
            created_by=current_user.id if hasattr(current_user,'id') else None
        )
        db.session.add(rental)
        db.session.flush()

        for tool, qty, rate, amount, note, row_serials in parsed_items:
            item = ToolRentalItem(
                rental_id=rental.id,
                tool_id=tool.id,
                qty_rented=qty,
                qty_returned=0.0,
                qty_pending=qty,
                rate=rate,
                amount=amount if billing_type!='no_charge' else 0.0,
                notes=note
            )
            db.session.add(item)
            db.session.flush()
            from_label = 'Warehouse / Store'
            if renter_type == 'internal' and project_id:
                proj = db.session.get(Project, project_id)
                to_label = proj.name if proj else 'Internal Site'
                if stage_id:
                    st = db.session.get(Stage, stage_id)
                    if st:
                        to_label += f" > {st.name}"
            else:
                to_label = customer_name or 'External Customer'
            if row_serials:
                assign_serials_to_rental(
                    rental_id=rental.id,
                    serial_ids=[s.id for s in row_serials],
                    rental_item_id=item.id,
                    location_label=to_label,
                    notes=f'Rental {rental_code} out to {to_label}',
                    created_by=current_user.id if hasattr(current_user, 'id') else None,
                    when=rental_date, commit=False,
                )
            create_movement_log(
                tool_id=tool.id,
                rental_id=rental.id,
                movement_type='rental_out',
                from_label=from_label,
                to_label=to_label,
                qty=qty,
                notes=f'Rental {rental_code} out'
            )
        # Explicit choices are already attached; quantity-only lines get their
        # remaining identities from the store in this same transaction.
        ensure_all_tools_serials(tools=list({row[0] for row in parsed_items}),
                                 created_by=getattr(current_user, 'id', None), commit=False)
        if renter_type == 'external' and customer_name:
            # The customer lands in the Parties module (sidebar → Parties)
            # under External Customers the moment the rental is booked, so
            # every HDC Tools transaction shows up there.
            ensure_party(customer_name, party_type='rental', phone=customer_phone)
        db.session.commit()
        # Stay on the create page: the fresh rental *shows below* the form,
        # highlighted, so the operator sees it land without navigating away.
        # Its row (and the Rentals hub) still lead to the detail view where
        # returns, payments and transfers are recorded.
        qty_word = 'tool' if abs(total_rented_qty - 1.0) < 0.001 else 'tools'
        flash(f'Rental {rental_code} created — {total_rented_qty:g} {qty_word} '
              f'shown in the list below.', 'success')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_new', created=rental.id)))

    @app.route('/hdc/tool-rental/<int:rental_id>/update', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_update(rental_id):
        """Save the edit form — the same fields the create form posts.

        Header details (renter, destination, rent type, dates, notes) are
        applied directly.  The tool lines are reconciled against what the form
        posted while the rental is still untouched (no return or transfer yet):
        resized lines move their serial markings with them, removed lines come
        back to the store, added lines go out like a fresh create.  Once a
        return or transfer exists, only the header details may change — the
        physical history belongs to the Return / Transfer forms by then.
        """
        begin_sqlite_write(db.session.connection())
        rental = ToolRental.query.get_or_404(rental_id)
        edit_url = url_for('hdc_tool_rental_edit', rental_id=rental.id)
        detail_url = url_for('hdc_tool_rental_detail', rental_id=rental.id)
        if rental.is_void:
            flash('This rental is voided — it cannot be edited.', 'danger')
            return redirect(detail_url)

        # ---- destination (same rules as the create form) ----
        renter_type = (request.form.get('renter_type') or rental.renter_type
                       or 'internal').strip().lower()
        if renter_type not in ('internal', 'external'):
            renter_type = 'internal'
        project_id = request.form.get('project_id', type=int) if renter_type == 'internal' else None
        stage_id = request.form.get('stage_id', type=int) if renter_type == 'internal' else None
        customer_name = (request.form.get('customer_name') or '').strip() if renter_type == 'external' else None
        customer_phone = (request.form.get('customer_phone') or '').strip() if renter_type == 'external' else None
        customer_address = (request.form.get('customer_address') or '').strip() if renter_type == 'external' else None

        if renter_type == 'internal' and not project_id:
            flash('Select a project/site for internal rental.', 'danger')
            return redirect(edit_url)
        if renter_type == 'external' and not customer_name:
            flash('Customer name required for external rental.', 'danger')
            return redirect(edit_url)
        if renter_type == 'internal' and stage_id:
            stage = db.session.get(Stage, stage_id)
            if not stage or stage.project_id != project_id:
                flash('Selected stage does not belong to the selected project/site.', 'danger')
                return redirect(edit_url)

        billing_type = (request.form.get('billing_type') or rental.billing_type
                        or 'fixed_fee').strip().lower()
        if billing_type not in ('no_charge', 'fixed_fee', 'per_day', 'per_hour'):
            billing_type = 'fixed_fee'
        money_moved = (any(not p.is_void for p in rental.payments)
                       or any(not d.is_void for d in rental.discounts))
        if billing_type != (rental.billing_type or '') and money_moved:
            flash('The rent type cannot change once money has been received or '
                  'a discount granted on this rental.', 'danger')
            return redirect(edit_url)

        rental_date_raw = (request.form.get('rental_date') or '').strip()
        try:
            rental_date = (datetime.strptime(rental_date_raw, '%Y-%m-%d').date()
                           if rental_date_raw else rental.rental_date)
        except Exception:
            rental_date = rental.rental_date
        expected_raw = (request.form.get('expected_return_date') or '').strip()
        try:
            expected_date = (datetime.strptime(expected_raw, '%Y-%m-%d').date()
                             if expected_raw else None)
        except Exception:
            expected_date = None

        # ---- tool lines (aligned arrays, one row each) ----
        tool_ids = request.form.getlist('tool_id[]') or request.form.getlist('tool_id')
        qtys = request.form.getlist('qty[]') or request.form.getlist('qty')
        rates = request.form.getlist('rate[]') or request.form.getlist('rate')
        notes_list = request.form.getlist('item_notes[]') or request.form.getlist('item_notes')
        item_ids = request.form.getlist('rental_item_id[]') or request.form.getlist('rental_item_id')

        rows = []
        for idx, tid_raw in enumerate(tool_ids):
            if not str(tid_raw or '').strip():
                continue
            try:
                tid = int(tid_raw)
            except (TypeError, ValueError):
                flash(f'Invalid tool at row {idx + 1}.', 'danger')
                return redirect(edit_url)
            tool = Tool.query.get(tid)
            if not tool or tool.is_void:
                flash(f'Tool not found at row {idx + 1}.', 'danger')
                return redirect(edit_url)
            qty = max(0.0, _flt(qtys[idx] if idx < len(qtys) else None))
            if qty <= 0:
                flash(f'Quantity must be >0 at row {idx + 1}.', 'danger')
                return redirect(edit_url)
            rate = max(0.0, _flt(rates[idx] if idx < len(rates) else None,
                                 tool.rental_rate_per_day))
            if billing_type == 'no_charge':
                rate = 0.0
            raw_item_id = str(item_ids[idx] if idx < len(item_ids) else '').strip()
            rows.append({
                'item_id': int(raw_item_id) if raw_item_id.isdigit() else None,
                'tool': tool,
                'qty': qty,
                'rate': rate,
                'note': (notes_list[idx] if idx < len(notes_list) else '').strip(),
            })
        if not rows:
            flash('A rental needs at least one tool line.', 'danger')
            return redirect(edit_url)

        # Integrity: after the edit, this rental may hold at most what the
        # store can release now plus what this rental already has out.
        posted_by_tool = {}
        for row in rows:
            posted_by_tool[int(row['tool'].id)] = (
                posted_by_tool.get(int(row['tool'].id), 0.0) + row['qty'])
        pending_by_tool = {}
        for item in rental.items:
            pending_by_tool[int(item.tool_id)] = (
                pending_by_tool.get(int(item.tool_id), 0.0)
                + float(item.qty_pending or 0))
        for tool_id, requested in posted_by_tool.items():
            tool = db.session.get(Tool, tool_id)
            if not tool:
                continue
            in_store_now = tool_available_for_integrity(tool)
            allowed = in_store_now + pending_by_tool.get(tool_id, 0.0)
            if requested > allowed + 0.001:
                flash(integrity_message(
                    'Not enough available tool stock.',
                    f'Not enough stock for {tool.name}: {in_store_now:g} in store '
                    f'plus {pending_by_tool.get(tool_id, 0.0):g} already on this '
                    f'rental, requested {requested:g}.'), 'danger')
                return redirect(edit_url)

        # ---- apply the header details ----
        old_location_label = rental.current_location_label
        rental.renter_type = renter_type
        rental.project_id = project_id
        rental.stage_id = stage_id
        rental.customer_name = customer_name
        rental.customer_phone = customer_phone
        rental.customer_address = customer_address
        rental.rental_date = rental_date
        rental.expected_return_date = expected_date
        rental.billing_type = billing_type
        rental.notes = (request.form.get('notes') or '').strip()
        rental.updated_at = _pkt_now_naive()

        if renter_type == 'internal' and project_id:
            proj = db.session.get(Project, project_id)
            to_label = proj.name if proj else 'Internal Site'
            if stage_id:
                st = db.session.get(Stage, stage_id)
                if st:
                    to_label += f" > {st.name}"
        else:
            to_label = customer_name or 'External Customer'

        # ---- reconcile the tool lines ----
        items_locked = bool(rental.returns or rental.transfers)
        if items_locked:
            existing_rows = sorted(
                (int(item.tool_id), round(float(item.qty_rented or 0), 3),
                 round(float(item.rate or 0), 3))
                for item in rental.items)
            posted_rows = sorted(
                (int(row['tool'].id), round(row['qty'], 3), round(row['rate'], 3))
                for row in rows)
            if existing_rows != posted_rows:
                flash('The tool lines cannot change on this rental — a return or '
                      'transfer is already recorded on it. The details were '
                      'updated; use Return / Transfer to move its tools.',
                      'warning')
        else:
            _apply_rental_item_edit(
                rental, rows, billing_type, to_label, old_location_label,
                actor_id=current_user.id if hasattr(current_user, 'id') else None)
            # Pieces still out sit where the form says the rental is, so their
            # location labels follow a changed destination too.
            for serial in ToolSerial.query.filter(
                    ToolSerial.current_rental_id == rental.id,
                    ToolSerial.is_in_store == False).all():
                if getattr(serial, 'is_scrapped', False) or serial.status == 'scrapped':
                    continue
                serial.current_location_label = to_label

            # The lines above changed what this rental holds, so the markings
            # have to follow *now*: which pieces are out is derived from the
            # open rental lines.  This sync used to happen on the next page
            # view, i.e. inside a GET that wrote to the database.
            for row in rows:
                if row.get('tool') is not None:
                    ensure_tool_serials(tool=row['tool'], commit=False)

        if renter_type == 'external' and customer_name:
            ensure_party(customer_name, party_type='rental', phone=customer_phone)

        recalc_rental_totals(rental.id)
        db.session.commit()
        flash(f'Rental {rental.rental_code} updated — '
              f'{float(rental.total_rented_qty or 0):g} tools, '
              f'{float(rental.total_pending_tools or 0):g} out, '
              f'{float(rental.total_pending_amount or 0):,.0f} PKR due.',
              'success')
        return redirect(detail_url)

    @app.route('/hdc/tool-rental/<int:rental_id>')
    @login_required
    def hdc_tool_rental_detail(rental_id):
        rental = ToolRental.query.get_or_404(rental_id)
        # Opening a rental used to recompute its totals and commit: twelve write
        # statements on a GET, plus a serial backfill further down.  Every write
        # path (create, edit, return, transfer, payment, discount, audit) already
        # recalculates, so the page just reads what those paths stored.

        items = ToolRentalItem.query.filter_by(rental_id=rental.id).all()
        returns = (ToolRentalReturn.query
                   .filter_by(rental_id=rental.id)
                   .order_by(ToolRentalReturn.return_date.desc(), ToolRentalReturn.id.desc())
                   .all())
        payments = (ToolRentalPayment.query
                    .filter_by(rental_id=rental.id)
                    .order_by(ToolRentalPayment.payment_date.desc(), ToolRentalPayment.id.desc())
                    .all())
        transfers = (ToolRentalTransfer.query
                     .filter_by(rental_id=rental.id)
                     .order_by(ToolRentalTransfer.transfer_date.desc(), ToolRentalTransfer.id.desc())
                     .all())
        tracking_chain = get_rental_tracking_chain(rental.id)
        movement_logs = (ToolMovementLog.query
                         .filter_by(rental_id=rental.id)
                         .order_by(ToolMovementLog.timestamp.asc(), ToolMovementLog.id.asc())
                         .all())
        projects = Project.query.order_by(Project.name.asc()).all()
        stages = Stage.query.options(joinedload(Stage.project)).order_by(Stage.name.asc()).all()
        tools = Tool.query.filter(Tool.is_void==False).order_by(Tool.name.asc()).all()
        receiving_accounts = get_receiving_accounts()
        # (id, label) pairs for the searchable account combos on this page.
        receiving_account_options = [
            (acc.id, '%s (%s) - Bal: %s' % (acc.name, acc.type,
                                             '{:,.0f}'.format(acc.opening_balance or 0)))
            for acc in receiving_accounts
        ]

        pending_tools = float(rental.total_rented_qty or 0) - float(rental.total_returned_qty or 0)
        # Outstanding = earned - cash received - discounts granted, so the
        # figure on this page can never drift from the rental's own totals.
        pending_amount = float(rental.total_pending_amount or 0.0)

        # Discounts granted on this rental (cash never moved for them).
        discounts = rental_discount_rows(rental.id)
        discount_total = sum(float(d.amount or 0.0) for d in discounts if not d.is_void)

        # account txns for this rental payments
        from hdc.models.accounts import AccountTransaction
        from hdc.models.tool_rental import ToolRentalAccountTxn
        payment_ids = [p.id for p in payments]
        acct_links = {}
        if payment_ids:
            links = (ToolRentalAccountTxn.query
                     .filter(ToolRentalAccountTxn.payment_id.in_(payment_ids))
                     .all())
            for link in links:
                acct_links.setdefault(link.payment_id, []).append(link.account_txn_id)

        # Serial markings currently out on this rental, grouped by rental_item_id
        rental_serials = get_serials_for_rental(rental.id)
        serials_by_item = {}
        unassigned_by_tool = {}
        for s_info in rental_serials:
            ri_id = s_info.get('rental_item_id')
            if ri_id:
                serials_by_item.setdefault(int(ri_id), []).append(s_info)
            else:
                unassigned_by_tool.setdefault(int(s_info['tool_id']), []).append(s_info)
        for it in items:
            slot = serials_by_item.setdefault(int(it.id), [])
            need = max(0, int(round(float(it.qty_pending or 0))) - len(slot))
            pool = unassigned_by_tool.get(int(it.tool_id), [])
            while need > 0 and pool:
                slot.append(pool.pop(0))
                need -= 1

        return_sources = rental_return_sources(rental, items)
        transfer_from_locations = {}
        for sources in return_sources.values():
            for source in sources:
                transfer_from_locations.setdefault(source['key'], source)
        transfer_from_locations = sorted(transfer_from_locations.values(),
                                         key=lambda source: source['label'].lower())
        latest_label = (rental.current_location_label or '').strip().casefold()
        default_transfer_from_key = next(
            (source['key'] for source in transfer_from_locations
             if source['label'].strip().casefold() == latest_label),
            transfer_from_locations[0]['key'] if transfer_from_locations else '')
        return render_template('tool_rental/tool_rental_detail.html',
            rental=rental,
            items=items,
            return_sources=return_sources,
            transfer_from_locations=transfer_from_locations,
            default_transfer_from_key=default_transfer_from_key,
            rental_serials=rental_serials,
            serials_by_item=serials_by_item,
            returns=returns,
            payments=payments,
            transfers=transfers,
            tracking_chain=tracking_chain,
            transfer_chain=rental_transfer_chain(rental.id),
            movement_logs=movement_logs,
            projects=projects,
            project_options=_tool_project_combo_options(projects),
            stages=stages,
            stage_options=_tool_stage_combo_options(stages),
            tools=tools,
            receiving_accounts=receiving_accounts,
            receiving_account_options=receiving_account_options,
            known_customers=known_tool_customers(),
            pending_tools=pending_tools,
            pending_amount=pending_amount,
            acct_links=acct_links,
            discounts=discounts,
            discount_total=discount_total,
            discount_reason_options=discount_reason_options(),
            can_write_tools=_rental_form_access_allowed(),
            live_money_rows=(sum(1 for p in payments if not p.is_void)
                             + sum(1 for d in discounts if not d.is_void)),
            today=_pkt_today().isoformat()
        )

    @app.route('/hdc/tool-rental/<int:rental_id>/return', methods=['POST'])
    @_answers_txn_post_as_data
    @login_required
    @_money_write_required()
    def hdc_tool_rental_return(rental_id):
        rental = ToolRental.query.get_or_404(rental_id)
        if rental.is_void:
            flash('Rental is voided.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
        duplicate = _txn_reference_blocked(
            url_for('hdc_tool_rental_detail', rental_id=rental.id))
        if duplicate:
            return duplicate

        for it in rental.items:
            if it.tool:
                ensure_tool_serials(tool=it.tool, commit=False)

        return_date, _date_err = _strict_form_date(request.form.get('return_date'), 'Return date')
        if _date_err:
            flash(_date_err, 'danger')
            return redirect(request.referrer or url_for('hdc_tool_rental'))

        return_type = (request.form.get('return_condition') or request.form.get('return_type') or 'partial').strip().lower()
        if return_type not in ('full','partial'):
            return_type = 'partial'

        payment_type = (request.form.get('payment_condition') or request.form.get('payment_type') or 'partial').strip().lower()
        if payment_type not in ('full','partial','credit','no_payment'):
            payment_type = 'partial'
        if rental.billing_type == 'no_charge':
            # A free issue has no settlement, even if an old form posts cash.
            payment_type = 'no_payment'

        rental_item_ids = request.form.getlist('rental_item_id[]') or request.form.getlist('rental_item_id')
        qty_returned_list = request.form.getlist('qty_returned[]') or request.form.getlist('qty_returned')
        condition_notes_list = request.form.getlist('condition_notes[]') or request.form.getlist('condition_notes')
        # Where each returned line physically sits (site / stage / customer).
        from_key_list = request.form.getlist('from_location_key[]') or request.form.getlist('from_location_key')
        all_rental_items = ToolRentalItem.query.filter_by(rental_id=rental.id).all()
        sources_by_item = rental_return_sources(rental, all_rental_items)

        if return_type == 'full':
            # One line per place the pieces are at, so a full return takes each
            # site's pieces from that site instead of from whichever came last.
            rental_item_ids, qty_returned_list = [], []
            condition_notes_list, from_key_list = [], []
            for it in all_rental_items:
                pending_qty = float(it.qty_pending or 0)
                if pending_qty <= 0.001:
                    continue
                srcs = sources_by_item.get(int(it.id)) or []
                if len(srcs) > 1:
                    for src in srcs:
                        rental_item_ids.append(str(it.id))
                        qty_returned_list.append(str(src['qty']))
                        condition_notes_list.append('')
                        from_key_list.append(src['key'])
                else:
                    rental_item_ids.append(str(it.id))
                    qty_returned_list.append(str(pending_qty))
                    condition_notes_list.append('')
                    from_key_list.append(srcs[0]['key'] if srcs else '')
        else:
            if not rental_item_ids or len(rental_item_ids)!=len(qty_returned_list):
                flash('For partial return, specify qty for each tool.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        total_tools_returned = 0.0
        parsed_returns = []
        claimed_return_serial_ids = set()
        for idx, (ri_id_raw, qty_raw) in enumerate(zip(rental_item_ids, qty_returned_list)):
            try:
                ri_id = int(ri_id_raw)
            except (TypeError, ValueError):
                continue
            r_item = ToolRentalItem.query.get(ri_id)
            if not r_item or int(r_item.rental_id)!=int(rental.id):
                flash(f'Invalid rental item {ri_id_raw}.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

            # Check if specific out-of-store serial markings were selected for return
            raw_ret_serials = (
                request.form.getlist(f'return_serial_ids_{r_item.id}[]')
                or request.form.getlist(f'return_serial_ids_{r_item.id}')
            )
            explicit_ret_sids = []
            for chunk in raw_ret_serials:
                for tok in str(chunk or '').split(','):
                    tok = tok.strip()
                    if tok.isdigit():
                        sid = int(tok)
                        if sid not in explicit_ret_sids:
                            explicit_ret_sids.append(sid)

            item_return_serials = []
            if return_type != 'full' and explicit_ret_sids:
                for sid in explicit_ret_sids:
                    s_obj = db.session.get(ToolSerial, sid)
                    if s_obj and not s_obj.is_in_store and s_obj.tool_id == r_item.tool_id and sid not in claimed_return_serial_ids:
                        claimed_return_serial_ids.add(sid)
                        item_return_serials.append(s_obj)
                qty_ret = float(len(item_return_serials))
            else:
                qty_ret = max(0.0, _flt(qty_raw))
                if qty_ret > 0:
                    candidates = get_out_of_store_serials(
                        tool_id=r_item.tool_id,
                        rental_id=rental.id,
                        rental_item_id=r_item.id,
                    )
                    for s_obj in candidates:
                        if s_obj.id not in claimed_return_serial_ids and len(item_return_serials) < int(round(qty_ret)):
                            claimed_return_serial_ids.add(s_obj.id)
                            item_return_serials.append(s_obj)

            if qty_ret <= 0:
                continue
            if qty_ret > float(r_item.qty_pending or 0) + 0.001:
                flash(f'Return qty {qty_ret} exceeds pending {r_item.qty_pending} for {r_item.tool.name}.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
            cond_note = (condition_notes_list[idx] if idx < len(condition_notes_list) else '').strip()
            from_key = (from_key_list[idx] if idx < len(from_key_list) else '').strip()
            srcs = sources_by_item.get(int(r_item.id)) or []
            chosen_src = None
            if from_key:
                chosen_src = next((x for x in srcs if x['key'].casefold() == from_key.casefold()), None)
                if chosen_src is None:
                    flash(f'{r_item.tool.name}: that site/customer no longer holds this tool. '
                          f'Reload the rental and choose again.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
            elif len(srcs) == 1:
                chosen_src = srcs[0]
            elif len(srcs) > 1:
                flash(f'Choose where the returned {r_item.tool.name} came from (site or customer).', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
            if chosen_src is not None and qty_ret > float(chosen_src['qty']) + 0.001:
                flash(f"Only {chosen_src['qty']:g} {r_item.tool.name} are at {chosen_src['label']}; "
                      f"cannot return {qty_ret:g} from there.", 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
            from_key_value = chosen_src['key'] if chosen_src is not None else None
            if item_return_serials:
                sn_str = ', '.join(s.serial_number for s in item_return_serials)
                if sn_str not in cond_note:
                    cond_note = f"{cond_note} [Serials: {sn_str}]".strip() if cond_note else f"Serials: {sn_str}"
            parsed_returns.append((r_item, qty_ret, cond_note[:300], item_return_serials, from_key_value))
            total_tools_returned += qty_ret

        if total_tools_returned <= 0:
            flash('No tools marked for return.', 'warning')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        amount_paid_raw = (request.form.get('amount_paid') or '0').strip()
        amount_paid = max(0.0, _flt(amount_paid_raw))

        if payment_type == 'full':
            # Discount-aware: "pay everything still owed" means the outstanding
            # balance, which discounts have already reduced.
            pending_amt = float(rental.total_pending_amount or 0.0)
            amount_paid = max(0.0, pending_amt) if rental.billing_type!='no_charge' else 0.0
        elif payment_type == 'no_payment' or rental.billing_type=='no_charge':
            amount_paid = 0.0
        elif payment_type == 'credit':
            amount_paid = max(0.0, _flt(request.form.get('amount_paid') or 0))

        # Same rule as the standalone payment form: never take more cash than
        # the rental still owes, or the surplus becomes an invisible credit.
        if amount_paid > 0 and rental.billing_type != 'no_charge':
            owed_now = float(rental.total_pending_amount or 0.0)
            if amount_paid > owed_now + 0.001:
                flash(f'Payment {amount_paid:,.2f} PKR exceeds the outstanding balance '
                      f'{owed_now:,.2f} PKR on {rental.rental_code}.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        # receiving account for this return's payment
        received_to_account_id = request.form.get('received_to_account_id', type=int)
        recv_acc = None
        if amount_paid > 0:
            if received_to_account_id:
                recv_acc = Account.query.get(int(received_to_account_id))
            if (not recv_acc) or recv_acc.is_void or str(recv_acc.status or 'active').lower() != 'active' or str(recv_acc.type or '').lower() not in ('company','cash','bank'):
                flash('Select a valid Cash/Bank receiving account for payment.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        # duplicate guard
        if _has_recent_duplicate(ToolRentalReturn, rental_id=rental.id, total_tools_returned=total_tools_returned, amount_paid=amount_paid, return_date=return_date):
            flash('Duplicate return prevented (same values submitted too quickly).', 'warning')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        ret_rec = ToolRentalReturn(
            rental_id=rental.id,
            return_date=return_date,
            return_type=return_type,
            payment_type=payment_type,
            total_tools_returned=total_tools_returned,
            amount_paid=amount_paid if rental.billing_type!='no_charge' else 0.0,
            notes=_txn_note_text((request.form.get('notes') or '').strip()),
            created_by=current_user.id if hasattr(current_user,'id') else None
        )
        db.session.add(ret_rec)
        db.session.flush()

        for r_item, qty_ret, cond_note, item_return_serials, from_key_value in parsed_returns:
            ret_item = ToolRentalReturnItem(
                return_id=ret_rec.id,
                rental_item_id=r_item.id,
                tool_id=r_item.tool_id,
                qty_returned=qty_ret,
                condition_notes=cond_note,
                from_location_key=from_key_value,
            )
            db.session.add(ret_item)
            r_item.qty_returned = float(r_item.qty_returned or 0) + qty_ret
            r_item.qty_pending = max(0.0, float(r_item.qty_rented or 0) - float(r_item.qty_returned or 0))
            from_label = rental.current_location_label or 'Site'
            to_label = 'Warehouse / Store'
            if item_return_serials:
                return_serials_from_rental(
                    rental_id=rental.id,
                    serial_ids=[s.id for s in item_return_serials],
                    return_id=ret_rec.id,
                    created_by=current_user.id if hasattr(current_user, 'id') else None,
                    when=return_date, commit=False,
                )
            create_movement_log(
                tool_id=r_item.tool_id,
                rental_id=rental.id,
                movement_type='return_in',
                from_label=from_label,
                to_label=to_label,
                qty=qty_ret,
                return_id=ret_rec.id,
                notes=f'Return {ret_rec.id}: {qty_ret} pcs'
            )

        # A return can settle the bill partly with cash and partly with a
        # discount ("forget the last 2,000"), so read it before the payment.
        discount_amt = max(0.0, _flt(request.form.get('discount_amount')))
        discount_reason = (request.form.get('discount_reason') or 'goodwill').strip().lower()
        discount_notes = (request.form.get('discount_notes') or '').strip()

        pay_record = None
        if (amount_paid > 0 or discount_amt > 0) and rental.billing_type!='no_charge':
            pay_record = ToolRentalPayment(
                rental_id=rental.id,
                return_id=ret_rec.id,
                payment_date=return_date,
                amount=amount_paid,
                discount=discount_amt,
                payment_mode=(request.form.get('payment_mode') or 'cash').strip().lower(),
                received_to_account_id=int(recv_acc.id) if recv_acc else None,
                reference=(request.form.get('payment_reference') or '').strip(),
                notes=f'Payment on return {ret_rec.id}',
                created_by=current_user.id if hasattr(current_user,'id') else None
            )
            db.session.add(pay_record)
            db.session.flush()
            # post the cash leg to accounts
            if amount_paid > 0:
                ok_acc, msg_acc, _ = post_tool_rental_payment_to_accounts(pay_record, rental=rental, commit=False)
                if not ok_acc:
                    db.session.rollback()
                    flash(msg_acc or 'Unable to post rental payment in accounts.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
            # ...and the discount leg, so the receivable shrinks by both
            if discount_amt > 0:
                _drow, ok_disc, msg_disc = record_tool_rental_discount(
                    rental.id, discount_amt, discount_date=return_date,
                    reason=discount_reason, notes=discount_notes,
                    payment_id=pay_record.id, return_id=ret_rec.id,
                    created_by=current_user.id if hasattr(current_user,'id') else None,
                    commit=False)
                if not ok_disc:
                    db.session.rollback()
                    flash(msg_disc or 'Unable to post rental discount.', 'danger')
                    return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
        elif payment_type=='credit' and rental.billing_type!='no_charge':
            rental.payment_status = 'credit'

        recalc_rental_totals(rental.id)
        if payment_type=='credit' and float(rental.total_pending_amount or 0) > 0:
            rental.payment_status = 'credit'

        db.session.commit()
        recv_name = recv_acc.name if recv_acc else '-'
        flash(f'Return recorded: {total_tools_returned} tools, {amount_paid:.2f} PKR paid to {recv_name}. Pending tools: {rental.total_pending_tools:.0f}, Pending amount: {rental.total_pending_amount:.2f}', 'success')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

    @app.route('/hdc/tool-rental/<int:rental_id>/transfer', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_transfer(rental_id):
        rental = ToolRental.query.get_or_404(rental_id)
        if rental.status in ('returned','closed'):
            flash('Rental already closed, cannot transfer.', 'warning')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        from_label = rental.current_location_label or 'Unknown'
        to_type = (request.form.get('to_type') or 'site').strip().lower()
        if to_type not in ('site','customer','warehouse'):
            to_type = 'site'

        to_project_id = request.form.get('to_project_id', type=int) if to_type=='site' else None
        to_stage_id = request.form.get('to_stage_id', type=int) if to_type=='site' else None
        to_customer_name = (request.form.get('to_customer_name') or '').strip() if to_type=='customer' else None

        if to_type=='site' and not to_project_id:
            flash('Select destination project/site.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
        if to_type=='customer' and not to_customer_name:
            flash('Enter destination customer name.', 'danger')
            return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
        if to_type == 'site' and to_stage_id:
            stage = db.session.get(Stage, to_stage_id)
            if not stage or stage.project_id != to_project_id:
                flash('Selected stage does not belong to the destination project/site.', 'danger')
                return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))

        if to_type=='site' and to_project_id:
            proj = db.session.get(Project, to_project_id)
            to_label = proj.name if proj else f'Project #{to_project_id}'
            if to_stage_id:
                st = db.session.get(Stage, to_stage_id)
                if st:
                    to_label += f" > {st.name}"
        elif to_type=='customer':
            to_label = to_customer_name
        else:
            to_label = 'Warehouse / Store'

        qty_transferred = max(0.0, _flt(request.form.get('qty_transferred'), rental.total_pending_tools))
        if qty_transferred <=0:
            qty_transferred = float(rental.total_pending_tools or 0)

        transfer_date, _date_err = _strict_form_date(request.form.get('transfer_date'), 'Transfer date')
        if _date_err:
            flash(_date_err, 'danger')
            return redirect(request.referrer or url_for('hdc_tool_rental'))

        from_project_id = None
        from_stage_id = None
        from_customer_name = None
        source_items = ToolRentalItem.query.filter_by(rental_id=rental.id).all()
        available_sources = {}
        for sources in rental_return_sources(rental, source_items).values():
            for source in sources:
                available_sources.setdefault(source['key'].casefold(), source)
        requested_from_key = (request.form.get('from_location_key') or '').strip()
        if requested_from_key:
            source = available_sources.get(requested_from_key.casefold())
            if source is None:
                flash('Those pieces are no longer at that holder — reload the issue and choose the current site/customer.', 'danger')
                return redirect(request.referrer or url_for('hdc_tool_rental'))
            from_project_id = source.get('project_id') or None
            from_stage_id = source.get('stage_id') or None
            from_customer_name = source.get('customer_name')
            from_label = source['label']
        else:
            last_transfer = (ToolRentalTransfer.query
                             .filter_by(rental_id=rental.id)
                             .order_by(ToolRentalTransfer.transfer_date.desc(), ToolRentalTransfer.id.desc())
                             .first())
            if last_transfer:
                from_project_id = last_transfer.to_project_id
                from_stage_id = last_transfer.to_stage_id
                from_customer_name = last_transfer.to_customer_name
            else:
                from_project_id = rental.project_id
                from_stage_id = rental.stage_id
                from_customer_name = rental.customer_name

        # ---- a transfer has to actually go somewhere ----
        # Posting "Site B -> Site B" writes a row, a movement log and moves the
        # serials' labels for nothing, and the location chain then reads
        # 'Site B › Site B'.
        _detail_url = url_for('hdc_tool_rental_detail', rental_id=rental.id)
        if to_type == 'site':
            same_place = (int(to_project_id or 0) == int(from_project_id or 0)
                          and int(to_stage_id or 0) == int(from_stage_id or 0))
        elif to_type == 'customer':
            same_place = (not from_project_id
                          and (to_customer_name or '').strip().lower()
                          == (from_customer_name or '').strip().lower()
                          and bool((to_customer_name or '').strip()))
        else:  # warehouse
            same_place = not from_project_id and str(from_label).strip().lower() in (
                'warehouse / store', 'warehouse', 'store')
        if same_place or str(to_label).strip().lower() == str(from_label).strip().lower():
            flash(f'{rental.rental_code} is already at "{from_label}" — pick a different '
                  f'destination to transfer it.', 'warning')
            return redirect(_txn_return_url(_detail_url))

        # ---- double-submit / retry guard (same values within 12 seconds) ----
        if _has_recent_duplicate(ToolRentalTransfer, rental_id=rental.id,
                                 to_project_id=to_project_id, to_stage_id=to_stage_id,
                                 to_customer_name=to_customer_name,
                                 qty_transferred=qty_transferred,
                                 transfer_date=transfer_date):
            flash('Duplicate transfer prevented (same destination and quantity '
                  'submitted too quickly).', 'warning')
            return redirect(_txn_return_url(_detail_url))

        # Synchronize BEFORE the transfer changes the location book.  Doing it
        # afterwards lets the new destination pull arbitrary pieces out of A
        # before the operator's selected pieces have actually moved.
        for ri in ToolRentalItem.query.filter_by(rental_id=rental.id).all():
            if ri.tool:
                ensure_tool_serials(tool=ri.tool, commit=False)

        transfer = ToolRentalTransfer(
            rental_id=rental.id,
            from_type='site' if from_project_id else 'customer',
            from_project_id=from_project_id,
            from_stage_id=from_stage_id,
            from_customer_name=from_customer_name if not from_project_id else None,
            from_location_label=from_label,
            to_type=to_type,
            to_project_id=to_project_id,
            to_stage_id=to_stage_id,
            to_customer_name=to_customer_name,
            to_location_label=to_label,
            qty_transferred=qty_transferred,
            transfer_date=transfer_date,
            notes=(request.form.get('notes') or '').strip(),
            # Moving pieces back to the warehouse is a return: the rental line
            # stops holding them (see the post-transfer block below).
            closes_rental=(to_type == 'warehouse'),
            created_by=current_user.id if hasattr(current_user,'id') else None
        )
        db.session.add(transfer)
        db.session.flush()

        rental_items = ToolRentalItem.query.filter_by(rental_id=rental.id).filter(ToolRentalItem.qty_pending>0).all()

        # Split the transferred quantity across tools so the dashboard can say
        # *which* tool moved where (not just "20 pcs left Site1").  Per-tool
        # qty_transfer[] or site_transfer_serial_ids_<id>[] fields win; otherwise
        # allocate_transfer_qty fills the pending lines up to the requested total.
        per_item_raw = request.form.getlist('qty_transfer[]') or request.form.getlist('qty_transfer')
        item_id_raw = request.form.getlist('rental_item_id[]') or request.form.getlist('rental_item_id')
        allocations = []
        serials_for_item_transfer = {}
        claimed_site_serials = set()

        by_id = {int(ri.id): ri for ri in rental_items}
        # First check if explicit out-of-store serial markings were selected per item
        for ri in rental_items:
            raw_sids = (
                request.form.getlist(f'transfer_serial_ids_{ri.id}[]')
                or request.form.getlist(f'transfer_serial_ids_{ri.id}')
                or request.form.getlist(f'site_transfer_serial_ids_{ri.id}[]')
                or request.form.getlist(f'site_transfer_serial_ids_{ri.id}')
            )
            chosen_sids = []
            for chunk in raw_sids:
                for tok in str(chunk or '').split(','):
                    tok = tok.strip()
                    if tok.isdigit():
                        sid = int(tok)
                        s_obj = db.session.get(ToolSerial, sid)
                        if (not s_obj or s_obj.is_in_store or s_obj.is_scrapped
                                or s_obj.tool_id != ri.tool_id
                                or (s_obj.current_rental_id and s_obj.current_rental_id != rental.id)
                                or (s_obj.current_rental_item_id not in (None, ri.id))
                                or (s_obj.current_location_label or '') != from_label):
                            flash('A selected piece is not held by that rental at the chosen source. Reload the issue and pick from that holder.', 'danger')
                            return redirect(request.referrer or url_for('hdc_tool_rental'))
                        if sid not in claimed_site_serials:
                            claimed_site_serials.add(sid)
                            chosen_sids.append(s_obj)
            if chosen_sids:
                serials_for_item_transfer[int(ri.id)] = chosen_sids

        if per_item_raw and len(per_item_raw) == len(item_id_raw):
            for ri_id_raw, qty_raw in zip(item_id_raw, per_item_raw):
                try:
                    ri = by_id.get(int(ri_id_raw))
                except (TypeError, ValueError):
                    ri = None
                if not ri:
                    continue
                chosen_s = serials_for_item_transfer.get(int(ri.id), [])
                if chosen_s:
                    take = min(float(len(chosen_s)), float(ri.qty_pending or 0))
                else:
                    take = max(0.0, _flt(qty_raw))
                    take = min(take, float(ri.qty_pending or 0))
                if take > 0:
                    allocations.append((ri, take))
        elif serials_for_item_transfer:
            for ri_id, chosen_s in serials_for_item_transfer.items():
                ri = by_id.get(int(ri_id))
                if ri:
                    take = min(float(len(chosen_s)), float(ri.qty_pending or 0))
                    if take > 0:
                        allocations.append((ri, take))
        if not allocations:
            allocations = allocate_transfer_qty(
                [(ri, float(ri.qty_pending or 0)) for ri in rental_items], qty_transferred)

        moved_qty = 0.0
        moved_tools = []
        movement_type = 'site_transfer' if to_type=='site' else 'external_transfer'
        for ri, take in allocations:
            moved_qty += float(take)
            chosen_s = serials_for_item_transfer.get(int(ri.id), [])
            if not chosen_s:
                candidates = get_out_of_store_serials(
                    tool_id=ri.tool_id,
                    rental_id=rental.id,
                    rental_item_id=ri.id,
                    location_label=from_label,
                )
                for s_obj in candidates:
                    if s_obj.id not in claimed_site_serials and len(chosen_s) < int(round(float(take))):
                        claimed_site_serials.add(s_obj.id)
                        chosen_s.append(s_obj)
            if chosen_s and to_type == 'warehouse':
                # back in the store: the markings come home, not "transferred"
                return_serials_from_rental(
                    rental_id=rental.id,
                    serial_ids=[s.id for s in chosen_s[:int(round(float(take)))]],
                    created_by=current_user.id if hasattr(current_user, 'id') else None,
                    notes=f'Transfer {from_label} > {to_label}',
                    commit=False,
                )
            elif chosen_s:
                transfer_serials(
                    serial_ids=[s.id for s in chosen_s[:int(round(float(take)))]],
                    from_label=from_label,
                    to_label=to_label,
                    transfer_id=transfer.id,
                    rental_id=rental.id,
                    rental_item_id=ri.id,
                    movement_type=movement_type,
                    notes=f'Transfer {from_label} > {to_label}',
                    created_by=current_user.id if hasattr(current_user, 'id') else None,
                    when=transfer_date, commit=False,
                )
                sn_txt = ', '.join(s.serial_number for s in chosen_s[:int(round(float(take)))])
                moved_tools.append(f'{ri.tool.name if ri.tool else ri.tool_id} x{take:g} ({sn_txt})')
            else:
                moved_tools.append(f'{ri.tool.name if ri.tool else ri.tool_id} x{take:g}')
            create_movement_log(
                tool_id=ri.tool_id,
                rental_id=rental.id,
                movement_type=movement_type,
                from_label=from_label,
                to_label=to_label,
                qty=float(take),
                transfer_id=transfer.id,
                notes=f'Transfer {from_label} > {to_label}'
            )
        record_transfer_items(transfer, allocations)
        if to_type == 'warehouse':
            # the pieces are home: the rental line gives them up, exactly as a
            # return would, so the customer / site stops showing them as out
            for ri, take in allocations:
                ri.qty_returned = float(ri.qty_returned or 0) + float(take)
                ri.qty_pending = max(0.0, float(ri.qty_rented or 0) - float(ri.qty_returned or 0))
            recalc_rental_totals(rental.id)
        transfer.qty_transferred = moved_qty or float(qty_transferred or 0)
        # The event and its final quantity split are now both recorded.  Sync
        # identities against that final position, not against a half-written
        # transfer, and repair any quantity-only/legacy pieces in the same write.
        ensure_all_tools_serials(tools=list({ri.tool for ri, _take in allocations if ri.tool}),
                                 created_by=getattr(current_user, 'id', None), commit=False)
        db.session.commit()
        chain_str = " > ".join(rental.tracking_chain)
        moved_desc = f'{moved_qty:g} qty' if allocations else f'{qty_transferred:g} qty'
        detail = f' — {", ".join(moved_tools)}' if moved_tools else ''
        flash(f'Tools transferred: {from_label} to {to_label} ({moved_desc}{detail}). '
              f'Chain: {chain_str}', 'success')
        return redirect(_txn_return_url(url_for('hdc_tool_rental_detail', rental_id=rental.id)))
