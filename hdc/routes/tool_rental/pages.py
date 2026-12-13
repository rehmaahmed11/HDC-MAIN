"""Top-level tool pages: dashboard, hub, glance, tracking, reports, serials."""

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
    _page_args = _shared._page_args
    _page_context = _shared._page_context
    _rental_form_access_allowed = _shared._rental_form_access_allowed

    @app.route('/hdc/tool-rental/dashboard')
    @login_required
    def hdc_tool_rental_dashboard():
        """The simple Tools answers: how many tools we own **item by item**,
        how many are in the store, how many are rented out, and how much rent
        customers have still not paid.

        Movement chains, per-location positions and audit warnings are not
        repeated here — they live on the Tracking / Rentals pages (see
        `hdc.services.tool_tracking.tool_item_summary`).
        """
        q = (request.args.get('q') or '').strip()
        category_id = request.args.get('category_id', type=int)
        summary = tool_item_summary(term=q or None, category_id=category_id)
        categories = ToolCategory.query.order_by(ToolCategory.name.asc()).all()

        return render_template('tool_rental/tool_dashboard.html',
            summary=summary,
            totals=summary['totals'],
            categories=categories,
            q=q,
            selected_category=category_id,
            today=_pkt_today().isoformat(),
            # The photo dialog is offered only to a writer; a reader still gets
            # the thumbnail and the full-size viewer.
            can_write_tools=_rental_form_access_allowed(),
        )

    @app.route('/hdc/tool-rental/tool/<int:tool_id>')
    @login_required
    def hdc_tool_rental_tool_position(tool_id):
        position = tool_position(tool_id)
        if not position:
            flash('Tool not found.', 'danger')
            return redirect(url_for('hdc_tool_rental_dashboard'))
        row = position['row']
        tool = row['tool']
        # Each serial piece can carry its own picture — the shovel on the rack,
        # not the idea of a shovel.  The count tells the storekeeper how many
        # pieces still have no picture.
        piece_photos_done, piece_photos_total = photo_progress(
            tool.active_serials, app=app)
        # Read-only: serial markings are maintained by the stock write paths.
        return render_template('tool_rental/tool_position.html',
            row=row,
            movements=position['movements'],
            serials=tool.active_serials,
            in_store_serials=tool.in_store_serials,
            out_serials=tool.out_serials,
            piece_photos_done=piece_photos_done,
            piece_photos_total=piece_photos_total,
            recon={
                'owned': row['owned_qty'], 'in_store': row['in_store_qty'],
                'own_project': row['own_project_qty'], 'customer': row['customer_qty'],
                'total_sent': row['own_project_qty'] + row['customer_qty'],
                'accounted': row['in_store_qty'] + row['out_qty'],
                'variance': row['variance'],
                'scope_limited': viewer_scope_limited(),
                'balanced': (not row['unaccounted']) and not viewer_scope_limited(),
            },
            purchases=tool_purchases(tool_id=tool.id, limit=100),
            scraps=tool_scraps(tool_id=tool.id, limit=100),
            scrap_reasons=TOOL_SCRAP_REASONS,
            known_suppliers=known_tool_suppliers(),
            loc_store=LOC_STORE, loc_own=LOC_OWN_PROJECT, loc_customer=LOC_CUSTOMER,
            warehouse_label=WAREHOUSE_LABEL,
            today=_pkt_today().isoformat(),
            # Decides whether the photo dialog offers "Change / remove photo"
            # or only the full-size viewer.
            can_write_tools=_rental_form_access_allowed(),
        )

    @app.route('/hdc/tool-rental')
    @login_required
    def hdc_tool_rental():
        # Old bookmarks/links that opened the create form on this page are
        # sent to the form's own page now.
        if (request.args.get('create') or '').strip() == '1':
            return redirect(url_for('hdc_tool_rental_new'))

        kpis = tool_kpis()
        # The hub is a simple list: search by code/customer and filter by
        # status.  Everything else (site, tool, payment, billing, dates) and
        # the admin reconciliation panel are deliberately not here.
        filters = {
            'status': (request.args.get('status') or '').strip() or None,
            'search_text': (request.args.get('q') or '').strip() or None,
        }
        # "Returned to store" and "Transferred to next holder" are both
        # status='returned' in the database; the hub tells them apart so the
        # record shows *how* the tools left.
        outcome = (request.args.get('outcome') or '').strip() or None
        filters['outcome'] = outcome
        all_rentals = search_rentals({k: v for k, v in filters.items() if k != 'outcome'})
        if outcome:
            all_rentals = rental_outcome_filter(all_rentals, outcome)
        # The hub listed every rental ever created on one page; with a few
        # hundred rentals that is a half-megabyte document.  Paginate it.
        page, per_page, pages = _page_args(len(all_rentals), default_per_page=50)
        start = (page - 1) * per_page
        rentals = all_rentals[start:start + per_page]
        return render_template('tool_rental/tool_rental.html',
            kpis=kpis,
            rentals=rentals,
            outcomes=rental_outcomes(rentals),
            filters=filters,
            # The hub is a summary + list, but it still has to offer the way in:
            # its subtitle points at the New Rental page, so without these
            # buttons the only route there was the sidebar.
            can_write_tools=_rental_form_access_allowed(),
            known_customers=known_tool_customers(),
            **_page_context(page=page, per_page=per_page, pages=pages,
                            total=len(all_rentals), endpoint='hdc_tool_rental',
                            query={k: v for k, v in filters.items() if v},
                            label='rentals'),
        )

    @app.route('/hdc/tool-rental/glance')
    @login_required
    def hdc_tool_rental_glance():
        """Named Glance view: tool + serial, in store or out, the site and
        customer it is with, the date it was sent, and every site and customer
        any piece was ever sent to (summarised below the piece table)."""
        q = (request.args.get('q') or '').strip() or None
        only = (request.args.get('only') or '').strip()
        data = tool_glance_rows(search=q)
        rows = data['rows']
        if only == 'in_store':
            rows = [r for r in rows if r['current_kind'] == 'store']
        elif only == 'out':
            rows = [r for r in rows if r['current_kind'] in ('site', 'customer')]
        elif only == 'site':
            rows = [r for r in rows if r['current_kind'] == 'site']
        elif only == 'customer':
            rows = [r for r in rows if r['current_kind'] == 'customer']
        page, per_page, pages = _page_args(len(rows), default_per_page=50)
        start = (page - 1) * per_page
        page_rows = rows[start:start + per_page]
        return render_template('tool_rental/tool_glance.html',
            rows=page_rows, destinations=data['destinations'], kpis=data['kpis'],
            search=q, only=only,
            **_page_context(page=page, per_page=per_page, pages=pages,
                            total=len(rows), endpoint='hdc_tool_rental_glance',
                            query={'q': q or '', 'only': only or ''},
                            label='pieces'),
        )

    @app.route('/hdc/tool-rental/tracking')
    @login_required
    def hdc_tool_rental_tracking():
        tool_id = request.args.get('tool_id', type=int)
        project_id = request.args.get('project_id', type=int)
        q = (request.args.get('q') or '').strip() or None
        tool_locations = global_tool_locations(
            search_tool_id=tool_id, search_project_id=project_id, search_text=q)
        locations = tracking_location_groups(tool_locations, project_id=project_id)
        projects = Project.query.order_by(Project.name.asc()).all()
        tools = Tool.query.filter(Tool.is_void==False).order_by(Tool.name.asc()).all()
        kpis = tool_kpis()
        return render_template('tool_rental/tool_tracking.html',
            locations=locations,
            projects=projects,
            project_options=_tool_project_combo_options(projects),
            tools=tools,
            tool_options=_tool_picker_options(tools),
            selected_tool=tool_id,
            selected_project=project_id,
            q=q,
            kpis=kpis
        )

    @app.route('/hdc/tool-rental/reports')
    @login_required
    def hdc_tool_rental_reports():
        filters = {
            'project_id': request.args.get('project_id', type=int),
            'tool_id': request.args.get('tool_id', type=int),
            'renter_type': (request.args.get('renter_type') or '').strip() or None,
            'status': (request.args.get('status') or '').strip() or None,
            'payment_status': (request.args.get('payment_status') or '').strip() or None,
            'billing_type': (request.args.get('billing_type') or '').strip() or None,
            'date_from': (request.args.get('date_from') or '').strip() or None,
            'date_to': (request.args.get('date_to') or '').strip() or None,
            'search_text': (request.args.get('q') or '').strip() or None,
        }
        for key in ('date_from', 'date_to'):
            raw = filters.get(key)
            if raw:
                try:
                    datetime.strptime(raw, '%Y-%m-%d')
                except ValueError:
                    flash(f'Ignored {key.replace("_", " ")} "{raw}": use YYYY-MM-DD.', 'warning')
                    filters[key] = None
        rentals = search_rentals(filters)
        total_rented = sum(float(r.total_rented_qty or 0) for r in rentals)
        total_returned = sum(float(r.total_returned_qty or 0) for r in rentals)
        total_pending_tools = sum(float(r.total_pending_tools or 0) for r in rentals)
        total_amount = sum(float(r.total_amount or 0) for r in rentals if r.billing_type!='no_charge')
        total_paid = sum(float(r.total_paid or 0) for r in rentals)
        total_pending_amount = sum(float(r.total_pending_amount or 0) for r in rentals)

        tool_breakdown = {}
        site_breakdown = {}
        report_rentals = []
        for r in rentals:
            if r.renter_type == 'internal':
                project_id = int(r.project_id or 0)
                key = ('site', project_id)
                if r.project:
                    label = r.project.name or f'Project #{project_id}'
                    client = (r.project.client or '').strip()
                else:
                    label = 'Internal — No Site' if not project_id else f'Project #{project_id}'
                    client = ''
                location_type = 'site'
            else:
                customer = (r.customer_name or 'External Customer').strip()
                key = ('customer', customer.casefold())
                label = customer
                client = ''
                location_type = 'customer'

            site = site_breakdown.setdefault(key, {
                'label': label,
                'client': client,
                'location_type': location_type,
                'rented': 0.0,
                'pending_tools': 0.0,
                'amount': 0.0,
                'paid': 0.0,
                'pending_amount': 0.0,
                'count': 0,
                'tool_map': {},
                'rentals': [],
            })
            rental_items = list(r.items)
            rental_detail = {
                'rental': r,
                'items': rental_items,
                'tool_count': len({int(item.tool_id) for item in rental_items}),
                'tracking_chain': list(r.tracking_chain),
            }
            report_rentals.append(rental_detail)
            site['rentals'].append(rental_detail)

            site['rented'] += float(r.total_rented_qty or 0)
            site['pending_tools'] += float(r.total_pending_tools or 0)
            site['amount'] += float(r.total_amount or 0) if r.billing_type != 'no_charge' else 0
            site['paid'] += float(r.total_paid or 0)
            site['pending_amount'] += float(r.total_pending_amount or 0)
            site['count'] += 1

            for item in rental_detail['items']:
                tid = int(item.tool_id)
                tool_row = tool_breakdown.setdefault(tid, {
                    'tool': item.tool, 'rented': 0.0, 'returned': 0.0,
                    'pending': 0.0, 'amount': 0.0,
                })
                tool_row['rented'] += float(item.qty_rented or 0)
                tool_row['returned'] += float(item.qty_returned or 0)
                tool_row['pending'] += float(item.qty_pending or 0)
                tool_row['amount'] += float(item.amount or 0)

                site_tool = site['tool_map'].setdefault(tid, {
                    'tool': item.tool, 'rented': 0.0, 'returned': 0.0,
                    'pending': 0.0, 'amount': 0.0, 'rental_ids': set(),
                })
                site_tool['rented'] += float(item.qty_rented or 0)
                site_tool['returned'] += float(item.qty_returned or 0)
                site_tool['pending'] += float(item.qty_pending or 0)
                site_tool['amount'] += float(item.amount or 0)
                site_tool['rental_ids'].add(int(r.id))

        for site in site_breakdown.values():
            site['tools'] = list(site.pop('tool_map').values())
            for row in site['tools']:
                row['rental_count'] = len(row.pop('rental_ids'))
            site['tools'].sort(
                key=lambda row: ((getattr(row['tool'], 'name', '') or '').casefold(),
                                 (getattr(row['tool'], 'tool_code', '') or '').casefold()),
            )
            site['tool_count'] = len(site['tools'])

        projects = Project.query.order_by(Project.name.asc()).all()
        tools = Tool.query.filter(Tool.is_void==False).order_by(Tool.name.asc()).all()
        kpis = tool_kpis()
        receiving_accounts = get_receiving_accounts()

        # ---- stock life-cycle registers: what we bought, what we scrapped ----
        date_from = date_to = None
        for key in ('date_from', 'date_to'):
            raw = filters.get(key)
            if not raw:
                continue
            try:
                parsed = datetime.strptime(raw, '%Y-%m-%d').date()
            except ValueError:
                flash(f'Ignored {key.replace("_", " ")} "{raw}": use YYYY-MM-DD.', 'warning')
                continue
            if key == 'date_from':
                date_from = parsed
            else:
                date_to = parsed
        # Archived tools leave the live registers and the KPI strip together, so
        # the two always tie.  Their history is still reachable here: tick
        # "include archived" to fold it back into the registers, and the archived
        # list below carries a Restore action.
        include_archived = (request.args.get('include_archived') or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
        purchases = tool_purchases(tool_id=filters.get('tool_id'), date_from=date_from,
                                   date_to=date_to, search_text=filters.get('search_text'),
                                   include_archived=include_archived)
        scraps = tool_scraps(tool_id=filters.get('tool_id'), date_from=date_from,
                             date_to=date_to, search_text=filters.get('search_text'),
                             include_archived=include_archived)
        archived_tools = archived_tool_rows(term=filters.get('search_text'))
        toggle_args = {k: v for k, v in request.args.items()
                       if k != 'include_archived' and v not in (None, '')}
        hide_archived_url = url_for('hdc_tool_rental_reports', **toggle_args)
        show_archived_url = url_for('hdc_tool_rental_reports',
                                    include_archived='1', **toggle_args)
        purchase_totals = {
            'qty': sum(float(p.qty or 0) for p in purchases),
            'value': sum(float(p.total_cost or 0) for p in purchases),
            'count': len(purchases),
        }
        scrap_totals = {
            'qty': sum(float(s.qty or 0) for s in scraps),
            'value': sum(float(s.value_written_off or 0) for s in scraps),
            'count': len(scraps),
        }

        return render_template('tool_rental/tool_reports.html',
            rentals=rentals,
            report_rentals=report_rentals,
            filters=filters,
            total_rented=total_rented,
            total_returned=total_returned,
            total_pending_tools=total_pending_tools,
            total_amount=total_amount,
            total_paid=total_paid,
            total_pending_amount=total_pending_amount,
            tool_breakdown=tool_breakdown,
            site_breakdown=site_breakdown,
            purchases=purchases,
            scraps=scraps,
            purchase_totals=purchase_totals,
            scrap_totals=scrap_totals,
            include_archived=include_archived,
            archived_tools=archived_tools,
            hide_archived_url=hide_archived_url,
            show_archived_url=show_archived_url,
            can_write_tools=_rental_form_access_allowed(),
            projects=projects,
            project_options=_tool_project_combo_options(projects),
            tools=tools,
            tool_options=_tool_picker_options(tools),
            known_customers=known_tool_customers(),
            receiving_accounts=receiving_accounts,
            kpis=kpis
        )

    @app.route('/hdc/tool-rental/serials')
    @login_required
    def hdc_tool_rental_serials():
        """Dedicated serial-level tracking: one row per serial-numbered piece.

        This is the complement to the type-level Tracking and Reports pages:
        those group by tool type and quantity, this lists *which exact piece*
        (e.g. ``Vibrator No 3``) is where and the full movement chain that got
        it there.  It leaves the existing rows untouched and simply reads the
        same serial markings the inventory and rental pages maintain.
        """
        tool_id = request.args.get('tool_id', type=int)
        q = (request.args.get('q') or '').strip() or None
        status = (request.args.get('status') or '').strip() or None

        only = (request.args.get('only') or '').strip()
        page_data = serial_tracking_page(
            search=q, status=status, tool_id=tool_id, only=only or None,
            page=request.args.get('page', type=int) or 1,
            per_page=request.args.get('per_page', type=int) or SERIALS_PER_PAGE)
        rows = page_data['rows']
        kpis = page_data['kpis']
        tools = Tool.query.filter(Tool.is_void == False).order_by(Tool.name.asc()).all()  # noqa: E712
        status_options = [(st, dict(
            in_store='In Store', rented='Rented Out', transferred='Transferred',
            returned='Returned', maintenance='In Maintenance', damaged='Damaged',
            lost='Lost', scrapped='Scrapped').get(st, st)) for st in SERIAL_STATUSES]
        return render_template('tool_rental/tool_serial_tracking.html',
            serials=rows, kpis=kpis,
            search=q, status=status, selected_tool=tool_id,
            only=(request.args.get('only') or '').strip(),
            can_write_tools=_rental_form_access_allowed(),
            **_page_context(page=page_data['page'], per_page=page_data['per_page'],
                            pages=page_data['pages'], total=page_data['total'],
                            endpoint='hdc_tool_rental_serials',
                            query={'q': q or '', 'status': status or '',
                                   'tool_id': tool_id or '', 'only': only},
                            label='serial-marked pieces'),
            tools=tools, tool_options=_tool_picker_options(tools),
            status_options=status_options,
        )
