"""Batch (multi-row) entry helpers for Purchase V2 delivery and usage registers."""

from collections import defaultdict
from flask import flash

from hdc.extensions import db
from hdc.models import Project, Stage, MaterialV2, PurchaseV2, Delivery, UsageLogV2
from hdc.services.audit import log_action
from hdc.services.purchase import (
    _purchase_v2_available_in_scope_qty,
    _purchase_v2_delivered_qty,
)
from hdc.services.record_permissions import integrity_message, integrity_query
from hdc.utils.dates import _pkt_now_naive, _pkt_today
from hdc.utils.format import _flt, _parse_date


def _padded_lists(form, field_specs):
    """Extract parallel lists from form with scalar fallback, broadcasting length-1 shared fields."""
    lists = []
    for names in field_specs:
        vals = []
        for name in names:
            vals = form.getlist(name)
            if vals:
                break
        lists.append(vals)
    max_len = max((len(v) for v in lists), default=0)
    out = []
    for v in lists:
        if len(v) == 1 and max_len > 1:
            out.append(v * max_len)
        else:
            out.append(v + [''] * (max_len - len(v)))
    return out, max_len


def record_deliveries_batch(form, current_user):
    """Validate and record one or more Delivery rows atomically."""
    specs = [
        ('item_purchase_id[]', 'purchase_id[]', 'purchase_id'),
        ('item_project_id[]', 'project_id[]', 'project_id'),
        ('item_stage_id[]', 'stage_id[]', 'stage_id'),
        ('item_quantity[]', 'quantity[]', 'quantity'),
        ('item_date[]', 'date[]', 'date'),
        ('item_delivery_person[]', 'delivery_person[]', 'delivery_person'),
        ('item_notes[]', 'notes[]', 'notes'),
    ]
    cols, max_len = _padded_lists(form, specs)
    rows = []
    for i in range(max_len):
        po_s, proj_s, stg_s, qty_s, dt_s, person_s, notes_s = (
            cols[0][i], cols[1][i], cols[2][i], cols[3][i], cols[4][i], cols[5][i], cols[6][i]
        )
        if not any((po_s.strip(), proj_s.strip(), qty_s.strip())):
            continue
        rows.append((po_s, proj_s, stg_s, qty_s, dt_s, person_s, notes_s))

    if not rows:
        flash('Valid purchase is required.', 'danger')
        return False

    multi = len(rows) > 1
    pending_by_po = defaultdict(float)
    validated = []

    for idx, (po_s, proj_s, stg_s, qty_s, dt_s, person_s, notes_s) in enumerate(rows):
        suffix = f' for item {idx + 1}' if multi else ''
        purchase = integrity_query(PurchaseV2.query).filter_by(id=int(po_s)).first() if po_s.strip().isdigit() else None
        if not purchase or purchase.is_void:
            flash(f'Valid purchase is required{suffix}.' if multi else 'Valid purchase is required.', 'danger')
            return False
        project = db.session.get(Project, int(proj_s)) if proj_s.strip().isdigit() else None
        if not project:
            flash(f'Valid project is required{suffix}.' if multi else 'Valid project is required.', 'danger')
            return False
        stage = db.session.get(Stage, int(stg_s)) if stg_s.strip().isdigit() else None
        if stg_s.strip().isdigit() and (not stage or int(stage.project_id or 0) != int(project.id)):
            flash(
                f'Selected stage does not belong to selected project{suffix}.'
                if multi else 'Selected stage does not belong to selected project.',
                'danger',
            )
            return False
        qty = max(0.0, _flt(qty_s, 0.0))
        if qty <= 0:
            flash(f'Quantity must be greater than 0{suffix}.' if multi else 'Quantity must be greater than 0.', 'danger')
            return False

        remaining = max(
            0.0,
            float(purchase.quantity or 0.0)
            - _purchase_v2_delivered_qty(purchase.id, integrity=True)
            - pending_by_po[purchase.id],
        )
        if qty > remaining + 1e-9:
            detail = f'Cannot deliver more than remaining purchase quantity ({remaining:,.2f}).'
            flash(
                integrity_message(
                    'Cannot deliver more than the remaining purchase quantity.',
                    f'{detail}{suffix}' if multi else detail,
                ),
                'danger',
            )
            return False

        pending_by_po[purchase.id] += qty
        validated.append((
            purchase, project, stage, qty,
            _parse_date(dt_s) or _pkt_today(),
            person_s.strip(), notes_s.strip() or None,
        ))

    created = []
    for purchase, project, stage, qty, dt, person, notes in validated:
        d = Delivery(
            purchase_id=purchase.id,
            material_id=purchase.material_id,
            project_id=project.id,
            stage_id=stage.id if stage else None,
            quantity=qty,
            date=dt,
            notes=notes,
            delivery_person=person,
            is_void=False,
            created_at=_pkt_now_naive(),
        )
        db.session.add(d)
        db.session.flush()
        log_action(
            current_user, 'delivery',
            f'{current_user.username.title()} recorded delivery #{d.id}: {purchase.material.name if purchase.material else "-"} {qty:.2f} to {project.name} -> {stage.name if stage else "-"}',
            'delivery', d.id,
        )
        created.append(d)

    db.session.commit()
    if len(created) == 1:
        flash(f'Delivery #{created[0].id} recorded.', 'success')
    else:
        flash(f'{len(created)} deliveries recorded successfully.', 'success')
    return True


def record_usages_batch(form, current_user):
    """Validate and record one or more UsageLogV2 rows atomically."""
    specs = [
        ('item_purchase_id[]', 'purchase_id[]', 'purchase_id'),
        ('item_material_id[]', 'material_id[]', 'material_id'),
        ('item_project_id[]', 'project_id[]', 'project_id'),
        ('item_stage_id[]', 'stage_id[]', 'stage_id'),
        ('item_quantity[]', 'quantity[]', 'quantity'),
        ('item_date[]', 'date[]', 'date'),
        ('item_notes[]', 'notes[]', 'notes'),
    ]
    cols, max_len = _padded_lists(form, specs)
    rows = []
    for i in range(max_len):
        po_s, mat_s, proj_s, stg_s, qty_s, dt_s, notes_s = (
            cols[0][i], cols[1][i], cols[2][i], cols[3][i], cols[4][i], cols[5][i], cols[6][i]
        )
        if not any((po_s.strip(), mat_s.strip(), proj_s.strip(), stg_s.strip(), qty_s.strip())):
            continue
        rows.append((po_s, mat_s, proj_s, stg_s, qty_s, dt_s, notes_s))

    if not rows:
        flash('Valid purchase order is required.', 'danger')
        return False

    multi = len(rows) > 1
    pending_by_scope = defaultdict(float)
    validated = []

    for idx, (po_s, mat_s, proj_s, stg_s, qty_s, dt_s, notes_s) in enumerate(rows):
        suffix = f' for item {idx + 1}' if multi else ''
        purchase = integrity_query(PurchaseV2.query).filter_by(id=int(po_s)).first() if po_s.strip().isdigit() else None
        if not purchase or purchase.is_void:
            flash(f'Valid purchase order is required{suffix}.' if multi else 'Valid purchase order is required.', 'danger')
            return False
        material = db.session.get(MaterialV2, int(mat_s)) if mat_s.strip().isdigit() else None
        if not material or material.is_void:
            flash(f'Valid material is required{suffix}.' if multi else 'Valid material is required.', 'danger')
            return False
        if int(purchase.material_id or 0) != int(material.id):
            flash(
                f'Selected purchase order does not match selected material{suffix}.'
                if multi else 'Selected purchase order does not match selected material.',
                'danger',
            )
            return False
        project = db.session.get(Project, int(proj_s)) if proj_s.strip().isdigit() else None
        if not project:
            flash(f'Valid project is required{suffix}.' if multi else 'Valid project is required.', 'danger')
            return False
        stage = db.session.get(Stage, int(stg_s)) if stg_s.strip().isdigit() else None
        if not stg_s.strip().isdigit() or not stage:
            flash(
                f'Stage is required for strict stock control{suffix}.'
                if multi else 'Stage is required for strict stock control.',
                'danger',
            )
            return False
        if int(stage.project_id or 0) != int(project.id):
            flash(
                f'Selected stage does not belong to selected project{suffix}.'
                if multi else 'Selected stage does not belong to selected project.',
                'danger',
            )
            return False
        qty = max(0.0, _flt(qty_s, 0.0))
        if qty <= 0:
            flash(f'Quantity must be greater than 0{suffix}.' if multi else 'Quantity must be greater than 0.', 'danger')
            return False

        scope_key = (purchase.id, project.id, stage.id)
        available = max(
            0.0,
            _purchase_v2_available_in_scope_qty(purchase.id, project.id, stage.id, integrity=True)
            - pending_by_scope[scope_key],
        )
        if qty > available + 1e-9:
            detail = f'Usage exceeds available stock for selected purchase order in this stage ({available:,.2f}).'
            flash(
                integrity_message(
                    'Usage exceeds available stock for this purchase order and stage.',
                    f'{detail}{suffix}' if multi else detail,
                ),
                'danger',
            )
            return False

        pending_by_scope[scope_key] += qty
        validated.append((
            purchase, material, project, stage, qty,
            _parse_date(dt_s) or _pkt_today(), notes_s.strip() or None,
        ))

    created = []
    for purchase, material, project, stage, qty, dt, notes in validated:
        unit_price = float(purchase.unit_price or 0.0)
        cost = float(unit_price * qty)
        u = UsageLogV2(
            purchase_id=purchase.id,
            material_id=material.id,
            project_id=project.id,
            stage_id=stage.id,
            quantity=qty,
            cost=cost,
            date=dt,
            notes=notes,
            is_void=False,
            created_at=_pkt_now_naive(),
        )
        db.session.add(u)
        db.session.flush()
        log_action(
            current_user, 'usage',
            f'{current_user.username.title()} recorded usage #{u.id}: PO#{purchase.id}, {material.name} {qty:.2f} @ {unit_price:.2f} ({cost:.2f} PKR) on {project.name} -> {stage.name}',
            'usage', u.id,
        )
        created.append(u)

    db.session.commit()
    if len(created) == 1:
        flash(f'Usage #{created[0].id} recorded.', 'success')
    else:
        flash(f'{len(created)} usage entries recorded successfully.', 'success')
    return True
