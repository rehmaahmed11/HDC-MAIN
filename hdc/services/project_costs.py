"""Project cost breakdown: by item, by entry, by stage.

WHY THIS EXISTS
---------------
The project page showed one number per cost head ("Materials 10,81,000") and
the per-head detail page showed a flat list of entries.  Neither answered the
question an owner actually asks: *what did this project consume, item by item,
and where did it go?*

Nothing here writes anything.  Every figure is read from tables that other
modules already own, so this module cannot corrupt a ledger, a payment or a
project.  That is deliberate: it is a reporting lens, not a new source of
truth.

Where the numbers come from (the same six sources the stage panels already use,
so this page can never disagree with them):

    labour       TimeEntry (non-void) + legacy Attendance with no time entry
    material     Purchase (v1, stage-linked) + UsageLogV2 (site usage)
    expense      Expense (non-void)
    subcontract  SubcontractPayment via its subcontractor's stage
    finance      Subcontractor contract value - registered, NOT a cost

Only *impactful* rows are counted, matching ``_aggregate_stage_costs`` in
``hdc/services/aggregation.py``.  ``PurchaseV2`` is deliberately excluded and
documented in ``MATERIAL_SCOPE_NOTE`` because it carries no project or stage
link at all.
"""

from __future__ import annotations

from collections import OrderedDict
import base64
import json
from datetime import date

from sqlalchemy import func

from hdc.extensions import db
from hdc.models.accounts import Expense
from hdc.models.materials import Material, MaterialV2, Purchase, UsageLogV2
from hdc.models.projects import Project, Stage
from hdc.models.subcontract import SubcontractPayment, Subcontractor
from hdc.models.workforce import Attendance, TimeEntry

# Shown to the operator so a number is never a mystery.
MATERIAL_SCOPE_NOTE = (
    'Material cost counts the legacy purchase register and site usage. '
    'Purchases made in the Purchase Orders module are not shown here because '
    'that register is not linked to a project or stage - its cost is '
    'recognised when the material is issued to a stage as site usage.'
)

COST_HEADS = ('labour', 'material', 'expense', 'subcontract')

HEAD_LABELS = {
    'labour': 'Labour',
    'material': 'Material',
    'expense': 'Expense',
    'subcontract': 'Subcontract',
    'finance': 'Finance (not a cost)',
    'other': 'Other',
}


# ---------------------------------------------------------------------------
# entries
# ---------------------------------------------------------------------------
def _entry(*, head, dt, stage_id, stage_name, source, details, qty=None,
           unit=None, rate=None, amount, ref, entity=None, row_id=None,
           signed=True, group_id=None):
    """One cost row, in the shape every view below consumes."""
    amount = float(amount or 0.0)
    return {
        'head': head,
        'head_label': HEAD_LABELS.get(head, 'Other'),
        'dt': dt,
        'stage_id': stage_id,
        'stage_name': stage_name or '-',
        'source': source or '-',
        'details': details or '-',
        'qty': (float(qty) if qty not in (None, '') else None),
        'unit': unit or '',
        'rate': (float(rate) if rate not in (None, '') else None),
        'amount': amount,
        # what the totals count; a negative return reduces the project cost
        'impact': amount if signed else 0.0,
        'ref': ref or '-',
        '_hdc_entity': entity,
        '_hdc_id': row_id,
        '_group_id': group_id,
    }


def _material_name_for(purchase):
    if purchase.material is not None:
        return purchase.material.name, (purchase.material.unit or '')
    return f'Material #{purchase.material_id}', ''


def _usage_material(usage):
    if usage.material is not None:
        return usage.material.name, (usage.material.unit or '')
    return f'Material #{usage.material_id}', ''


def _stage_name_map(project_id):
    return {
        int(s.id): (s.name or f'Stage #{s.id}')
        for s in Stage.query.filter(Stage.project_id == int(project_id)).all()
    }


def _labour_entries(pid, sid_filter, stage_names):
    rows = []
    tq = (TimeEntry.query
          .filter(TimeEntry.project_id == pid, TimeEntry.is_void == False))
    if sid_filter:
        tq = tq.filter(TimeEntry.stage_id == sid_filter)
    for t in tq.all():
        worker = t.worker.name if t.worker else f'Worker #{t.worker_id}'
        hours = float(t.hours or 0.0)
        ot = float(t.overtime or 0.0)
        rows.append(_entry(
            head='labour',
            dt=t.activity_at or t.check_in or t.created_at,
            stage_id=t.stage_id,
            stage_name=stage_names.get(int(t.stage_id)) if t.stage_id else None,
            source=worker,
            details=f'Hours {hours:,.2f}' + (f' | OT {ot:,.2f}' if ot else ''),
            qty=hours, unit='hr',
            rate=(float(t.wage_calculated or 0.0) / hours) if hours else None,
            amount=t.wage_calculated or 0.0,
            ref=f'TIME#{t.id}',
            entity='hdc_time_entry', row_id=t.id, group_id=f'worker:{t.worker_id}',
        ))

    # legacy attendance that has no time entry (same rule as aggregation)
    aq = (Attendance.query
          .outerjoin(TimeEntry, TimeEntry.attendance_id == Attendance.id)
          .filter(Attendance.project_id == pid, TimeEntry.id.is_(None)))
    if sid_filter:
        aq = aq.filter(Attendance.stage_id == sid_filter)
    for a in aq.all():
        worker = a.worker.name if a.worker else f'Worker #{a.worker_id}'
        hrs = float(a.hours_worked or 0.0)
        rows.append(_entry(
            head='labour',
            dt=a.activity_at,
            stage_id=a.stage_id,
            stage_name=stage_names.get(int(a.stage_id)) if a.stage_id else None,
            source=worker,
            details=f'Legacy attendance | Hours {hrs:,.2f}',
            qty=hrs, unit='hr',
            rate=(float(a.total_wage or 0.0) / hrs) if hrs else None,
            amount=a.total_wage or 0.0,
            ref=f'ATT#{a.id}',
            entity='hdc_attendance', row_id=a.id, group_id=f'worker:{a.worker_id}',
        ))
    return rows


def _material_entries(pid, sid_filter, stage_names):
    rows = []
    pq = Purchase.query.filter(Purchase.project_id == pid)
    if sid_filter:
        pq = pq.filter(Purchase.stage_id == sid_filter)
    for p in pq.all():
        name, unit = _material_name_for(p)
        ptype = (p.entry_type or 'purchase').strip().lower()
        is_return = (ptype == 'return') or float(p.total or 0.0) < 0
        rows.append(_entry(
            head='material',
            dt=p.activity_at or p.created_at,
            stage_id=p.stage_id,
            stage_name=stage_names.get(int(p.stage_id)) if p.stage_id else None,
            source=name,
            details=('Material return' if is_return else 'Material purchase')
                    + (f' | {p.supplier_name}' if p.supplier_name else ''),
            qty=p.qty, unit=unit,
            rate=p.rate,
            amount=p.total or 0.0,
            ref=f'PUR#{p.id}',
            entity='hdc_purchase', row_id=p.id, group_id=f'material-v1:{p.material_id}',
        ))

    uq = (UsageLogV2.query
          .filter(UsageLogV2.project_id == pid, UsageLogV2.is_void == False))
    if sid_filter:
        uq = uq.filter(UsageLogV2.stage_id == sid_filter)
    for u in uq.all():
        name, unit = _usage_material(u)
        qty = float(u.quantity or 0.0)
        cost = float(u.cost or 0.0)
        rows.append(_entry(
            head='material',
            dt=u.created_at,
            stage_id=u.stage_id,
            stage_name=stage_names.get(int(u.stage_id)) if u.stage_id else None,
            source=name,
            details='Site usage',
            qty=qty, unit=unit,
            rate=(cost / qty) if qty else None,
            amount=cost,
            ref=f'USEV2#{u.id}',
            entity='hdc_usage_log_v2', row_id=u.id, group_id=f'material-v2:{u.material_id}',
        ))
    return rows


def _expense_entries(pid, sid_filter, stage_names):
    rows = []
    eq = Expense.query.filter(Expense.project_id == pid, Expense.is_void == False)
    if sid_filter:
        eq = eq.filter(Expense.stage_id == sid_filter)
    for e in eq.all():
        cat = (e.category or 'Expense')
        rows.append(_entry(
            head='expense',
            dt=e.activity_at,
            stage_id=e.stage_id,
            stage_name=stage_names.get(int(e.stage_id)) if e.stage_id else None,
            source=cat,
            details=e.remarks or 'Expense',
            amount=e.amount or 0.0,
            ref=f'EXP#{e.id}',
            entity='hdc_expense', row_id=e.id,
        ))
    return rows


def _subcontract_entries(pid, sid_filter, stage_names):
    rows = []
    stage_key = func.coalesce(SubcontractPayment.stage_id, Subcontractor.stage_id)
    subq = (db.session.query(SubcontractPayment, Subcontractor)
            .select_from(Subcontractor)
            .join(SubcontractPayment,
                  SubcontractPayment.subcontractor_id == Subcontractor.id)
            .filter(Subcontractor.project_id == pid,
                    SubcontractPayment.is_void == False))
    if sid_filter:
        subq = subq.filter(stage_key == sid_filter)
    for pay, sub in subq.all():
        stage_id = pay.stage_id or sub.stage_id
        rows.append(_entry(
            head='subcontract',
            dt=pay.activity_at or pay.created_at,
            stage_id=stage_id,
            stage_name=stage_names.get(int(stage_id)) if stage_id else None,
            source=sub.name or f'Subcontractor #{sub.id}',
            details=pay.notes or 'Subcontract payment',
            amount=pay.amount or 0.0,
            ref=f'SUBP#{pay.id}',
            entity='hdc_subcontract_payment', row_id=pay.id, group_id=f'subcontractor:{sub.id}',
        ))
    return rows


_HEAD_BUILDERS = {
    'labour': _labour_entries,
    'material': _material_entries,
    'expense': _expense_entries,
    'subcontract': _subcontract_entries,
}


def project_entries(project_id, *, stage_id=None, head=None, date_from=None,
                    date_to=None):
    """Every cost entry for a project, newest first.

    ``head`` filters to one cost head; ``stage_id`` to one stage.  Returns the
    rows plus a per-head total so a filtered view can still show the whole
    picture.
    """
    pid = int(project_id)
    sid_filter = int(stage_id) if stage_id else None
    stage_names = _stage_name_map(pid)

    rows = []
    for name, builder in _HEAD_BUILDERS.items():
        if head in (None, name):
            rows.extend(builder(pid, sid_filter, stage_names))

    if date_from:
        rows = [r for r in rows if r['dt'] and r['dt'].date() >= date_from]
    if date_to:
        rows = [r for r in rows if r['dt'] and r['dt'].date() <= date_to]

    # newest first, but keep a stable order for equal timestamps
    rows.sort(key=lambda r: (r['dt'] or _epoch(), r['ref']), reverse=True)

    running = 0.0
    for r in rows:
        running += r['impact']
        r['running_total'] = running

    head_totals = OrderedDict((h, 0.0) for h in COST_HEADS)
    for r in rows:
        if r['head'] in head_totals:
            head_totals[r['head']] += r['impact']

    return {
        'rows': rows,
        'head_totals': head_totals,
        'grand_total': sum(head_totals.values()),
        'entry_count': len(rows),
    }


def _epoch():
    from datetime import datetime
    return datetime.min


# ---------------------------------------------------------------------------
# items
# ---------------------------------------------------------------------------
def item_group(row):
    """Keep distinct records and incompatible units in separate groups."""
    return (row['head'], (row['source'] or '-').strip(),
            (row['unit'] or '').strip(), row.get('_group_id'))


def item_group_key(row):
    """Stable, URL-safe key, including the unit to keep drill-downs exact."""
    raw = json.dumps(item_group(row), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return 'v2-' + base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def project_items(project_id, *, stage_id=None, head=None, date_from=None,
                  date_to=None):
    """Cost grouped by the thing that was consumed.

    Materials group by material; labour by worker; expenses by category;
    subcontract by subcontractor.  Each item carries its row count, quantity,
    average rate, total and the stages it was spent on - which is what lets the
    By Item view answer "how much of this did the project consume" without the
    operator adding rows up by hand.
    """
    data = project_entries(project_id, stage_id=stage_id, head=head,
                           date_from=date_from, date_to=date_to)

    bucket = OrderedDict()
    for r in data['rows']:
        key = item_group(r)
        item = bucket.get(key)
        if item is None:
            item = bucket[key] = {
                'key': item_group_key(r),
                'head': r['head'],
                'head_label': r['head_label'],
                'name': key[1],
                'unit': r['unit'] or '',
                'quantity': 0.0,
                'amount': 0.0,
                'entry_count': 0,
                '_unquantified_cost': False,
                'stages': OrderedDict(),
                'first_date': r['dt'],
                'last_date': r['dt'],
            }
        item['amount'] += r['impact']
        item['entry_count'] += 1
        if r['qty'] is not None:
            item['quantity'] += float(r['qty'])
        if not r['qty'] and r['impact']:
            item['_unquantified_cost'] = True
        if r['stage_name'] and r['stage_name'] != '-':
            item['stages'][r['stage_name']] = item['stages'].get(r['stage_name'], 0.0) + r['impact']
        if r['dt']:
            if item['first_date'] is None or r['dt'] < item['first_date']:
                item['first_date'] = r['dt']
            if item['last_date'] is None or r['dt'] > item['last_date']:
                item['last_date'] = r['dt']

    grand = data['grand_total'] or 0.0
    items = []
    for item in bucket.values():
        # Net cost per net unit weights each entry by quantity and naturally
        # subtracts returns. A non-quantified charge cannot be allocated safely.
        item['avg_rate'] = (item['amount'] / item['quantity']
                            if item['quantity'] and not item['_unquantified_cost']
                            else None)
        del item['_unquantified_cost']
        item['stage_count'] = len(item['stages'])
        item['stages'] = [{'name': n, 'amount': a} for n, a in item['stages'].items()]
        item['share_pct'] = (item['amount'] / grand * 100.0) if grand else 0.0
        items.append(item)

    items.sort(key=lambda i: (-abs(i['amount']), i['name'].lower()))

    return {
        'rows': items,
        'head_totals': data['head_totals'],
        'grand_total': grand,
        'entry_count': data['entry_count'],
        'item_count': len(items),
    }


# ---------------------------------------------------------------------------
# stages
# ---------------------------------------------------------------------------
def project_stages(project_id, *, stage_id=None, head=None, date_from=None, date_to=None):
    """Per-stage cost, each stage carrying its own item breakdown.

    This is the "expand and view" shape: the stage row shows the head totals,
    and expanding it reveals the same item grouping scoped to that stage.
    """
    pid = int(project_id)
    stages = (Stage.query
              .filter(Stage.project_id == pid)
              .order_by(Stage.name.asc(), Stage.id.asc())
              .all())

    if stage_id is not None:
        stages = [s for s in stages if int(s.id) == int(stage_id)]

    out = []
    for s in stages:
        items = project_items(pid, stage_id=s.id, head=head, date_from=date_from, date_to=date_to)
        # entries for this stage, without re-querying the whole project
        entries = project_entries(pid, stage_id=s.id, head=head,
                                  date_from=date_from, date_to=date_to)
        out.append({
            'id': int(s.id),
            'name': s.name or f'Stage #{s.id}',
            'status': s.status or '',
            'progress': float(s.progress or 0.0),
            'contract_value': float(s.contract_value or 0.0),
            'estimated_cost': float(s.estimated_cost or 0.0),
            'rows': items['rows'],
            'item_count': items['item_count'],
            'entry_count': entries['entry_count'],
            'head_totals': items['head_totals'],
            'total': items['grand_total'],
        })

    # a stage can accrue cost with no stage link (project-level expenses)
    unassigned = project_entries(pid, head=head, date_from=date_from, date_to=date_to)
    un_rows = [r for r in unassigned['rows'] if not r['stage_id']] if stage_id is None else []
    unassigned_total = sum(r['impact'] for r in un_rows)
    un_totals = OrderedDict((h, 0.0) for h in COST_HEADS)
    for r in un_rows:
        if r['head'] in un_totals:
            un_totals[r['head']] += r['impact']

    project_total = sum(st['total'] for st in out) + unassigned_total
    return {
        'stages': out,
        'unassigned_total': unassigned_total,
        'unassigned_count': len(un_rows),
        'unassigned_totals': un_totals,
        'project_total': project_total,
        'stage_count': len(out),
    }


# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------
def project_cost_summary(project, *, date_from=None, date_to=None):
    """The four KPIs above the table, plus the honesty notes."""
    items = project_items(project.id, date_from=date_from, date_to=date_to)
    stages = project_stages(project.id, date_from=date_from, date_to=date_to)

    contract_value = float(getattr(project, 'contract_value', 0.0) or 0.0)
    if not contract_value:
        contract_value = float(getattr(project, 'budget_total', 0.0) or 0.0)
    actual = items['grand_total']
    profit = contract_value - actual
    estimated = float(getattr(project, 'estimated_cost', 0.0) or 0.0)
    if not estimated:
        estimated = sum(st['estimated_cost'] for st in stages['stages'])

    return {
        'contract_value': contract_value,
        'actual_cost': actual,
        'profit': profit,
        'margin_pct': (profit / contract_value * 100.0) if contract_value else 0.0,
        'estimated_cost': estimated,
        # None when there is nothing to compare against - never a fake 0%
        'variance_pct': (((actual - estimated) / estimated * 100.0)
                         if estimated else None),
        'head_totals': items['head_totals'],
        'item_count': items['item_count'],
        'entry_count': items['entry_count'],
        'stage_count': stages['stage_count'],
        'material_scope_note': MATERIAL_SCOPE_NOTE,
    }
