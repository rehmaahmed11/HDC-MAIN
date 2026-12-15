"""Projects & stages — projects routes.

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
        @app.route('/hdc/projects')
        @login_required
        def hdc_projects():
            from sqlalchemy import case
            page = max(1, request.args.get('page', type=int) or 1)
            per_page = 25
            status_norm = func.lower(func.trim(func.coalesce(Project.status, 'active')))
            status_rank = case(
                (status_norm.in_(('active', 'running')), 0),
                (status_norm.in_(('stopped', 'on hold', 'hold', 'paused')), 1),
                (status_norm == 'completed', 2),
                else_=1,
            )
            q = Project.query.order_by(status_rank.asc(), Project.created_at.desc(), Project.id.desc())
            pg_total_items = q.count()
            pg_total_pages = max(1, (pg_total_items + per_page - 1) // per_page)
            page = min(page, pg_total_pages)
            projects = q.offset((page - 1) * per_page).limit(per_page).all()
            if permission_for(current_user, 'project_financials') is not False:
                _apply_aggregated_project_costs(projects)
            # Client → Party ledger links for this page: direct link first, then
            # the case-insensitive name match legacy projects use.
            client_party_links = {}
            try:
                linked_ids = {int(p.client_party_id) for p in projects
                              if p.client_party_id}
                if linked_ids:
                    for p in projects:
                        if p.client_party_id:
                            client_party_links[int(p.id)] = int(p.client_party_id)
                name_keys = {}
                for p in projects:
                    if p.client_party_id:
                        continue
                    key = party_name_key(p.client or '')
                    if key:
                        name_keys.setdefault(key, []).append(int(p.id))
                if name_keys:
                    rows = (CashFlowParty.query
                            .filter(func.lower(func.trim(CashFlowParty.name)).in_(list(name_keys)))
                            .order_by(CashFlowParty.is_active.desc(), CashFlowParty.id.asc())
                            .all())
                    by_key = {}
                    for row in rows:
                        key = party_name_key(row.name)
                        if key and key not in by_key:
                            by_key[key] = int(row.id)
                    for key, ids in name_keys.items():
                        if key in by_key:
                            for project_id in ids:
                                client_party_links[project_id] = by_key[key]
            except Exception:
                client_party_links = {}
            return render_template('projects/projects.html',
                                   projects=projects,
                                   client_party_links=client_party_links,
                                   pg_page=page,
                                   pg_total_pages=pg_total_pages,
                                   pg_total_items=pg_total_items,
                                   pg_per_page=per_page,
                                   pg_endpoint='hdc_projects',
                                   pg_url_kwargs={},
                                   pg_query={},
                                   pg_label='projects')

        @app.route('/hdc/projects/<int:pid>/status', methods=['POST'])
        @login_required
        def hdc_project_set_status(pid):
            def _write_allowed():
                return (
                    permission_for(current_user, 'project_detail', 'write') is not False
                    and record_allowed(current_user, 'hdc_project', pid, 'write')
                )
            if not _write_allowed():
                abort(403)
            project = Project.query.get_or_404(pid)
            raw = (request.form.get('status') or '').strip().lower()
            canonical = {'active': 'Active', 'running': 'Active', 'stopped': 'Stopped', 'completed': 'Completed'}.get(raw)
            if not canonical:
                flash('Invalid project status.', 'danger')
                return redirect(url_for('hdc_projects'))
            project.status = canonical
            from hdc.services.audit import log_action
            log_action(current_user, 'update', f'{current_user.username.title()} set project {project.name} status to {canonical}', 'project', project.id)
            db.session.commit()
            flash(f'{project.name} marked {canonical}.', 'success')
            return redirect(url_for('hdc_projects'))

        @app.route('/hdc/projects/export.xlsx')
        @login_required
        def hdc_projects_export_xlsx():
            from flask import send_file
            from hdc.services.export_reports import build_projects_xlsx
            projects = Project.query.order_by(Project.created_at.desc(), Project.id.desc()).all()
            inc_fin = permission_for(current_user, 'project_financials') is not False
            if inc_fin:
                _apply_aggregated_project_costs(projects)
            buf = build_projects_xlsx(projects, include_financials=inc_fin)
            return send_file(buf, as_attachment=True, download_name='all_projects.xlsx',
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        @app.route('/hdc/projects/print')
        @login_required
        def hdc_projects_print():
            projects = Project.query.order_by(Project.created_at.desc(), Project.id.desc()).all()
            inc_fin = permission_for(current_user, 'project_financials') is not False
            if inc_fin:
                _apply_aggregated_project_costs(projects)
            return render_template('projects/projects_print.html', projects=projects, include_financials=inc_fin)

        @app.route('/hdc/stage/<int:sid>/ledger/export.xlsx')
        @login_required
        def hdc_stage_ledger_export_xlsx(sid):
            from flask import send_file
            from hdc.services.export_reports import build_stage_ledger_xlsx, get_stage_ledger_chronological
            stage = Stage.query.get_or_404(sid)
            items = get_stage_ledger_chronological(stage.id)
            buf = build_stage_ledger_xlsx(stage, items)
            return send_file(buf, as_attachment=True, download_name=f'stage_{stage.id}_ledger.xlsx',
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        @app.route('/hdc/stage/<int:sid>/ledger/print')
        @login_required
        def hdc_stage_ledger_print(sid):
            from hdc.services.export_reports import get_stage_ledger_chronological
            stage = Stage.query.get_or_404(sid)
            items = get_stage_ledger_chronological(stage.id)
            return render_template('projects/stage_ledger_print.html', stage=stage, items=items)

        @app.route('/hdc/projects/add', methods=['GET', 'POST'])
        @_money_write_required()
        @login_required
        def hdc_add_project():
            if request.method == 'POST':
                code = (request.form.get('project_code','') or '').strip().upper()
                if not code or Project.query.filter_by(project_code=code).first():
                    code = _next_project_code()
                # The party the operator started from (Parties → New Project).
                # A blank client name is filled from it, so the form can be opened
                # with the party already chosen.
                posted_party_id = request.form.get('party_id', type=int)
                party_start = (db.session.get(CashFlowParty, int(posted_party_id))
                               if posted_party_id else None)
                client_name = (request.form.get('client','') or '').strip()
                if not client_name and party_start is not None:
                    client_name = (party_start.name or '').strip()
                client_phone = (request.form.get('client_phone','') or '').strip()
                if not client_phone and party_start is not None:
                    client_phone = (party_start.phone or '').strip()
                name = (request.form.get('name','') or '').strip()
                if not name:
                    name = " ".join(x for x in [
                        client_name,
                        (request.form.get('location','') or '').strip()
                    ] if x) or code
                total_sqft = _flt(request.form.get('total_sqft'))
                owner_rate = _flt(request.form.get('owner_rate'))
                owner_lump = _flt(request.form.get('lump_sum'))
                # Contract type is inferred on add form (field removed).
                if owner_lump > 0 and owner_rate > 0 and total_sqft > 0:
                    inferred_contract_type = 'mixed'
                elif owner_lump > 0 and not (owner_rate > 0 and total_sqft > 0):
                    inferred_contract_type = 'lump_sum'
                else:
                    inferred_contract_type = 'sqft'
                p = Project(
                    project_code=code,
                    name=name,
                    client=client_name,
                    client_phone=client_phone,
                    location=request.form.get('location','').strip(),
                    total_constructed_sqft=total_sqft,
                    owner_rate_per_sqft=owner_rate,
                    owner_lump_sum=owner_lump,
                    contract_type=inferred_contract_type,
                    start_date=_parse_date(request.form.get('start_date')),
                    status=request.form.get('status','active'),
                    planned_start=_parse_date(request.form.get('start_date')),
                    planned_end=_parse_date(request.form.get('planned_end')) if request.form.get('planned_end') else None)
                db.session.add(p)
                db.session.flush()
                # ── Integrate with Parties: link the client's exact party row ────
                linked, client_party, party_created = (
                    _link_client_party(p, client_name, party_id=posted_party_id, phone=client_phone)
                    if (client_name or posted_party_id) else (True, None, False))
                db.session.commit()
                if client_name and linked and client_party is not None:
                    how = ('created in Parties' if party_created
                           else f'linked to the existing Party ledger ({client_party.name})')
                    flash(f'Project "{p.name}" added. Client "{client_name}" {how}.', 'success')
                elif client_name and linked:
                    flash(f'Project "{p.name}" added. Client "{client_name}" linked to Parties.', 'success')
                elif client_name:
                    flash(f'Project "{p.name}" added, but client "{client_name}" could not be linked to '
                          f'Parties. Check the server log and re-save the project.', 'warning')
                else:
                    flash(f'Project "{p.name}" added.', 'success')
                return redirect(url_for('hdc_project_detail', pid=p.id))
            client_options = known_client_party_names()
            initial_client = (request.args.get('client') or '').strip()
            # Party-first creation: /hdc/projects/add?party_id=<id> (the Parties
            # directory and ledger both link here) or ?client=<name>.
            initial_party = None
            party_id = request.args.get('party_id', type=int)
            if party_id:
                initial_party = db.session.get(CashFlowParty, int(party_id))
            if initial_party is None and initial_client:
                initial_party = party_by_name(initial_client)
            initial_phone = ''
            if initial_party is not None:
                initial_client = (initial_party.name or '').strip()
                initial_phone = (initial_party.phone or '').strip() or ''
            return render_template('projects/add_project.html', today=_pkt_today().isoformat(),
                                   client_options=client_options,
                                   initial_client=initial_client,
                                   initial_party=initial_party,
                                   initial_party_id=(initial_party.id if initial_party is not None else ''),
                                   initial_phone=initial_phone)

        @app.route('/hdc/projects/<int:pid>')
        @login_required
        def hdc_project_detail(pid):
            p        = Project.query.get_or_404(pid)
            workers  = Worker.query.filter_by(active_status=True).all() if permission_for(current_user, 'timekeeping') is not False else []
            stages   = Stage.query.filter_by(project_id=pid).order_by(Stage.id).all() if permission_for(current_user, 'stages') is not False else []
            _apply_aggregated_stage_costs(stages)
            if permission_for(current_user, 'project_financials') is not False:
                _apply_aggregated_project_costs([p])
            stage_defs = (StageDefinition.query
                          .filter_by(project_id=pid, active_status=True)
                          .order_by(StageDefinition.default_order, StageDefinition.id)
                          .all())
            materials  = Material.query.filter_by(is_active=True).all()
            subcontractor_pool = (Subcontractor.query.order_by(Subcontractor.name.asc(), Subcontractor.id.asc()).all()
                                  if permission_for(current_user, 'subcontractors') is not False else [])
            recent_time_entries = (TimeEntry.query
                                   .filter(TimeEntry.project_id == pid, TimeEntry.is_void == False)
                                   .order_by(TimeEntry.check_in.desc(), TimeEntry.id.desc())
                                   .limit(10)
                                   .all()) if (permission_for(current_user, 'timekeeping') is not False or permission_for(current_user, 'timekeeping_records') is not False) else []
            sqft_stages = [s for s in stages if (str(s.contract_basis or '').strip().lower() == 'per sq ft') and float(s.qty_sqft or 0.0) > 0]
            if sqft_stages:
                project_total_sqft = float(sum(float(s.qty_sqft or 0.0) for s in sqft_stages))
                owner_sqft_charges = float(sum((float(s.effective_rate or 0.0) * float(s.qty_sqft or 0.0)) for s in sqft_stages))
            else:
                project_total_sqft = float(p.total_constructed_sqft or 0.0)
                owner_sqft_charges = project_total_sqft * float(p.owner_rate_per_sqft or 0.0)
            owner_sqft_rate = (owner_sqft_charges / project_total_sqft) if project_total_sqft > 0 else 0.0
            sqft_metrics_valid = bool(project_total_sqft > 0 and owner_sqft_rate > 0)
            cost_per_sqft = (float(p.total_cost or 0.0) / project_total_sqft) if project_total_sqft > 0 else 0.0
            profit_per_sqft = ((owner_sqft_charges - float(p.total_cost or 0.0)) / project_total_sqft) if project_total_sqft > 0 else 0.0
            owner_payments = (OwnerPayment.query
                              .filter_by(project_id=pid, is_void=False)
                              .order_by(OwnerPayment.date.desc(), OwnerPayment.id.desc())
                              .all()) if permission_for(current_user, 'project_receipts') is not False else []
            owner_payments_voided = (OwnerPayment.query
                                     .filter_by(project_id=pid, is_void=True)
                                     .order_by(OwnerPayment.voided_at.desc(), OwnerPayment.id.desc())
                                     .all()) if permission_for(current_user, 'project_receipts') is not False else []
            receiving_accounts = (Account.query
                                  .filter(
                                      Account.is_void == False,
                                      func.lower(func.coalesce(Account.status, 'active')) == 'active',
                                      func.lower(func.coalesce(Account.type, '')).in_(_ACCOUNT_COMPANY_TYPES)
                                  )
                                  .order_by(Account.name.asc(), Account.id.asc())
                                  .all()) if permission_for(current_user, 'project_receipts', 'write') is not False else []
            project_receivable_rows = _running_projects_receivable_rows() if permission_for(current_user, 'project_receipts') is not False else []
            # ── Resolve linked party for this project's client ─────────────────
            # Direct link first (party-first creation / the sync backfill), then
            # the case-insensitive name match used by legacy projects.
            client_party = None
            client_party_id = None
            client_statement = None
            try:
                from hdc.services.parties import party_ledger as _party_ledger
                client_party = party_for_project(p)
                if client_party:
                    client_party_id = int(client_party.id)
                    try:
                        client_statement = _party_ledger(client_party, include_void=False)
                    except Exception:
                        client_statement = None
            except Exception:
                client_party = None
                client_statement = None

            # Site ⇄ supplier tracking, read the other way round: the Purchase
            # section knows which suppliers this project drew material from, and
            # which are only assigned to it so far.
            site_supplier_rows = _site_supplier_supplied_rows(project_id=p.id)
            site_assigned_suppliers = []
            try:
                for link in SupplierSite.query.filter(SupplierSite.project_id == p.id).all():
                    supplier = link.supplier
                    if not supplier or supplier.is_void:
                        continue
                    site_assigned_suppliers.append({
                        'id': supplier.id,
                        'name': supplier.name,
                        'phone': supplier.phone or '',
                        'note': link.note or '',
                        'supplied': any(int(r['supplier_id']) == int(supplier.id) for r in site_supplier_rows),
                    })
            except Exception:
                site_assigned_suppliers = []
            site_assigned_suppliers.sort(key=lambda r: r['name'].lower())
            return render_template('projects/project_detail.html',
                p=p, workers=workers, stages=stages,
                site_supplier_rows=site_supplier_rows,
                site_assigned_suppliers=site_assigned_suppliers,
                stage_defs=stage_defs, materials=materials,
                subcontractor_pool=subcontractor_pool,
                receiving_accounts=receiving_accounts,
                project_receivable_rows=project_receivable_rows,
                owner_payments=owner_payments,
                owner_payments_voided=owner_payments_voided,
                recent_time_entries=recent_time_entries,
                project_total_sqft=project_total_sqft,
                owner_sqft_charges=owner_sqft_charges,
                owner_sqft_rate=owner_sqft_rate,
                sqft_metrics_valid=sqft_metrics_valid,
                cost_per_sqft=cost_per_sqft,
                profit_per_sqft=profit_per_sqft,
                show_cost_split=(request.args.get('show_cost_split') == '1'),
                today=_pkt_today().isoformat(),
                client_party=client_party,
                client_party_id=client_party_id,
                client_statement=client_statement)

        @app.route('/hdc/projects/<int:pid>/edit', methods=['GET', 'POST'])
        @_money_write_required()
        @login_required
        def hdc_edit_project(pid):
            p = Project.query.get_or_404(pid)
            if request.method == 'POST':
                financial_fields = {'total_sqft', 'owner_rate', 'lump_sum', 'contract_type'}
                if financial_fields.intersection(request.form) and permission_for(current_user, 'project_financials', 'write') is False:
                    abort(403)
                old_client = (p.client or '').strip()
                # The client decides whose ledger the project's money lands in, so
                # changing it needs the same write right as the contract figures.
                if ('client' in request.form
                        and request.form.get('client', '').strip() != old_client
                        and permission_for(current_user, 'project_financials', 'write') is False):
                    abort(403)
                for field in ('name', 'client', 'client_phone', 'location', 'status'):
                    if field in request.form:
                        setattr(p, field, request.form.get(field, '').strip())
                if permission_for(current_user, 'project_financials', 'write') is not False:
                    for field, column in (('total_sqft', 'total_constructed_sqft'),
                                          ('owner_rate', 'owner_rate_per_sqft'), ('lump_sum', 'owner_lump_sum')):
                        if field in request.form:
                            setattr(p, column, _flt(request.form.get(field)))
                    if 'contract_type' in request.form:
                        p.contract_type = request.form['contract_type']
                if 'planned_end' in request.form:
                    p.planned_end = _parse_date(request.form.get('planned_end')) if request.form.get('planned_end') else None
                # ── Keep Parties in sync when the client changes ─────────────
                new_client = (p.client or '').strip()
                linked = True
                refiled = 0
                name_changed = new_client.lower() != old_client.lower()
                if new_client:
                    # Re-resolve when the name changed, or when a legacy project
                    # has no direct party link yet — the first edit backfills it.
                    if name_changed or p.client_party_id is None:
                        linked, _party, _created = _link_client_party(
                            p, new_client,
                            # A changed name must resolve to the new owner, never
                            # to the party the project previously pointed at.
                            party_id=(None if name_changed else p.client_party_id),
                            phone=(p.client_phone or '').strip() or None)
                    if linked and name_changed and old_client:
                        from hdc.services.parties import rename_owner_client
                        refiled = rename_owner_client(p, old_client, new_client)
                else:
                    p.client_party_id = None
                db.session.commit()
                if linked:
                    note = f' {refiled} ledger row(s) moved to the new client name.' if refiled else ''
                    flash(f'Project updated.{note}', 'success')
                else:
                    flash(f'Project updated, but client "{new_client}" could not be linked to Parties. '
                          f'Check the server log and re-save the project.', 'warning')
                return redirect(url_for('hdc_project_detail', pid=pid))
            client_options = known_client_party_names()
            return render_template('projects/edit_project.html', p=p, client_options=client_options,
                                   client_party=party_for_project(p))

        @app.route('/hdc/api/project_stages/<int:pid>')
        @login_required
        def hdc_api_project_stages(pid):
            stages = Stage.query.filter_by(project_id=pid).order_by(Stage.id).all()
            return jsonify([{'id': s.id, 'name': s.name} for s in stages])

        @app.route('/hdc/purchase-v2/suppliers/<int:supplier_id>/export.xlsx')
        @login_required
        def hdc_purchase_v2_supplier_export_xlsx(supplier_id):
            from flask import send_file
            from hdc.models import Supplier
            from hdc.services.export_reports import build_supplier_ledger_xlsx, get_supplier_ledger_chronological
            supplier = Supplier.query.get_or_404(supplier_id)
            items = get_supplier_ledger_chronological(supplier.id)
            buf = build_supplier_ledger_xlsx(supplier, items)
            return send_file(buf, as_attachment=True, download_name=f'supplier_{supplier.id}_ledger.xlsx',
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        @app.route('/hdc/purchase-v2/suppliers/<int:supplier_id>/print')
        @login_required
        def hdc_purchase_v2_supplier_print(supplier_id):
            from hdc.models import Supplier
            from hdc.services.export_reports import get_supplier_ledger_chronological
            supplier = Supplier.query.get_or_404(supplier_id)
            items = get_supplier_ledger_chronological(supplier.id)
            return render_template('purchase/supplier_ledger_print.html', supplier=supplier, items=items)

        @app.route('/hdc/subcontractors/<int:sid>/ledger/export.xlsx')
        @login_required
        def hdc_subcontractor_ledger_export_xlsx(sid):
            from flask import send_file
            from hdc.models import Subcontractor
            from hdc.services.export_reports import build_subcontractor_ledger_xlsx, get_subcontractor_ledger_chronological
            sub = Subcontractor.query.get_or_404(sid)
            items = get_subcontractor_ledger_chronological(sub.id)
            buf = build_subcontractor_ledger_xlsx(sub, items)
            return send_file(buf, as_attachment=True, download_name=f'subcontractor_{sub.id}_ledger.xlsx',
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        @app.route('/hdc/subcontractors/<int:sid>/ledger/print')
        @login_required
        def hdc_subcontractor_ledger_print(sid):
            from hdc.models import Subcontractor
            from hdc.services.export_reports import get_subcontractor_ledger_chronological
            sub = Subcontractor.query.get_or_404(sid)
            items = get_subcontractor_ledger_chronological(sub.id)
            return render_template('subcontractors/subcontractor_ledger_print.html', sub=sub, items=items)

        @app.route('/hdc/workers/<int:wid>/ledger/export.xlsx')
        @login_required
        def hdc_worker_ledger_export_xlsx(wid):
            from flask import send_file
            from hdc.models import Worker
            from hdc.services.export_reports import build_worker_ledger_xlsx, get_worker_ledger_chronological
            w = Worker.query.get_or_404(wid)
            items = get_worker_ledger_chronological(w.id)
            buf = build_worker_ledger_xlsx(w, items)
            return send_file(buf, as_attachment=True, download_name=f'worker_{w.id}_ledger.xlsx',
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        @app.route('/hdc/workers/<int:wid>/ledger/print')
        @login_required
        def hdc_worker_ledger_print(wid):
            from hdc.models import Worker
            from hdc.services.export_reports import get_worker_ledger_chronological
            w = Worker.query.get_or_404(wid)
            items = get_worker_ledger_chronological(w.id)
            return render_template('workers/worker_ledger_print.html', w=w, items=items)

        @app.route('/hdc/subcontractors/<int:sid>/edit', methods=['POST'])
        @_money_write_required()
        def hdc_subcontractor_edit(sid):
            from hdc.models import Subcontractor
            from hdc.services.audit import log_action
            sub = Subcontractor.query.get_or_404(sid)
            name = (request.form.get('name') or '').strip()
            if not name:
                flash('Subcontractor name is required.', 'danger')
                return redirect(url_for('hdc_subcontractors'))
            sub.name = name
            sub.phone = (request.form.get('phone') or '').strip()
            sub.work_type = (request.form.get('work_type') or '').strip()
            log_action(current_user, 'update', f'{current_user.username.title()} updated subcontractor #{sub.id}: {sub.name}', 'subcontractor', sub.id)
            db.session.commit()
            flash(f'Subcontractor "{sub.name}" updated.', 'success')
            return redirect(url_for('hdc_subcontractors'))

        @app.route('/hdc/subcontractors/<int:sid>/toggle', methods=['POST'])
        @_money_write_required()
        def hdc_subcontractor_toggle(sid):
            from hdc.models import Subcontractor
            from hdc.services.audit import log_action
            sub = Subcontractor.query.get_or_404(sid)
            sub.active_status = not bool(sub.active_status if sub.active_status is not None else True)
            log_action(current_user, 'update', f'{current_user.username.title()} {"activated" if sub.active_status else "suspended"} subcontractor #{sub.id}: {sub.name}', 'subcontractor', sub.id)
            db.session.commit()
            flash(f'Subcontractor "{sub.name}" {"activated" if sub.active_status else "suspended"}.', 'success')
            return redirect(url_for('hdc_subcontractors'))

        @app.route('/hdc/parties/<int:party_id>/export.xlsx')
        @login_required
        def hdc_party_ledger_export_xlsx(party_id):
            from flask import send_file
            from hdc.models import CashFlowParty
            from hdc.services.export_reports import build_party_ledger_xlsx, get_party_ledger_chronological
            party = CashFlowParty.query.get_or_404(party_id)
            items = get_party_ledger_chronological(party.id)
            buf = build_party_ledger_xlsx(party, items)
            return send_file(buf, as_attachment=True, download_name=f'party_{party.id}_ledger.xlsx',
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        @app.route('/hdc/parties/<int:party_id>/print')
        @login_required
        def hdc_party_ledger_print(party_id):
            from hdc.models import CashFlowParty
            from hdc.services.export_reports import get_party_ledger_chronological
            party = CashFlowParty.query.get_or_404(party_id)
            items = get_party_ledger_chronological(party.id)
            return render_template('parties/party_ledger_print.html', party=party, items=items)
