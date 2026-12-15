"""XLSX and chronological ledger export helpers for Projects, Stage Ledger, and Suppliers."""

from io import BytesIO
import openpyxl
from openpyxl.styles import Font, PatternFill

from hdc.models import Expense, PurchaseV2, SupplierLedger, UsageLogV2


def _styled_workbook(title, headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append(headers)
    header_fill = PatternFill(start_color='1E3A5F', end_color='1E3A5F', fill_type='solid')
    header_font = Font(bold=True, color='FFFFFF')
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
    for r in rows:
        ws.append(list(r))
    for col in ws.columns:
        max_len = max((len(str(c.value or '')) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 45)
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_projects_xlsx(projects, include_financials=True):
    headers = ['Code', 'Name', 'Client / Owner', 'Location', 'Type']
    if include_financials:
        headers += ['Contract Value', 'Received', 'Net Profit']
    headers.append('Status')
    rows = []
    for p in projects:
        r = [p.project_code, p.name, p.client or '', p.location or '', p.contract_type or '']
        if include_financials:
            r += [
                float(p.owner_contract_value or 0),
                float(p.total_received or 0),
                float(p.net_profit or 0),
            ]
        r.append(p.status or 'Active')
        rows.append(r)
    return _styled_workbook('Projects', headers, rows)


def get_stage_ledger_chronological(stage_id):
    """Return all stage events chronologically using the canonical stage event ledger."""
    from hdc.models import Stage
    from hdc.services.reporting import _build_stage_event_ledger

    stage = Stage.query.get(stage_id)
    if not stage:
        return []
    rows, _totals, _grand_total = _build_stage_event_ledger(stage)
    items = []
    for r in rows:
        items.append({
            'date': r.get('date') or '',
            'type': r.get('category') or r.get('type') or '',
            'description': r.get('description') or r.get('details') or '',
            'qty': r.get('qty') if r.get('qty') not in (None, '') else '',
            'amount': float(r.get('amount') or 0),
        })
    return items


def build_stage_ledger_xlsx(stage, items):
    headers = ['Date', 'Type', 'Description', 'Quantity', 'Amount (PKR)']
    rows = [
        [str(i['date'] or ''), i['type'], i['description'], i['qty'], i['amount']]
        for i in items
    ]
    return _styled_workbook(f'Stage {stage.name}', headers, rows)


def get_supplier_ledger_chronological(supplier_id):
    """Return supplier purchases and ledger payments sorted chronologically (oldest -> newest)."""
    items = []
    purchases = PurchaseV2.query.filter_by(supplier_id=supplier_id, is_void=False).all()
    for p in purchases:
        mat_name = p.material.name if p.material else 'Material'
        items.append({
            'date': p.date,
            'sort_id': p.id,
            'type': 'Purchase',
            'description': f'PO #{p.id}: {mat_name} ({p.quantity} @ {p.unit_price})',
            'debit': float(p.total_amount or 0),
            'credit': 0.0,
        })
    entries = SupplierLedger.query.filter_by(supplier_id=supplier_id, is_void=False).all()
    for e in entries:
        is_pay = (e.entry_type or '').lower() in ('payment', 'credit')
        amt = float(e.amount or 0)
        items.append({
            'date': e.date,
            'sort_id': e.id,
            'type': (e.entry_type or 'Entry').title(),
            'description': e.notes or e.entry_type or '',
            'debit': 0.0 if is_pay else amt,
            'credit': amt if is_pay else 0.0,
        })
    items.sort(key=lambda x: (x['date'] or '', x['sort_id']))
    running = 0.0
    for it in items:
        running += it['debit'] - it['credit']
        it['balance'] = running
    return items


def build_supplier_ledger_xlsx(supplier, items):
    headers = ['Date', 'Type', 'Description', 'Debit (PKR)', 'Credit (PKR)', 'Balance (PKR)']
    rows = [
        [str(i['date'] or ''), i['type'], i['description'], i['debit'], i['credit'], i['balance']]
        for i in items
    ]
    return _styled_workbook(supplier.name, headers, rows)



def get_subcontractor_ledger_chronological(sub_id):
    """Return all subcontractor events sorted chronologically (oldest -> newest)."""
    from hdc.models import SubcontractEvent
    events = (
        SubcontractEvent.query
        .filter_by(subcontractor_id=sub_id)
        .order_by(SubcontractEvent.created_at.asc(), SubcontractEvent.id.asc())
        .all()
    )
    return [
        {
            'date': e.created_at.strftime('%Y-%m-%d') if e.created_at else '',
            'type': (e.event_type or 'event').replace('_', ' ').title(),
            'description': e.description or e.notes or '',
            'amount': float(e.amount or 0),
        }
        for e in events
    ]


def build_subcontractor_ledger_xlsx(sub, items):
    headers = ['Date', 'Event Type', 'Description', 'Amount (PKR)']
    rows = [
        [str(i['date'] or ''), i['type'], i['description'], i['amount']]
        for i in items
    ]
    return _styled_workbook(sub.name, headers, rows)


def get_worker_ledger_chronological(worker_id):
    """Return all worker ledger entries sorted chronologically (oldest -> newest)."""
    from hdc.models import LabourLedger
    entries = (
        LabourLedger.query
        .filter_by(worker_id=worker_id, is_void=False)
        .order_by(LabourLedger.date.asc(), LabourLedger.id.asc())
        .all()
    )
    return [
        {
            'date': e.date or '',
            'type': (e.entry_type or 'entry').replace('_', ' ').title(),
            'description': e.notes or '',
            'amount': float(e.amount or 0),
        }
        for e in entries
    ]


def build_worker_ledger_xlsx(worker, items):
    headers = ['Date', 'Type', 'Description', 'Amount (PKR)']
    rows = [
        [str(i['date'] or ''), i['type'], i['description'], i['amount']]
        for i in items
    ]
    return _styled_workbook(worker.name, headers, rows)


def get_party_ledger_chronological(party_id):
    """Return party cashflow transactions sorted chronologically (oldest -> newest)."""
    from hdc.models import CashFlowEntry
    txns = (
        CashFlowEntry.query
        .filter_by(party_id=party_id, is_void=False)
        .order_by(CashFlowEntry.date_posted.asc(), CashFlowEntry.id.asc())
        .all()
    )
    items = []
    running = 0.0
    for t in txns:
        amt = float(t.amount or 0)
        is_in = (t.direction or '').lower() in ('in', 'receive', 'receipt', 'credit')
        credit = amt if is_in else 0.0
        debit = 0.0 if is_in else amt
        running += debit - credit
        items.append({
            'date': t.date_posted or '',
            'type': (t.direction or 'entry').replace('_', ' ').title(),
            'description': t.note or t.description or t.reference or '',
            'debit': debit,
            'credit': credit,
            'balance': running,
        })
    return items


def build_party_ledger_xlsx(party, items):
    headers = ['Date', 'Type', 'Description', 'Debit (PKR)', 'Credit (PKR)', 'Balance (PKR)']
    rows = [
        [str(i['date'] or ''), i['type'], i['description'], i['debit'], i['credit'], i['balance']]
        for i in items
    ]
    return _styled_workbook(party.name, headers, rows)
