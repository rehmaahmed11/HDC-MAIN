"""Projects & stages — payments routes.

Split out of the former single-module ``register()`` (PRD workstream A1).
URL paths, endpoint names and function bodies are unchanged.
"""

"""HDC routes: Projects, stages, drawings, stage library, owner payments.

Moved verbatim from hdc_erp.py; each handler keeps its
original @app.route decorator and endpoint name.
"""

import os
from uuid import uuid4

from flask import abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from werkzeug.utils import secure_filename

from hdc.config import get_runtime_settings
from hdc.extensions import _money_only, _money_write_required, db
from hdc.models.accounts import Account, OwnerPayment
from hdc.models.cashflow import CashFlowParty
from hdc.models.materials import Material, SupplierSite
from hdc.models.projects import Project, Stage, StageDefinition, StageDrawing, StageRateHistory
from hdc.models.subcontract import Subcontractor
from hdc.models.workforce import TimeEntry, Worker
from hdc.services.accounts import _ACCOUNT_COMPANY_TYPES, _accounts_post_owner_receipt, _accounts_set_void_by_source
from hdc.services.aggregation import _apply_aggregated_project_costs, _apply_aggregated_stage_costs, _running_projects_receivable_rows
from hdc.services.lookups import _next_project_code
from hdc.services.parties import (
    known_client_party_names, link_project_to_party, party_by_name,
    party_for_project, party_name_key,
)
from hdc.services.permissions import may_access_path, permission_for, permission_landing_url
from hdc.services.record_permissions import record_allowed
from hdc.services.purchase import _site_supplier_supplied_rows
from hdc.services.receipts import _owner_payment_recent_entries, _receipt_company_profile
from hdc.services.reporting import _build_stage_event_ledger
from hdc.services.subcontract import _log_subcontract_event, assign_subcontractors_from_form, selected_subcontractor_ids
from hdc.services.timekeeping import _has_recent_duplicate
from hdc.utils.dates import _pkt_now_naive, _pkt_today
from hdc.utils.sqlite import begin_sqlite_write, incoming_foreign_key_reference
from hdc.utils.format import _activity_at_for, _amount_to_words, _flt, _is_pdf_upload, _parse_date

def _link_client_party(project, client_name, *, party_id=None, phone=None):
    """Ensure the project's client exists in Parties and link the exact row.

    ``party_id`` is the party the operator started from (Parties → New Project,
    or the party ledger).  It is honoured only while the submitted client name
    still describes the same person; a changed name is re-resolved, so a
    project can never end up pointing at somebody it is not for.

    Runs in a savepoint so a failure undoes only the party writes, never the
    project being saved; the failure is logged, not hidden.

    Returns ``(ok, party, created)``.  ``ok`` is False only when the Party side
    failed — the project itself is still saved and the operator is warned.
    """
    from flask import current_app
    from hdc.services.cashflow_register import ensure_party
    from hdc.services.party_categories import ensure_party_has_category

    name = (client_name or '').strip()
    party = db.session.get(CashFlowParty, int(party_id)) if party_id else None
    if party is not None and name and party_name_key(party.name) != party_name_key(name):
        party = None  # the client was changed on the form — resolve the new name
    if not name and party is not None:
        name = (party.name or '').strip()
        project.client = name[:100]
    if not name:
        project.client_party_id = None
        return True, None, False
    try:
        with db.session.begin_nested():
            created = False
            if party is None:
                party, created = ensure_party(
                    name,
                    party_type='client',
                    phone=(phone or project.client_phone or '').strip() or None,
                    note=f"Client / Owner of project {project.project_code} — {project.name}"[:300],
                )
            else:
                # Enrich, never overwrite: a hidden party is revived because a
                # new project is real activity, an untyped party becomes the
                # client it functionally is, and a missing category is filled
                # exactly like the project-first flow does.
                if phone and not (party.phone or '').strip():
                    party.phone = phone.strip()[:40]
                if not party.is_active:
                    party.is_active = True
                if (party.party_type or 'other').strip().lower() == 'other':
                    party.party_type = 'client'
                ensure_party_has_category(party)
            link_project_to_party(project, party)
        return True, party, created
    except Exception:
        current_app.logger.exception('Could not link client %r to Parties for project %s',
                                     client_name, project.project_code)
        return False, None, False


def register(app):
        @app.route('/hdc/projects/<int:pid>/owner_payment', methods=['POST'])
        @login_required
        @_money_write_required()
        def hdc_add_owner_payment(pid):
            prj = Project.query.get_or_404(pid)
            pay_date = _parse_date(request.form.get('date'))
            amount = _flt(request.form.get('amount'))
            received_to_account_id = request.form.get('received_to_account_id', type=int)
            if amount <= 0:
                flash('Payment amount must be greater than zero.', 'danger')
                return redirect(url_for('hdc_project_detail', pid=pid))
            recv_acc = None
            if received_to_account_id:
                recv_acc = Account.query.get(int(received_to_account_id))
            if (not recv_acc) or recv_acc.is_void or str(recv_acc.status or 'active').strip().lower() != 'active' \
               or str(recv_acc.type or '').strip().lower() not in _ACCOUNT_COMPANY_TYPES:
                flash('Select a valid active receiving account (company/cash/bank).', 'danger')
                return redirect(url_for('hdc_project_detail', pid=pid))
            remarks = (request.form.get('remarks','') or '').strip()
            if _has_recent_duplicate(
                OwnerPayment,
                project_id=pid,
                received_to_account_id=int(recv_acc.id),
                amount=amount,
                date=pay_date,
                remarks=remarks
            ):
                flash('Duplicate owner payment prevented (same values submitted too quickly).', 'warning')
                return redirect(url_for('hdc_project_detail', pid=pid))
            op_row = OwnerPayment(
                project_id=pid, amount=amount,
                date=pay_date,
                received_to_account_id=int(recv_acc.id),
                activity_at=_activity_at_for(pay_date),
                remarks=remarks)
            db.session.add(op_row)
            db.session.flush()
            ok_txn, msg_txn, _ = _accounts_post_owner_receipt(op_row, project=prj, commit=False)
            if not ok_txn:
                db.session.rollback()
                flash(msg_txn or 'Unable to post owner payment in unified accounts.', 'danger')
                return redirect(url_for('hdc_project_detail', pid=pid))
            db.session.commit()
            flash('Payment recorded.', 'success')
            return redirect(url_for('hdc_project_detail', pid=pid))

        @app.route('/hdc/projects/<int:pid>/owner_payment/<int:oid>/receipt')
        @login_required
        def hdc_owner_payment_receipt(pid, oid):
            op = OwnerPayment.query.get_or_404(oid)
            if int(op.project_id or 0) != int(pid):
                abort(404)
            prj = Project.query.get(op.project_id) if op.project_id else None
            receipt_id = f"RCPT-OP-{op.id:08d}"
            return render_template('accounts/transaction_receipt.html',
                company_profile=_receipt_company_profile(),
                receipt_id=receipt_id,
                created_at=(op.activity_at or op.created_at or _pkt_now_naive()),
                tx_type='Owner Payment Receipt',
                party_name=((prj.client if prj else '') or 'Client'),
                project_name=(prj.name if prj else '-'),
                stage_name='-',
                account_used=((op.received_to_account.name if op.received_to_account else 'Company Cash')),
                amount=float(op.amount or 0.0),
                amount_words=_amount_to_words(op.amount or 0.0),
                note=(op.remarks or ''),
                reference_id=f'owner_payment#{op.id}',
                recent_entries=_owner_payment_recent_entries(pid, exclude_id=op.id, limit=5),
                recent_entries_title='Last 5 Owner Payment Entries',
                back_url=url_for('hdc_project_detail', pid=pid),
                print_label='Print / Save PDF'
            )

        @app.route('/hdc/projects/<int:pid>/owner_payment/<int:oid>/delete', methods=['POST'])
        @login_required
        @_money_write_required()
        def hdc_delete_owner_payment(pid, oid):
            op = OwnerPayment.query.get_or_404(oid)
            if int(op.project_id or 0) != int(pid):
                flash('Payment does not belong to selected project.', 'danger')
                return redirect(url_for('hdc_project_detail', pid=pid))
            if op.is_void:
                flash('Payment is already voided.', 'info')
                return redirect(url_for('hdc_project_detail', pid=pid))
            op.is_void = True
            op.void_reason = (request.form.get('void_reason') or '').strip() or 'Voided by user'
            op.voided_at = _pkt_now_naive()
            _accounts_set_void_by_source('owner_payment', op.id, True)
            db.session.commit()
            flash('Payment voided.', 'warning')
            return redirect(url_for('hdc_project_detail', pid=pid))

        @app.route('/hdc/projects/<int:pid>/owner_payment/<int:oid>/restore', methods=['POST'])
        @login_required
        @_money_write_required()
        def hdc_restore_owner_payment(pid, oid):
            op = OwnerPayment.query.get_or_404(oid)
            if int(op.project_id or 0) != int(pid):
                flash('Payment does not belong to selected project.', 'danger')
                return redirect(url_for('hdc_project_detail', pid=pid))
            if not op.is_void:
                flash('Payment is already active.', 'info')
                return redirect(url_for('hdc_project_detail', pid=pid))
            op.is_void = False
            op.void_reason = None
            op.voided_at = None
            _accounts_set_void_by_source('owner_payment', op.id, False)
            db.session.commit()
            flash('Payment restored.', 'success')
            return redirect(url_for('hdc_project_detail', pid=pid))
