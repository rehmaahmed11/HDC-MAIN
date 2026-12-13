"""Projects & stages — stages routes.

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
        @app.route('/hdc/projects/<int:pid>/stage/add', methods=['GET', 'POST'])
        @_money_write_required()
        @login_required
        def hdc_add_stage(pid):
            p    = Project.query.get_or_404(pid)
            defs = (StageDefinition.query
                    .filter_by(project_id=pid, active_status=True)
                    .order_by(StageDefinition.default_order, StageDefinition.id)
                    .all())
            if request.method == 'POST':
                def_id = request.form.get('definition_id', type=int) or None
                name   = request.form.get('name','').strip()
                if def_id and not name:
                    sd   = StageDefinition.query.filter_by(id=def_id, project_id=pid).first()
                    name = sd.name if sd else name
                basis  = request.form.get('contract_basis','')
                rate   = _flt(request.form.get('rate_per_sqft'))
                disc   = _flt(request.form.get('discount_per_sqft'))
                qty    = _flt(request.form.get('qty_sqft'))
                lump   = _flt(request.form.get('lump_sum_value'))
                est_cost = _flt(request.form.get('estimated_cost'))
                progress = _flt(request.form.get('progress'))
                start_d  = _parse_date(request.form.get('start_date')) if request.form.get('start_date') else None
                end_d    = _parse_date(request.form.get('end_date')) if request.form.get('end_date') else None
                if not basis and (rate > 0 or qty > 0):
                    basis = 'Per Sq Ft'
                s = Stage(
                    project_id=pid, definition_id=def_id, name=name,
                    status=request.form.get('status','Active'),
                    estimated_cost=est_cost, progress=progress,
                    start_date=start_d, end_date=end_d,
                    contract_basis=basis, rate_per_sqft=rate,
                    discount_per_sqft=disc, qty_sqft=qty, lump_sum_value=lump,
                    original_contract_basis=basis, original_rate_per_sqft=rate,
                    original_discount_per_sqft=disc, original_qty_sqft=qty,
                    original_lump_sum_value=lump)
                db.session.add(s); db.session.flush()
                subs_ok = _stage_form_assign_subs(s)
                db.session.commit()
                flash(f'Stage "{s.name}" added.', 'success')
                if not subs_ok:
                    flash('Subcontractors were not assigned because of the error above — add them from the stage\'s Subcontractors panel.', 'warning')
                    return redirect(url_for('hdc_project_detail', pid=pid) + f'#stage-subs-{s.id}')
                return redirect(url_for('hdc_project_detail', pid=pid))
            # For add form, no allocation yet
            return render_template('projects/stage_form.html', p=p, stage=None, defs=defs, mode='add',
                                   subcontractor_pool=_stage_form_subcontractor_pool(), form={},
                                   sqft_summary={'total': 0, 'allocated': 0, 'remaining': None, 'has_cap': False})

        @app.route('/hdc/stage/<int:sid>/edit', methods=['GET', 'POST'])
        @_money_write_required()
        @login_required
        def hdc_edit_stage(sid):
            s = Stage.query.get_or_404(sid)
            p = s.project
            if request.method == 'POST':
                new_basis = request.form.get('contract_basis','')
                new_rate  = _flt(request.form.get('rate_per_sqft'))
                new_disc  = _flt(request.form.get('discount_per_sqft'))
                new_qty   = _flt(request.form.get('qty_sqft'))
                new_lump  = _flt(request.form.get('lump_sum_value'))
                # Validate sqft reduction against already allocated
                if new_qty and new_qty > 0:
                    try:
                        allocated = float(s.subcontracted_sqft or 0.0)
                    except Exception:
                        allocated = 0.0
                    if allocated > 0 and new_qty < allocated - 1e-6:
                        flash(f'Cannot reduce stage sqft to {new_qty:,.0f} because {allocated:,.0f} sqft is already allocated to subcontractors. Remove or reduce subcontractor sqft first.', 'danger')
                        return redirect(url_for('hdc_edit_stage', sid=s.id))
                changed   = (new_basis != s.contract_basis or new_rate != s.rate_per_sqft or
                             new_disc != s.discount_per_sqft or new_qty != s.qty_sqft or new_lump != s.lump_sum_value)
                if changed:
                    db.session.add(StageRateHistory(
                        stage_id=s.id,
                        old_contract_basis=s.contract_basis, new_contract_basis=new_basis,
                        old_rate_per_sqft=s.rate_per_sqft, new_rate_per_sqft=new_rate,
                        old_discount_per_sqft=s.discount_per_sqft, new_discount_per_sqft=new_disc,
                        old_qty_sqft=s.qty_sqft, new_qty_sqft=new_qty,
                        old_lump_sum_value=s.lump_sum_value, new_lump_sum_value=new_lump,
                        reason=request.form.get('reason','')))
                s.name           = request.form.get('name','').strip() or s.name
                s.status         = request.form.get('status', s.status)
                s.estimated_cost = _flt(request.form.get('estimated_cost'))
                s.progress       = _flt(request.form.get('progress'))
                s.start_date     = _parse_date(request.form.get('start_date')) if request.form.get('start_date') else None
                s.end_date       = _parse_date(request.form.get('end_date')) if request.form.get('end_date') else None
                s.contract_basis = new_basis; s.rate_per_sqft = new_rate
                s.discount_per_sqft = new_disc; s.qty_sqft = new_qty; s.lump_sum_value = new_lump
                subs_ok = _stage_form_assign_subs(s)  # invalid terms change nothing
                db.session.commit()
                flash('Stage updated.', 'success')
                if not subs_ok:
                    flash('New subcontractors were not assigned because of the error above.', 'warning')
                    return redirect(url_for('hdc_edit_stage', sid=s.id))
                return redirect(url_for('hdc_project_detail', pid=p.id))
            # Provide sqft summary for edit form
            try:
                sqft_summary = s.sqft_allocation_summary
            except Exception:
                sqft_summary = {'total': float(s.qty_sqft or 0), 'allocated': 0, 'remaining': None, 'has_cap': False}
            return render_template('projects/stage_form.html', p=p, stage=s, defs=[], mode='edit',
                                   subcontractor_pool=_stage_form_subcontractor_pool(), form={},
                                   sqft_summary=sqft_summary)

        @app.route('/hdc/stage/<int:sid>/delete', methods=['POST'])
        @_money_write_required()
        @login_required
        def hdc_delete_stage(sid):
            begin_sqlite_write(db.session.connection())
            s = Stage.query.get_or_404(sid)
            pid = s.project_id
            dependency = incoming_foreign_key_reference(db.session.connection(), 'hdc_stage', sid)
            if dependency:
                db.session.rollback()
                flash('Stage has linked history and cannot be deleted. Keep the stage to preserve its records.', 'warning')
                return redirect(url_for('hdc_project_detail', pid=pid))
            db.session.delete(s); db.session.commit()
            flash('Stage deleted.', 'success')
            return redirect(url_for('hdc_project_detail', pid=pid))

        @app.route('/hdc/stage/<int:sid>/status', methods=['POST'])
        @login_required
        @_money_write_required()
        def hdc_stage_status(sid):
            s = Stage.query.get_or_404(sid)
            old_status = (s.status or '').strip().lower()
            s.status = request.form.get('status', s.status)
            new_status = (s.status or '').strip().lower()
            auto_note = ''
            auto_sub = (request.form.get('auto_sub_complete') or '').strip() == '1'
            if new_status in ('completed', 'complete') and s.assigned_subcontractors and not auto_sub:
                sub_chk = next((sub for sub in s.assigned_subcontractors
                                if float(sub.effective_progress_percentage or 0) < 100), None)
                if sub_chk and float(sub_chk.effective_progress_percentage or 0.0) < 100.0:
                    db.session.rollback()
                    flash(f'Cannot complete stage "{s.name}" because subcontractor "{sub_chk.name}" is at {float(sub_chk.effective_progress_percentage or 0.0):.2f}%. Update Sub Completion % to 100 or use force complete action.', 'danger')
                    return redirect(url_for('hdc_project_detail', pid=s.project_id))
            if auto_sub and new_status in ('completed', 'complete') and s.assigned_subcontractors:
                for sub in s.assigned_subcontractors:
                    old_pct = float(sub.work_done_percentage or 0.0)
                    if old_pct < 100.0:
                        sub.work_done_percentage = 100.0
                        _log_subcontract_event(
                            sub=sub,
                            event_type='progress',
                            from_value=f'{old_pct:.2f}%',
                            to_value='100.00%',
                            notes=f'Auto-updated on stage completion ({s.name})',
                            project_id=s.project_id,
                            stage_id=s.id
                        )
                        auto_note = f' Subcontractor progress auto-set to 100% ({sub.name}).'
            for member in s.assigned_subcontractors if old_status != new_status else []:
                _log_subcontract_event(
                    sub=member,
                    event_type='status',
                    from_value=old_status or '-',
                    to_value=new_status or '-',
                    notes=f'Stage status changed: {s.name}',
                    project_id=s.project_id,
                    stage_id=s.id
                )
            db.session.commit()
            flash(f'Stage marked {s.status}.{auto_note}', 'success')
            return redirect(url_for('hdc_project_detail', pid=s.project_id))

        @app.route('/hdc/stage/<int:sid>/sub-progress', methods=['POST'])
        @login_required
        @_money_write_required()
        def hdc_stage_sub_progress(sid):
            s = Stage.query.get_or_404(sid)
            members = s.assigned_subcontractors
            sub_id = request.form.get('subcontractor_id', type=int)
            sub = next((member for member in members if member.id == sub_id), None)
            if not sub_id and len(members) == 1:
                sub = members[0]  # Legacy single-subcontractor forms remain valid.
            if not sub:
                flash('No subcontractor assigned to this stage.', 'warning')
                return redirect(url_for('hdc_project_detail', pid=s.project_id))
            pct = _flt(request.form.get('work_done_percentage'))
            pct = max(0.0, min(100.0, float(pct or 0.0)))
            old_pct = float(sub.work_done_percentage or 0.0)
            sub.work_done_percentage = pct
            _log_subcontract_event(
                sub=sub,
                event_type='progress',
                from_value=f'{old_pct:.2f}%',
                to_value=f'{pct:.2f}%',
                notes=f'Stage-level completion update ({s.name})',
                project_id=s.project_id,
                stage_id=s.id
            )
            db.session.commit()
            flash(f'Subcontractor completion updated to {pct:.2f}% for stage "{s.name}".', 'success')
            return redirect(url_for('hdc_project_detail', pid=s.project_id))

        @app.route('/hdc/projects/<int:pid>/bulk_stages', methods=['POST'])
        @_money_write_required()
        @login_required
        def hdc_bulk_add_stages(pid):
            Project.query.get_or_404(pid)
            ids = request.form.getlist('definition_ids', type=int)
            added = 0
            for did in ids:
                sd = StageDefinition.query.filter_by(id=did, project_id=pid, active_status=True).first()
                if sd:
                    db.session.add(Stage(project_id=pid, definition_id=did, name=sd.name))
                    added += 1
            db.session.commit()
            flash(f'{added} stage(s) added.', 'success')
            return redirect(url_for('hdc_project_detail', pid=pid))

        @app.route('/hdc/stages')
        @login_required
        def hdc_stage_overview():
            projects = Project.query.order_by(Project.name).all()
            project_id = request.args.get('project_id', type=int)
            page = max(1, request.args.get('page', type=int) or 1)
            per_page = 25
            q = Stage.query
            if project_id:
                q = q.filter(Stage.project_id == project_id)
            pg_total_items = q.count()
            pg_total_pages = max(1, (pg_total_items + per_page - 1) // per_page)
            page = min(page, pg_total_pages)
            stages = q.order_by(Stage.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
            _apply_aggregated_stage_costs(stages)
            return render_template('projects/stage_overview.html',
                stages=stages,
                projects=projects,
                selected_project=project_id,
                pg_page=page,
                pg_total_pages=pg_total_pages,
                pg_total_items=pg_total_items,
                pg_per_page=per_page,
                pg_endpoint='hdc_stage_overview',
                pg_url_kwargs={},
                pg_query=({'project_id': project_id} if project_id else {}),
                pg_label='stages'
            )

        @app.route('/hdc/stage/<int:sid>/ledger')
        @login_required
        def hdc_stage_ledger(sid):
            s = Stage.query.get_or_404(sid)
            rows, totals, grand_total = _build_stage_event_ledger(s)
            stage_sqft = float(s.qty_sqft or 0.0)
            stage_is_sqft = (str(s.contract_basis or '').strip().lower() == 'per sq ft') and stage_sqft > 0
            stage_owner_sqft_rate = float(s.effective_rate or 0.0) if stage_is_sqft else 0.0
            stage_owner_sqft_charges = stage_sqft * stage_owner_sqft_rate if stage_is_sqft else 0.0
            stage_cost_per_sqft = (float(grand_total or 0.0) / stage_sqft) if stage_sqft > 0 else 0.0
            stage_profit_per_sqft = ((stage_owner_sqft_charges - float(grand_total or 0.0)) / stage_sqft) if stage_sqft > 0 else 0.0
            return render_template('projects/stage_ledger.html',
                s=s,
                p=s.project,
                rows=rows,
                totals=totals,
                grand_total=grand_total,
                stage_sqft=stage_sqft,
                stage_is_sqft=stage_is_sqft,
                stage_owner_sqft_rate=stage_owner_sqft_rate,
                stage_owner_sqft_charges=stage_owner_sqft_charges,
                stage_cost_per_sqft=stage_cost_per_sqft,
                stage_profit_per_sqft=stage_profit_per_sqft,
                show_cost_split=(request.args.get('show_cost_split') == '1')
            )

        @app.route('/hdc/stage-library', methods=['GET', 'POST'])
        @_money_write_required()
        @login_required
        def hdc_stage_library():
            pid = request.args.get('project_id', type=int)
            if request.method == 'POST':
                pid = request.form.get('project_id', type=int) or pid
            if not pid:
                flash('Select a project to manage its stage library.', 'warning')
                return redirect(url_for('hdc_projects'))
            project = Project.query.get_or_404(pid)

            if request.method == 'POST':
                action = request.form.get('action','add')
                if action == 'add':
                    name = request.form.get('name','').strip()
                    exists = StageDefinition.query.filter(
                        StageDefinition.project_id == pid,
                        func.lower(StageDefinition.name) == name.lower()
                    ).first() if name else None
                    if name and not exists:
                        db.session.add(StageDefinition(
                            project_id=pid,
                            name=name,
                            default_order=_flt(request.form.get('order',0)),
                            active_status=True
                        ))
                        db.session.commit()
                        flash(f'"{name}" added to library.', 'success')
                    else:
                        flash('Name empty or already exists.', 'warning')
                elif action == 'edit':
                    sd = StageDefinition.query.filter_by(
                        id=request.form.get('def_id', type=int),
                        project_id=pid
                    ).first()
                    new_name = (request.form.get('name') or '').strip()
                    if not sd:
                        flash('Stage definition not found.', 'danger')
                    elif not new_name:
                        flash('Stage name is required.', 'warning')
                    else:
                        dupe = StageDefinition.query.filter(
                            StageDefinition.project_id == pid,
                            func.lower(StageDefinition.name) == new_name.lower(),
                            StageDefinition.id != sd.id
                        ).first()
                        if dupe:
                            flash('Another stage with this name already exists.', 'warning')
                        else:
                            sd.name = new_name
                            sd.default_order = _flt(request.form.get('order', sd.default_order))
                            db.session.commit()
                            flash('Stage definition updated.', 'success')
                elif action == 'delete':
                    sd = StageDefinition.query.filter_by(
                        id=request.form.get('def_id', type=int),
                        project_id=pid
                    ).first()
                    if sd:
                        used = Stage.query.filter_by(definition_id=sd.id).count()
                        if used > 0:
                            sd.active_status = False
                            db.session.commit()
                            flash('Stage has existing data, so it was suspended (not deleted).', 'warning')
                        else:
                            db.session.delete(sd); db.session.commit()
                            flash('Stage definition removed.', 'success')
                elif action == 'toggle':
                    sd = StageDefinition.query.filter_by(
                        id=request.form.get('def_id', type=int),
                        project_id=pid
                    ).first()
                    if sd:
                        sd.active_status = not bool(sd.active_status)
                        db.session.commit()
                        flash(f'Stage definition {"reactivated" if sd.active_status else "suspended"}.', 'success')
                return redirect(url_for('hdc_stage_library', project_id=pid))
            defs = (StageDefinition.query
                    .filter_by(project_id=pid)
                    .order_by(StageDefinition.default_order, StageDefinition.id)
                    .all())
            return render_template('projects/stage_library.html', defs=defs, project=project)

        def drawing_return_url(drawing):
            parent = drawing.stage
            if parent and record_allowed(current_user, 'hdc_project', parent.project_id):
                destination = url_for('hdc_project_detail', pid=parent.project_id)
                if may_access_path(current_user, destination) is not False:
                    return destination
            return permission_landing_url(current_user)

        def _stage_form_subcontractor_pool():
            return Subcontractor.query.order_by(Subcontractor.name.asc(), Subcontractor.id.asc()).all()

        def _stage_form_assign_subs(stage):
            """Assign subcontractors picked on the Add/Edit Stage form.

            Returns False when the submitted terms are invalid; in that case no
            subcontractor is touched, so the stage edit itself can still be saved.
            """
            if not selected_subcontractor_ids(request.form):
                return True
            if _money_only():
                flash('Your role cannot assign subcontractors; stage saved without them.', 'warning')
                return True
            assigned, skipped, error = assign_subcontractors_from_form(stage, request.form, prefix='sub_')
            if error:
                flash(error, 'danger')
                return False
            for reason in skipped:
                flash(reason, 'warning')
            if assigned:
                flash('Subcontractors assigned: ' + ', '.join(sub.name for sub in assigned) + '.', 'success')
            return True
