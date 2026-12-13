"""Tool stock: inventory, edit, photos, purchase, scrap, categories, serials."""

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

# The former single module exposed these service functions as module
# attributes, and callers/test tooling patch them there
# (``hdc.routes.tool_rental.record_tool_purchase = ...``).  Resolving through
# the package at call time means such a patch is honoured here instead of
# being shadowed by this module's own imported binding.  Behaviour is
# otherwise identical: the same function object is called.
def _pkg(name, default=None):
    """Resolve a name on the tool_rental package at call time.

    The former single module exposed these service functions as attributes and
    callers patch them there (``hdc.routes.tool_rental.record_tool_purchase``).
    Looking the attribute up on every call means such a patch is honoured here,
    while importing inside the function keeps the package import acyclic.
    """
    from hdc.routes import tool_rental as _package
    return getattr(_package, name, default)


def register(app):
    _do_tool_purchase = _shared._do_tool_purchase
    _do_tool_scrap = _shared._do_tool_scrap
    _rental_form_access_allowed = _shared._rental_form_access_allowed

    @app.route('/hdc/tool-rental/inventory', methods=['GET','POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_inventory():
        if request.method == 'POST':
            action = (request.form.get('action') or 'add').strip()

            # ---- new category (standalone) ----
            if action == 'add_category':
                name = (request.form.get('category_name') or '').strip()
                if not name:
                    flash('Category name required.', 'danger')
                    return redirect(url_for('hdc_tool_rental_inventory'))
                before = ToolCategory.query.filter(
                    func.lower(ToolCategory.name) == name.lower()).first()
                cat = _ensure_tool_category(name)
                db.session.commit()
                if before:
                    flash(f'Category "{cat.name}" already exists — selected for you.', 'info')
                else:
                    flash(f'Category "{cat.name}" created. Now add a tool to it.', 'success')
                # keep the user in the flow: land back on the add-tool form with
                # the new category already chosen
                return redirect(url_for('hdc_tool_rental_inventory',
                                        new_category=cat.id, focus='tool'))

            # ---- new tool (optionally with its opening purchase) ----
            if action in ('add_tool', 'add', ''):
                name = (request.form.get('name') or '').strip()
                if not name:
                    flash('Tool name required.', 'danger')
                    return redirect(url_for('hdc_tool_rental_inventory'))

                category_id = request.form.get('category_id', type=int)
                new_category = (request.form.get('new_category') or '').strip()
                if not category_id and new_category:
                    cat = _ensure_tool_category(new_category)
                    category_id = cat.id if cat else None

                code = (request.form.get('tool_code') or '').strip().upper() or _next_tool_code()
                typed_code = code
                code_was_taken = False
                if Tool.query.filter_by(tool_code=code).first():
                    code_was_taken = True
                    code = _next_tool_code()
                total_qty = max(0.0, _flt(request.form.get('total_quantity')))
                purchase_cost = max(0.0, _flt(request.form.get('purchase_cost')))
                rate = max(0.0, _flt(request.form.get('rental_rate_per_day')))
                unit = (request.form.get('unit') or 'pcs').strip() or 'pcs'
                condition = (request.form.get('condition') or 'good').strip()
                description = (request.form.get('description') or '').strip()

                tool = Tool(
                    tool_code=code,
                    name=name,
                    category_id=category_id,
                    description=description,
                    unit=unit,
                    total_quantity=0.0,
                    purchase_cost=purchase_cost,
                    rental_rate_per_day=rate,
                    condition=condition,
                    status='active',
                    is_void=False
                )
                db.session.add(tool)
                db.session.flush()

                image = request.files.get('tool_image')
                photo_file = None
                if image and image.filename:
                    # One shared writer for every photo path (create, replace,
                    # the photo dialog): see hdc/services/tool_photos.py.
                    photo_ok, photo_message = save_tool_photo(tool, image, app=app)
                    if not photo_ok:
                        db.session.rollback()
                        flash(photo_message, 'danger')
                        return redirect(url_for('hdc_tool_rental_inventory'))
                    photo_file = tool_photo_path(tool, app)

                # opening stock is a real purchase: it keeps "why do we own 8?"
                # answerable from the stock register instead of a magic number
                serial_start_no = request.form.get('serial_start_no', type=int)
                custom_serials = (request.form.get('custom_serials') or '').strip() or None
                if custom_serials and total_qty <= 0:
                    total_qty = float(len(parse_custom_serial_list(custom_serials)))

                purchase = None
                if total_qty > 0:
                    ok_pur, msg_pur, purchase = _pkg('record_tool_purchase')(
                        tool_id=tool.id,
                        qty=total_qty,
                        unit_cost=purchase_cost,
                        supplier=(request.form.get('supplier') or '').strip(),
                        purchase_date=(request.form.get('purchase_date') or '').strip() or None,
                        reference=(request.form.get('purchase_reference') or '').strip(),
                        notes=(request.form.get('purchase_notes') or '').strip() or 'Opening stock',
                        is_opening_stock=True,
                        created_by=current_user.id if hasattr(current_user, 'id') else None,
                        commit=False,
                        serial_numbers=custom_serials,
                        start_no=serial_start_no,
                    )
                    if not ok_pur:
                        db.session.rollback()
                        # The tool row is gone, so its picture must go too: a
                        # rolled-back id can be reused by the next tool.
                        discard_tool_photo(photo_file)
                        flash(msg_pur or 'Could not record opening stock.', 'danger')
                        return redirect(url_for('hdc_tool_rental_inventory'))

                db.session.commit()
                if code_was_taken:
                    flash(f'The tool code "{typed_code}" was already taken — this tool was '
                          f'saved as {code}.', 'warning')
                if purchase is not None:
                    serial_list = tool.active_serials
                    serial_hint = ''
                    if serial_list:
                        if len(serial_list) <= 4:
                            serial_hint = f" [{', '.join(s.serial_number for s in serial_list)}]"
                        else:
                            serial_hint = f" [{serial_list[0].serial_number} .. {serial_list[-1].serial_number}]"
                    flash(f'Tool {tool.name} ({code}) added with {total_qty:g} {unit} '
                          f'opening stock ({purchase.purchase_code}){serial_hint}.', 'success')
                    # The type has one picture; every piece gets its own on
                    # the position page, so say where that happens.
                    if serial_list:
                        flash(f'Add a photo for each of the {len(serial_list)} pieces '
                              f'(each marking carries its own picture) on the tool\'s '
                              f'position page.', 'info')
                else:
                    flash(f'Tool {tool.name} ({code}) added with 0 qty — '
                          f'use "Add Stock" when it arrives.', 'success')
                return redirect(url_for('hdc_tool_rental_inventory',
                                        focus='tool'))

            flash('Unknown inventory action.', 'warning')
            return redirect(url_for('hdc_tool_rental_inventory'))

        # ------------------------------ LIST ------------------------------
        q = (request.args.get('q') or '').strip()
        category_id = request.args.get('category_id', type=int)
        view = (request.args.get('view') or 'all').strip().lower()
        if view not in ('all', 'out', 'store', 'attention'):
            view = 'all'
        new_category_id = request.args.get('new_category', type=int)

        # One ledger, one set of numbers: the inventory page can never disagree
        # with the Tools dashboard about what is in store / out / on a site.
        # Keep the full live tool list alongside any filtered view so the
        # searchable list-style combo box and the Purchase / Scrap modals never
        # collapse to a single item when a search or filter is active.
        all_tools = inventory_rows()
        if q or category_id or view != 'all':
            tools = inventory_rows(term=q, category_id=category_id, view=view)
        else:
            tools = all_tools
        all_tool_models = [r['tool'] for r in all_tools]

        seen_search_opts = set()
        inventory_search_options = []
        for r in all_tools:
            label = f"{r['name']} ({r['code']})" if r.get('code') else str(r['name'])
            key = label.lower()
            if label and key not in seen_search_opts:
                seen_search_opts.add(key)
                inventory_search_options.append(label)
        holder_labels = sorted(
            {str(h['label']).strip()
             for r in all_tools
             for h in (r.get('holdings') or [])
             if str(h.get('label') or '').strip()},
            key=lambda s: s.lower(),
        )
        for h_label in holder_labels:
            key = h_label.lower()
            if key not in seen_search_opts:
                seen_search_opts.add(key)
                inventory_search_options.append(h_label)

        stock_stats = tool_stock_aggregates([int(r['tool_id']) for r in tools])
        categories = (ToolCategory.query
                      .order_by(ToolCategory.name.asc()).all())
        category_tool_counts = dict(
            (int(cid), int(cnt)) for cid, cnt in db.session.query(
                Tool.category_id, func.count(Tool.id)).group_by(Tool.category_id).all()
            if cid is not None)
        kpis = tool_kpis()

        # Serial summary for the inventory list.  Opening the page no longer
        # rebuilds markings: a GET must not write (it used to fire hundreds of
        # INSERTs on the first visit after a stock change).  Markings are kept by
        # the purchase / scrap / edit / rental write paths, and the Track by
        # Serial page has an explicit "Rebuild missing markings" action.
        serial_summary = get_all_tool_serials_summary()
        serial_lookup = {s['tool_id']: s for s in serial_summary}
        # How many of each tool's pieces carry their own picture — the row
        # shows "3/5 photographed" so the storekeeper knows what is still
        # missing.  One directory read answers it for the whole page.
        photo_names = stored_photo_names(app)
        piece_photos = {}
        for entry in serial_summary:
            piece_photos[int(entry['tool_id'])] = photo_progress(
                entry['serials'], names=photo_names)
        in_store_serials_by_tool = {}
        for s in ToolSerial.query.filter_by(is_in_store=True).all():
            if getattr(s, 'is_scrapped', False) or s.status == 'scrapped':
                continue
            in_store_serials_by_tool.setdefault(int(s.tool_id), []).append(s)
        for tid_k in in_store_serials_by_tool:
            in_store_serials_by_tool[tid_k].sort(key=lambda s: s.sort_key)

        return render_template('tool_rental/tool_inventory.html',
            tools=tools,
            all_tool_models=all_tool_models,
            all_tools_count=len(all_tools),
            inventory_search_options=inventory_search_options,
            stock_stats=stock_stats,
            categories=categories,
            category_tool_counts=category_tool_counts,
            kpis=kpis,
            q=q,
            selected_category=category_id,
            selected_view=view,
            new_category=new_category_id,
            scrap_reasons=TOOL_SCRAP_REASONS,
            known_suppliers=known_tool_suppliers(),
            today=_pkt_today().isoformat(),
            focus=(request.args.get('focus') or '').strip(),
            serial_lookup=serial_lookup,
            in_store_serials_by_tool=in_store_serials_by_tool,
            piece_photos=piece_photos,
            can_write_tools=_rental_form_access_allowed(),
        )

    @app.route('/hdc/tool-rental/inventory/<int:tool_id>/edit', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_tool_edit(tool_id):
        tool = Tool.query.get_or_404(tool_id)
        name = _posted_text('name', tool.name)
        code = _posted_text('tool_code', tool.tool_code).upper()
        if not name:
            flash('Tool name required.', 'danger')
            return redirect(url_for('hdc_tool_rental_inventory'))
        exists = Tool.query.filter(Tool.id!=tool.id, func.lower(Tool.tool_code)==code.lower()).first()
        if exists:
            flash('Another tool already uses this code.', 'danger')
            return redirect(url_for('hdc_tool_rental_inventory'))
        old_qty = float(tool.total_quantity or 0)
        new_qty = max(0.0, _flt(request.form.get('total_quantity'), old_qty))
        diff = new_qty - old_qty

        # ---- category: never lose it by accident ----
        # The edit form posts category_id, but a combo widget that has not
        # synced yet, a partial post or a scripted call can omit it.  Absent key
        # = keep what the tool has; an explicitly posted empty value = the
        # operator really did choose "No Category".
        category_id = tool.category_id
        if 'category_id' in request.form:
            raw_cat = str(request.form.get('category_id') or '').strip()
            if not raw_cat or raw_cat.lower() in ('none', 'null'):
                category_id = None
            else:
                try:
                    picked = int(raw_cat)
                except (TypeError, ValueError):
                    picked = 0
                if picked and db.session.get(ToolCategory, picked):
                    category_id = picked
                else:
                    flash('The selected category no longer exists — the current '
                          'category was kept.', 'warning')

        # ---- owned qty may never drop below what is physically out ----
        # Otherwise the books claim the store owns less than it has handed out
        # (available_qty goes negative and the ledger reports balanced=False).
        rented_out = float(tool.rented_out_qty or 0.0)
        serial_out = float(db.session.query(func.count(ToolSerial.id)).filter(
            ToolSerial.tool_id == tool.id,
            ToolSerial.is_in_store == False,  # noqa: E712
            ToolSerial.is_scrapped == False,  # noqa: E712
            ToolSerial.status != 'scrapped',
        ).scalar() or 0)
        floor_qty = max(rented_out, serial_out)
        if new_qty < floor_qty - 0.001:
            flash(f'Cannot set owned quantity to {new_qty:g}: {floor_qty:g} piece(s) of '
                  f'{tool.name} are still out (rented, on a site or in maintenance). '
                  f'Return or scrap them first.', 'danger')
            return redirect(url_for('hdc_tool_rental_inventory', q=tool.tool_code))

        tool.name = name
        tool.tool_code = code
        tool.category_id = category_id
        tool.unit = _posted_text('unit', tool.unit, 'pcs')
        tool.total_quantity = new_qty
        tool.purchase_cost = max(0.0, _flt(request.form.get('purchase_cost'), tool.purchase_cost))
        tool.rental_rate_per_day = max(0.0, _flt(request.form.get('rental_rate_per_day'), tool.rental_rate_per_day))
        tool.condition = _posted_text('condition', tool.condition, 'good')
        tool.status = _posted_text('status', tool.status, 'active')
        tool.description = _posted_text('description', tool.description)
        tool.updated_at = _pkt_now_naive()

        # A hand-typed qty is a stock adjustment, not a purchase or a scrap, so
        # it is logged as one and the dashboard can still reconcile.
        if abs(diff) > 0.001:
            create_movement_log(
                tool_id=tool.id,
                rental_id=None,
                movement_type='adjustment',
                from_label='Warehouse / Store',
                to_label='Warehouse / Store',
                qty=diff,
                notes=f'Stock adjusted from {old_qty} to {new_qty}'
            )
        ensure_tool_serials(tool=tool, created_by=getattr(current_user, 'id', None), commit=False)
        db.session.commit()
        flash(f'Tool {tool.name} updated.', 'success')
        return redirect(url_for('hdc_tool_rental_inventory', q=tool.tool_code))

    @app.route('/hdc/tool-rental/inventory/<int:tool_id>/photo', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_tool_photo(tool_id):
        """Save or remove the photo of one tool.

        The photo dialog lives on the inventory list, the tools dashboard and a
        tool's position page, so it posts back to whichever page opened it
        (``next``) — but only ever to a tools page (see
        :func:`_tool_photo_redirect_target`).  A tool saved without a photo can
        be given one here later; that was the gap the create form left.
        """
        tool = Tool.query.get_or_404(tool_id)
        action = (request.form.get('action') or 'upload').strip().lower()
        target = _tool_photo_redirect_target(request.form.get('next'))
        if action == 'remove':
            ok, message = remove_tool_photo(tool, app=app, commit=True)
        else:
            ok, message = save_tool_photo(tool, request.files.get('tool_image'),
                                          app=app, commit=True)
        flash(message, 'success' if ok else 'danger')
        return redirect(target)

    @app.route('/hdc/tool-rental/serial/<int:serial_id>/photo', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_serial_photo(serial_id):
        """Save or remove the photo of one *serial piece*.

        A tool type is a kind of thing; a serial piece is the actual shovel
        in the store.  Five shovels of the same type are five different
        objects on site, so each of them keeps its own picture: this route
        stores one file for one marking (``Shovel No 3``) and leaves the tool
        type's picture alone.

        Same rules as the tool-type photo route: the write gate is the same,
        the answer goes back to the page that opened the dialog (``next``) and
        only ever to a tools page (see :func:`_tool_photo_redirect_target`).
        """
        serial = ToolSerial.query.get_or_404(serial_id)
        action = (request.form.get('action') or 'upload').strip().lower()
        target = _tool_photo_redirect_target(request.form.get('next'))
        if action == 'remove':
            ok, message = remove_photo(serial, app=app, commit=True)
        else:
            ok, message = save_photo(serial, request.files.get('tool_image'),
                                     app=app, commit=True)
        flash(message, 'success' if ok else 'danger')
        return redirect(target)

    @app.route('/hdc/tool-rental/inventory/<int:tool_id>/delete', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_tool_delete(tool_id):
        tool = Tool.query.get_or_404(tool_id)
        reason = (request.form.get('void_reason') or request.form.get('reason') or '').strip()
        ok, message, _row = archive_tool(
            tool.id, reason=reason,
            actor_id=getattr(current_user, 'id', None), commit=True)
        flash(message, 'success' if ok else 'danger')
        return redirect(url_for('hdc_tool_rental_inventory', q=tool.tool_code))

    @app.route('/hdc/tool-rental/inventory/<int:tool_id>/restore', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_tool_restore(tool_id):
        """Bring an archived tool back: archiving is reversible on purpose.

        Without this an archived tool disappeared from inventory, serial
        tracking and the registers with no way back short of editing the
        database — while its purchases kept inflating the KPI strip.
        """
        tool = Tool.query.get_or_404(tool_id)
        ok, message, _row = restore_tool(
            tool.id, actor_id=getattr(current_user, 'id', None), commit=True)
        flash(message, 'success' if ok else 'danger')
        target = request.form.get('return_to') or 'reports'
        if target == 'inventory':
            return redirect(url_for('hdc_tool_rental_inventory', q=tool.tool_code))
        return redirect(url_for('hdc_tool_rental_reports'))

    @app.route('/hdc/tool-rental/inventory/purchase', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_purchase_create():
        row_modes = request.form.getlist('row_mode')
        tool_ids = request.form.getlist('tool_id')
        new_names = request.form.getlist('new_tool_name')
        new_codes = request.form.getlist('new_tool_code')
        new_cats = request.form.getlist('new_tool_category_id')
        new_units = request.form.getlist('new_tool_unit')
        new_rates = request.form.getlist('new_tool_rate')
        qtys = request.form.getlist('qty')
        unit_costs = request.form.getlist('unit_cost')
        serial_starts = request.form.getlist('serial_start_no')
        custom_serials_list = request.form.getlist('custom_serials')

        def _at(values, idx, default=''):
            return values[idx] if idx < len(values) else default

        n_rows = max(len(row_modes), len(tool_ids), len(new_names), len(qtys), 1)
        items = []
        for i in range(n_rows):
            mode = (_at(row_modes, i, '') or '').strip().lower()
            raw_tid = (_at(tool_ids, i, '') or '').strip()
            raw_new_name = (_at(new_names, i, '') or '').strip()
            raw_qty = (_at(qtys, i, '') or '').strip()
            raw_cost = (_at(unit_costs, i, '') or '').strip()
            raw_serials = (_at(custom_serials_list, i, '') or '').strip()
            raw_start = (_at(serial_starts, i, '') or '').strip()

            if not mode:
                mode = 'on_fly' if (raw_new_name and not raw_tid) else 'existing'

            # Ignore an untouched blank row when purchasing multiple items.
            if mode == 'on_fly':
                if not raw_new_name and not raw_qty and not raw_cost and not raw_serials:
                    continue
            else:
                if not raw_tid and not raw_qty and not raw_cost and not raw_serials:
                    continue

            items.append({
                'mode': mode,
                'tool_id': raw_tid or None,
                'new_tool_name': raw_new_name,
                'new_tool_code': (_at(new_codes, i, '') or '').strip(),
                'category_id': (_at(new_cats, i, '') or '').strip() or None,
                'unit': (_at(new_units, i, 'pcs') or 'pcs').strip(),
                'rental_rate_per_day': (_at(new_rates, i, '') or '').strip() or 0.0,
                'qty': raw_qty,
                'unit_cost': raw_cost if raw_cost != '' else None,
                'serial_numbers': raw_serials or None,
                'start_no': raw_start or None,
            })

        if not items:
            flash('Select the tool you purchased (or add a new tool on the fly) with a quantity.', 'danger')
            return redirect(url_for('hdc_tool_rental_inventory'))

        purchase_date_raw = (request.form.get('purchase_date') or '').strip() or None
        parsed_pdate = _parse_date(purchase_date_raw)
        if all(it['mode'] == 'existing' and str(it.get('tool_id') or '').isdigit() for it in items):
            all_dup = True
            for it in items:
                q_val = max(0.0, _flt(it.get('qty')))
                if q_val <= 0 and it.get('serial_numbers'):
                    q_val = float(len(parse_custom_serial_list(it['serial_numbers'])))
                if not (q_val > 0 and _has_recent_duplicate(
                        ToolPurchase, tool_id=int(it['tool_id']), qty=q_val,
                        purchase_date=parsed_pdate)):
                    all_dup = False
                    break
            if all_dup:
                flash('Duplicate purchase prevented (same tool + qty + date submitted twice).', 'warning')
                return redirect(url_for('hdc_tool_rental_inventory'))

        ok, msg, _purchases = _pkg('record_tool_purchase_batch')(
            items=items,
            supplier=(request.form.get('supplier') or '').strip(),
            purchase_date=purchase_date_raw,
            reference=(request.form.get('reference') or '').strip(),
            notes=(request.form.get('notes') or '').strip(),
            update_cost=(request.form.get('update_cost') == '1'),
            created_by=current_user.id if hasattr(current_user, 'id') else None,
            commit=True,
        )
        flash(msg or ('Purchase recorded.' if ok else 'Could not record purchase.'),
              'success' if ok else 'danger')
        return redirect(url_for('hdc_tool_rental_inventory'))

    @app.route('/hdc/tool-rental/inventory/<int:tool_id>/purchase', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_tool_purchase(tool_id):
        return _do_tool_purchase(tool_id)

    @app.route('/hdc/tool-rental/inventory/scrap', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_scrap_create():
        tool_id = request.form.get('tool_id', type=int)
        if not tool_id:
            flash('Select the tool you are scrapping.', 'danger')
            return redirect(url_for('hdc_tool_rental_inventory'))
        return _do_tool_scrap(tool_id)

    @app.route('/hdc/tool-rental/inventory/<int:tool_id>/scrap', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_tool_scrap(tool_id):
        return _do_tool_scrap(tool_id)

    @app.route('/hdc/tool-rental/category/<int:category_id>/edit', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_category_edit(category_id):
        cat = ToolCategory.query.get_or_404(category_id)
        name = (request.form.get('name') or '').strip()
        if not name:
            flash('Category name required.', 'danger')
            return redirect(url_for('hdc_tool_rental_inventory'))
        clash = ToolCategory.query.filter(func.lower(ToolCategory.name) == name.lower(),
                                          ToolCategory.id != cat.id).first()
        if clash:
            flash(f'Another category is already called "{name}".', 'danger')
            return redirect(url_for('hdc_tool_rental_inventory'))
        cat.name = name
        cat.description = (request.form.get('description') or cat.description or '').strip()
        db.session.commit()
        flash(f'Category renamed to "{cat.name}".', 'success')
        return redirect(url_for('hdc_tool_rental_inventory', category_id=cat.id))

    @app.route('/hdc/tool-rental/category/<int:category_id>/delete', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_category_delete(category_id):
        cat = ToolCategory.query.get_or_404(category_id)
        used = db.session.query(func.count(Tool.id)).filter(Tool.category_id == cat.id).scalar() or 0
        if int(used) > 0:
            flash(f'Cannot delete "{cat.name}": {int(used)} tool(s) still use it. '
                  f'Move them to another category first.', 'danger')
            return redirect(url_for('hdc_tool_rental_inventory'))
        name = cat.name
        db.session.delete(cat)
        db.session.commit()
        flash(f'Category "{name}" deleted.', 'success')
        return redirect(url_for('hdc_tool_rental_inventory'))

    @app.route('/hdc/tool-rental/serials/rebuild', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_serials_rebuild():
        """Create the serial markings a tool should have but does not.

        This used to happen on every inventory / new-rental / tracking / serial
        page view, which made a GET write hundreds of rows.  It is now an
        explicit action: legacy tools get their markings, and reading a page
        never changes the database.
        """
        before = int(db.session.query(func.count(ToolSerial.id)).scalar() or 0)
        ensure_all_tools_serials(
            created_by=getattr(current_user, 'id', None), commit=True)
        after = int(db.session.query(func.count(ToolSerial.id)).scalar() or 0)
        count = max(0, after - before)
        flash(f'Serial markings synchronized with the live issue book — {count} new marking(s) created; '
              'stale holder links were repaired where the issue book proved the correct location.',
              'success' if count else 'info')
        target = (request.form.get('return_to') or 'serials').strip()
        if target == 'inventory':
            return redirect(url_for('hdc_tool_rental_inventory'))
        if target == 'tool' and request.form.get('tool_id', type=int):
            return redirect(url_for('hdc_tool_rental_serials_create',
                                    tool_id=request.form.get('tool_id', type=int)))
        return redirect(url_for('hdc_tool_rental_serials'))

    @app.route('/hdc/tool-rental/inventory/<int:tool_id>/serials/create', methods=['GET', 'POST'])
    @login_required
    @_money_write_required()
    def hdc_tool_rental_serials_create(tool_id):
        """Create or manage serial-numbered pieces for a tool (e.g. 'Shovel No 5')."""
        tool = Tool.query.get_or_404(tool_id)

        if request.method == 'POST':
            action = (request.form.get('action') or 'create').strip()
            if action == 'rename':
                serial_id = request.form.get('serial_id', type=int)
                new_sn = (request.form.get('serial_number') or '').strip()
                condition = (request.form.get('condition') or '').strip() or None
                notes = request.form.get('notes')
                ok, msg, _ = rename_tool_serial(
                    serial_id=serial_id,
                    new_serial_number=new_sn,
                    condition=condition,
                    notes=notes,
                    updated_by=getattr(current_user, 'id', None),
                    commit=True,
                )
                flash(msg, 'success' if ok else 'danger')
                return redirect(url_for('hdc_tool_rental_serials_create', tool_id=tool_id))

            serial_numbers_raw = (request.form.get('serial_numbers') or '').strip()
            start_no = request.form.get('start_no', type=int)
            serial_numbers = parse_custom_serial_list(serial_numbers_raw) if serial_numbers_raw else None
            qty = max(0, _flt(request.form.get('qty'), 0))
            if qty <= 0 and serial_numbers:
                qty = float(len(serial_numbers))
            if qty <= 0:
                flash('Quantity must be greater than 0.', 'danger')
                return redirect(url_for('hdc_tool_rental_serials_create', tool_id=tool_id))

            success, message, serial_ids = create_tool_serials(
                tool_id=tool_id,
                qty=qty,
                serial_numbers=serial_numbers,
                start_no=start_no,
                created_by=getattr(current_user, 'id', None),
                commit=True,
            )

            if success:
                flash(message, 'success')
                added, purchase = reconcile_tool_serial_stock(
                    tool_id, created_by=getattr(current_user, 'id', None),
                    commit=True, source='Serial manager')
                if added > 0:
                    flash(f'{added:g} piece(s) had no stock behind them — owned quantity '
                          f'raised and recorded as {purchase.purchase_code} at book cost. '
                          f'Post a real purchase if you have the supplier bill.', 'warning')
            else:
                flash(message or 'Could not create serials.', 'danger')
            return redirect(url_for('hdc_tool_rental_serials_create', tool_id=tool_id))

        # GET: show the management page without writing anything
        serials = tool.active_serials
        piece_photos_done, piece_photos_total = photo_progress(serials, app=app)
        return render_template('tool_rental/tool_serials_create.html',
            tool=tool,
            serials=serials,
            existing_serials=len(serials),
            today=_pkt_today().isoformat(),
            piece_photos_done=piece_photos_done,
            piece_photos_total=piece_photos_total,
            can_write_tools=_rental_form_access_allowed(),
        )
