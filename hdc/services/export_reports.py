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
    """Return stage expenses and material usages sorted chronologically (oldest -> newest)."""
    items = []
    exps = Expense.query.filter_by(stage_id=stage_id, is_void=False).all()
    for e in exps:
        items.append({
            'date': e.date,
            'sort_id': e.id,
            'type': 'Expense',
            'description': getattr(e, 'notes', None) or getattr(e, 'title', None) or (e.category.name if e.category else 'Expense'),
            'qty': '',
            'amount': float(e.amount or 0),
        })
    usages = UsageLogV2.query.filter_by(stage_id=stage_id, is_void=False).all()
    for u in usages:
        mat_name = u.material.name if u.material else 'Material'
        items.append({
            'date': u.date,
            'sort_id': u.id,
            'type': 'Material Usage',
            'description': f'{mat_name}' + (f' ({u.notes})' if u.notes else ''),
            'qty': float(u.quantity or 0),
            'amount': float(u.cost or 0),
        })
    items.sort(key=lambda x: (x['date'] or '', x['sort_id']))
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

