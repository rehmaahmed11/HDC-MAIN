"""JSON endpoints the tool pages call.  Paths and payloads are unchanged."""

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
    @app.route('/hdc/api/tool-rental/tools-available')
    @login_required
    def hdc_api_tools_available():
        tools = Tool.query.filter(Tool.is_void==False, Tool.status=='active').order_by(Tool.name.asc()).all()
        data = []
        for t in tools:
            data.append({
                'id': t.id,
                'code': t.tool_code,
                'name': t.name,
                'unit': t.unit,
                'total_qty': float(t.total_quantity or 0),
                'available_qty': float(t.available_qty),
                'rented_out': float(t.rented_out_qty),
                'rate': float(t.rental_rate_per_day or 0)
            })
        return jsonify(data)

    @app.route('/hdc/api/tool-rental/rental/<int:rental_id>/pending-items')
    @login_required
    def hdc_api_rental_pending_items(rental_id):
        rental = ToolRental.query.get_or_404(rental_id)
        items = []
        for it in rental.items:
            if float(it.qty_pending or 0) > 0.001:
                items.append({
                    'rental_item_id': it.id,
                    'tool_id': it.tool_id,
                    'tool_name': it.tool.name if it.tool else '-',
                    'tool_code': it.tool.tool_code if it.tool else '-',
                    'qty_rented': float(it.qty_rented or 0),
                    'qty_returned': float(it.qty_returned or 0),
                    'qty_pending': float(it.qty_pending or 0),
                    'rate': float(it.rate or 0)
                })
        return jsonify(items)

    @app.route('/hdc/api/tool-rental/receiving-accounts')
    @login_required
    def hdc_api_receiving_accounts():
        accs = get_receiving_accounts()
        return jsonify([{'id': a.id, 'name': a.name, 'type': a.type, 'balance': float(a.opening_balance or 0)} for a in accs])

    @app.route('/hdc/api/tool-rental/dashboard')
    @login_required
    def hdc_api_tool_dashboard():
        """Machine-readable position: totals, split, per-tool rows, locations.

        Feeds the Tools dashboard charts and any external analysis without
        re-implementing the reconciliation rules.
        """
        ledger = tool_ledger()
        summary = dashboard_summary(ledger)
        recon = summary['recon']
        return jsonify({
            'as_of': _pkt_today().isoformat(),
            'totals': ledger['totals'],
            'reconciliation': {
                'owned': recon['owned'], 'in_store': recon['in_store'],
                'own_project': recon['own_project'], 'customer': recon['customer'],
                'total_sent': recon['total_sent'], 'accounted': recon['accounted'],
                'variance': recon['variance'], 'balanced': recon['balanced'],
                # A record-scoped caller sees filtered rentals against the full
                # tool list, so the balance is deliberately not asserted.
                'scope_limited': bool(recon.get('scope_limited')),
            },
            'split': summary['split'],
            # every location, not just the top few — an analyst reconciling
            # "where are all 533 pieces" needs the full list to add up
            'locations': list(location_summary(ledger)),
            'tools': [{
                'tool_id': r['tool_id'], 'code': r['code'], 'name': r['name'],
                'category': r['category'], 'unit': r['unit'],
                'owned': r['owned_qty'], 'in_store': r['in_store_qty'],
                'own_project': r['own_project_qty'], 'customer': r['customer_qty'],
                'out': r['out_qty'], 'utilization_pct': r['utilization_pct'],
                'overdue': r['overdue_qty'], 'days_out': r['oldest_days_out'],
                'unaccounted': r['unaccounted'], 'current_label': r['current_label'],
                'purchased_qty': r['purchased_qty'], 'purchased_value': r['purchased_value'],
                'scrapped_qty': r['scrapped_qty'], 'scrapped_value': r['scrapped_value'],
            } for r in ledger['tools']],
        })

    @app.route('/hdc/api/tool-rental/serials/in-store')
    @login_required
    def hdc_api_serials_in_store():
        """Get all serials currently IN STORE for the New Rental data-driven picker.

        Optional query params:
            category_id: Filter by ToolCategory ID
            tool_id: Filter by Tool ID
        """
        category_id = request.args.get('category_id', type=int)
        tool_id = request.args.get('tool_id', type=int)
        serials = get_serials_in_store_summary(category_id=category_id, tool_id=tool_id)
        by_tool = {}
        categories_map = {}
        for s in serials:
            tid = s['tool_id']
            cid = s.get('category_id') or 0
            cname = s.get('category_name') or s['tool_name']
            categories_map[cid] = {'category_id': cid, 'category_name': cname}
            if tid not in by_tool:
                by_tool[tid] = {
                    'tool_id': tid,
                    'tool_name': s['tool_name'],
                    'tool_code': s['tool_code'],
                    'category_id': s.get('category_id'),
                    'category_name': cname,
                    'rate': s.get('rate', 0.0),
                    'serials': [],
                    'in_store_count': 0,
                }
            by_tool[tid]['serials'].append({
                'serial_id': s['serial_id'],
                'serial_number': s['serial_number'],
                'label': s['label'],
                'condition': s['condition'],
            })
            by_tool[tid]['in_store_count'] += 1

        return jsonify({
            'tools': sorted(by_tool.values(), key=lambda t: (t['tool_name'].lower(), t['tool_code'])),
            'categories': sorted(categories_map.values(), key=lambda c: c['category_name'].lower()),
            'total_serials': len(serials),
        })

    @app.route('/hdc/api/tool-rental/serials/out-of-store')
    @login_required
    def hdc_api_serials_out_of_store():
        """Get all serials currently OUT OF STORE (at a site or customer) for
        the Transfer Tools data-driven picker.

        Optional query params:
            category_id: Filter by ToolCategory ID
            tool_id: Filter by Tool ID
            rental_id: Filter by active Rental ID
            holder: Filter by current location / holder name
        """
        category_id = request.args.get('category_id', type=int)
        tool_id = request.args.get('tool_id', type=int)
        rental_id = request.args.get('rental_id', type=int)
        holder = (request.args.get('holder') or '').strip() or None
        serials = get_serials_out_of_store_summary(
            category_id=category_id, tool_id=tool_id, rental_id=rental_id, holder=holder
        )
        by_tool = {}
        for s in serials:
            tid = s['tool_id']
            cname = s.get('category_name') or s['tool_name']
            if tid not in by_tool:
                by_tool[tid] = {
                    'tool_id': tid,
                    'tool_name': s['tool_name'],
                    'tool_code': s['tool_code'],
                    'category_id': s.get('category_id'),
                    'category_name': cname,
                    'rate': s.get('rate', 0.0),
                    'serials': [],
                    'out_count': 0,
                }
            by_tool[tid]['serials'].append({
                'serial_id': s['serial_id'],
                'serial_number': s['serial_number'],
                'holder': s['holder'],
                'rental_id': s['rental_id'],
                'rental_item_id': s['rental_item_id'],
                'rental_code': s['rental_code'],
                'condition': s['condition'],
            })
            by_tool[tid]['out_count'] += 1

        return jsonify({
            'tools': sorted(by_tool.values(), key=lambda t: (t['tool_name'].lower(), t['tool_code'])),
            'total_serials': len(serials),
        })

    @app.route('/hdc/api/tool-rental/serials/<int:serial_id>/status')
    @_money_write_required()
    @login_required
    def hdc_api_serial_status(serial_id):
        """Get detailed status of a single serial-numbered piece.

        Used by the tool-status dialog when clicking on a serial in the picker.
        """
        status = get_serial_status(serial_id)
        if not status:
            return jsonify({'error': 'Serial not found'}), 404

        return jsonify({
            'serial_id': status['serial'].id,
            'serial_number': status['serial'].serial_number,
            'tool_id': status['serial'].tool_id,
            'tool_name': status['tool'].name if status['tool'] else '-',
            'tool_code': status['tool'].tool_code if status['tool'] else status['serial'].serial_number,
            'status': status['status'],
            'status_label': status['status_label'],
            'is_in_store': status['is_in_store'],
            'condition': status['condition'],
            'notes': status['notes'],
            'current_location': status['serial'].current_location_label,
            'current_rental_code': status['current_rental'].rental_code if status['current_rental'] else None,
            'current_rental_id': status['current_rental'].id if status['current_rental'] else None,
            'movements': [{
                'id': m.id,
                'type': m.movement_type,
                'from_label': m.from_location_label,
                'to_label': m.to_location_label,
                'notes': m.notes,
                'timestamp': m.timestamp.isoformat() if m.timestamp else None,
            } for m in status['movements']],
        })

    @app.route('/hdc/api/tool-rental/serials/<int:serial_id>/rename', methods=['POST'])
    @login_required
    @_money_write_required(api=True)
    def hdc_api_serial_rename(serial_id):
        """Rename or update an individual tool serial marking (e.g. 'Shovel No 5')."""
        new_sn = (request.form.get('serial_number') or '').strip()
        condition = (request.form.get('condition') or '').strip() or None
        notes = request.form.get('notes')
        ok, msg, s_obj = rename_tool_serial(
            serial_id=serial_id,
            new_serial_number=new_sn,
            condition=condition,
            notes=notes,
            updated_by=getattr(current_user, 'id', None),
            commit=True,
        )
        if not ok:
            return jsonify({'success': False, 'message': msg}), 400
        return jsonify({
            'success': True,
            'message': msg,
            'serial_id': s_obj.id,
            'serial_number': s_obj.serial_number,
            'condition': s_obj.condition,
            'notes': s_obj.notes,
        })

    @app.route('/hdc/api/tool-rental/serials/tool/<int:tool_id>/available')
    @login_required
    def hdc_api_serials_for_tool(tool_id):
        """Get available (in-store) serials for a specific tool.

        Used when a user selects a tool in the rental form to show its available serials.
        """
        tool = Tool.query.get_or_404(tool_id)
        serials = get_serials_by_tool_for_rental(tool_id)

        return jsonify({
            'tool_id': tool.id,
            'tool_name': tool.name,
            'tool_code': tool.tool_code,
            'category_id': tool.category_id,
            'category_name': tool.category.name if tool.category else tool.name,
            'total_qty': float(tool.total_quantity or 0),
            'available_serials': len(serials),
            'serials': [{
                'serial_id': s.id,
                'serial_number': s.serial_number,
                'label': s.serial_label,
                'condition': s.condition,
                'status': s.status,
                'status_label': s.status_label,
            } for s in serials],
        })

    @app.route('/hdc/api/tool-rental/serials/create', methods=['POST'])
    @login_required
    @_money_write_required(api=True)
    def hdc_api_serials_create():
        """Create serial-numbered pieces for a tool."""
        tool_id = request.form.get('tool_id', type=int)
        qty = request.form.get('qty', type=float)
        start_no = request.form.get('start_no', type=int)
        serial_numbers_raw = (request.form.get('serial_numbers') or '').strip()
        created_by = getattr(current_user, 'id', None)

        if not tool_id:
            return jsonify({'success': False, 'message': 'Tool ID required'}), 400

        serial_numbers = parse_custom_serial_list(serial_numbers_raw) if serial_numbers_raw else None
        if (qty is None or qty <= 0) and serial_numbers:
            qty = float(len(serial_numbers))
        if qty is None or qty <= 0:
            return jsonify({'success': False, 'message': 'Quantity must be > 0'}), 400

        success, message, serial_ids = create_tool_serials(
            tool_id, qty, serial_numbers=serial_numbers, start_no=start_no,
            created_by=created_by, commit=True
        )

        if not success:
            return jsonify({'success': False, 'message': message}), 400

        # Markings are the physical truth: if the store now has more marked
        # pieces than the books own, record the difference as a stock-in so
        # ``owned == purchased - scrapped`` stays true.
        added, purchase = reconcile_tool_serial_stock(
            tool_id, created_by=created_by, commit=True, source='Serial API')

        return jsonify({
            'success': True,
            'message': message if added <= 0 else (
                f'{message} {added:g} piece(s) reconciled into stock as '
                f'{purchase.purchase_code}.'),
            'serial_ids': serial_ids,
            'tool_id': tool_id,
            'reconciled_qty': added,
            'reconciled_purchase_code': purchase.purchase_code if purchase else None,
        })

    @app.route('/hdc/api/tool-rental/tools/<int:tool_id>/summary')
    @login_required
    def hdc_api_tool_summary(tool_id):
        """Get summary of a tool including full serial breakdown (in store vs out at site/customer)."""
        tool = Tool.query.get_or_404(tool_id)
        serials = tool.active_serials

        serial_data = []
        for s in serials:
            rental = s.current_rental
            serial_data.append({
                'serial_id': s.id,
                'serial_number': s.serial_number,
                'status': s.status,
                'status_label': s.status_label,
                'is_in_store': s.is_in_store,
                'condition': s.condition,
                'notes': s.notes or '',
                'current_location': s.current_location_label or ('Warehouse / Store' if s.is_in_store else (rental.current_location_label if rental else 'Out of Store')),
                'current_rental_id': s.current_rental_id,
                'current_rental_code': rental.rental_code if rental else None,
            })

        return jsonify({
            'tool_id': tool.id,
            'tool_name': tool.name,
            'tool_code': tool.tool_code,
            'category_name': tool.category.name if tool.category else tool.name,
            'owned': float(tool.total_quantity or 0),
            'in_store': float(tool.available_qty),
            'rented': float(tool.rented_out_qty),
            'utilization': round(float(tool.utilization_pct), 1),
            'serials': serial_data,
            'serial_count': len(serials),
        })

    @app.route('/hdc/api/tool-rental/serials/inventory-summary')
    @login_required
    def hdc_api_serials_inventory_summary():
        """Get serial summary for tools (for inventory page)."""
        tool_id = request.args.get('tool_id', type=int)
        summary = get_all_tool_serials_summary(tool_id=tool_id)
        return jsonify([
            {
                'tool_id': s['tool_id'],
                'tool_name': s['tool_name'],
                'tool_code': s['tool_code'],
                'total_serials': s['total_serials'],
                'in_store': s['in_store'],
                'rented': s['rented'],
                'maintenance': s['maintenance'],
                'damaged': s['damaged'],
                'lost': s['lost'],
                'serials': [
                    {
                        'serial_id': sr.id,
                        'serial_number': sr.serial_number,
                        'is_in_store': sr.is_in_store,
                        'status': sr.status,
                        'status_label': sr.status_label,
                        'condition': sr.condition,
                        'location': sr.current_location_label or ('Warehouse / Store' if sr.is_in_store else 'Out of Store'),
                        'rental_id': sr.current_rental_id,
                        'rental_code': sr.current_rental.rental_code if sr.current_rental else None,
                    }
                    for sr in s['serials']
                ],
            }
            for s in summary
        ])
