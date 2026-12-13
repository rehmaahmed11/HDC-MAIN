"""Projects & stages — drawings routes.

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
from .stages import drawing_return_url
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
        @app.route('/hdc/stage/<int:sid>/drawings/upload', methods=['POST'])
        @_money_write_required()
        @login_required
        def hdc_stage_drawings_upload(sid):
            s = Stage.query.get_or_404(sid)
            files = request.files.getlist('drawings')
            uploaded = 0
            for f in files:
                if not f or not (f.filename or '').strip():
                    continue
                if not _is_pdf_upload(f):
                    continue
                original = secure_filename(f.filename or 'drawing.pdf') or 'drawing.pdf'
                stored = f"{uuid4().hex}.pdf"
                path = os.path.join(get_runtime_settings().stage_drawings_dir, stored)
                f.save(path)
                db.session.add(StageDrawing(
                    stage_id=s.id,
                    original_name=original,
                    stored_name=stored
                ))
                uploaded += 1
            db.session.commit()
            if uploaded:
                flash(f'{uploaded} PDF drawing(s) uploaded.', 'success')
            else:
                flash('No valid PDF selected.', 'warning')
            return redirect(url_for('hdc_project_detail', pid=s.project_id))

        @app.route('/hdc/stage/drawing/<int:did>/view')
        @login_required
        def hdc_stage_drawing_view(did):
            d = StageDrawing.query.get_or_404(did)
            path = os.path.join(get_runtime_settings().stage_drawings_dir, d.stored_name or '')
            if not os.path.exists(path):
                flash('Drawing file not found on disk.', 'danger')
                return redirect(drawing_return_url(d))
            return send_file(path, mimetype='application/pdf', as_attachment=False, download_name=d.original_name)

        @app.route('/hdc/stage/drawing/<int:did>/delete', methods=['POST'])
        @_money_write_required()
        @login_required
        def hdc_stage_drawing_delete(did):
            d = StageDrawing.query.get_or_404(did)
            destination = drawing_return_url(d)
            path = os.path.join(get_runtime_settings().stage_drawings_dir, d.stored_name or '')
            db.session.delete(d)
            db.session.commit()
            try:
                if os.path.exists(path):
                    os.remove(path)
            except Exception as ex:
                current_app.logger.warning('Could not remove stage drawing file: %s', ex)
            flash('Drawing deleted.', 'success')
            return redirect(destination)

        @app.route('/hdc/stage/drawing/<int:did>/replace', methods=['POST'])
        @_money_write_required()
        @login_required
        def hdc_stage_drawing_replace(did):
            d = StageDrawing.query.get_or_404(did)
            destination = drawing_return_url(d)
            f = request.files.get('drawing_file')
            if not _is_pdf_upload(f):
                flash('Please upload a valid PDF file.', 'warning')
                return redirect(destination)
            old_path = os.path.join(get_runtime_settings().stage_drawings_dir, d.stored_name or '')
            new_original = secure_filename(f.filename or 'drawing.pdf') or 'drawing.pdf'
            new_stored = f"{uuid4().hex}.pdf"
            new_path = os.path.join(get_runtime_settings().stage_drawings_dir, new_stored)
            f.save(new_path)
            d.original_name = new_original
            d.stored_name = new_stored
            d.updated_at = _pkt_now_naive()
            db.session.commit()
            try:
                if os.path.exists(old_path):
                    os.remove(old_path)
            except Exception as ex:
                current_app.logger.warning('Could not remove replaced stage drawing file: %s', ex)
            flash('Drawing replaced successfully.', 'success')
            return redirect(destination)
