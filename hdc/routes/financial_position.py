"""Financial Position: one statement of where the business stands.

    /hdc/reports/position        the statement
    /hdc/reports/position.csv    the same numbers as CSV

This is the answer to "each report tells us its total standing, on what
condition we are".  It exists because the app previously had six report tabs
that each summed a different register, and no page that tied them together.

Read-only.  Every figure comes from ``services.financial_position``, which
reads the ledger for cash, the sub-ledgers for payable and ``OwnerPayment``
for receivable.  Nothing is written, and no opening balance is created.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from flask import Response, abort, render_template, request
from flask_login import current_user, login_required

from hdc.services.financial_position import financial_position
from hdc.services.record_permissions import report_section_allowed


def _parse_day(raw, fallback=None):
    raw = (raw or '').strip()
    if not raw:
        return fallback
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date()
    except ValueError:
        return fallback


def _period():
    """Resolve the reporting window, defaulting to this calendar month."""
    today = date.today()
    to_day = _parse_day(request.args.get('to'), today)
    from_day = _parse_day(request.args.get('from'), to_day.replace(day=1))
    # a swapped range is a typo, not an error
    if from_day and to_day and from_day > to_day:
        from_day, to_day = to_day, from_day
    return from_day, to_day


def register(app):
    @app.route('/hdc/reports/position')
    @login_required
    def hdc_financial_position():
        if not report_section_allowed(current_user, 'glance_report'):
            abort(403, description='The financial position is outside your assigned access.')
        from_day, to_day = _period()
        position = financial_position(from_day=from_day, to_day=to_day)
        return render_template('reports/financial_position.html',
                               pos=position, today=date.today())

    @app.route('/hdc/reports/position.csv')
    @login_required
    def hdc_financial_position_csv():
        if not report_section_allowed(current_user, 'glance_report'):
            abort(403, description='The financial position is outside your assigned access.')
        from_day, to_day = _period()
        pos = financial_position(from_day=from_day, to_day=to_day)

        buf = io.StringIO()
        w = csv.writer(buf)

        def section(title):
            w.writerow([])
            w.writerow([title])

        w.writerow(['Financial Position'])
        w.writerow(['From', from_day.isoformat(), 'To', to_day.isoformat()])
        section('Cash movement (from the ledger)')
        w.writerow(['Opening cash', f"{pos['opening_cash']:.2f}"])
        w.writerow(['Cash in', f"{pos['cash_in']:.2f}"])
        w.writerow(['Cash out', f"{pos['cash_out']:.2f}"])
        w.writerow(['Net movement', f"{pos['net_movement']:.2f}"])
        w.writerow(['Closing cash', f"{pos['closing_cash']:.2f}"])
        w.writerow(['Internal transfers (not income)', f"{pos['transfer']:.2f}"])
        section('Position')
        w.writerow(['Receivable (clients owe)', f"{pos['receivable']:.2f}"])
        w.writerow(['Payable (we owe)', f"{pos['payable_total']:.2f}"])
        for row in pos['payable_rows']:
            w.writerow([f"  {row['name']}", f"{row['amount']:.2f}", row['open_rows']])
        w.writerow(['Cash + receivable - payable', f"{pos['balances']:.2f}"])
        section('Reconciliation (ledger vs module registers)')
        w.writerow(['Ledger cash out', f"{pos['ledger_out']:.2f}"])
        w.writerow(['Register sum', f"{pos['register_out']:.2f}"])
        w.writerow(['Drift', f"{pos['drift']:.2f}", f"{pos['drift_pct']:.1f}%"])
        for key, label in (('expense', 'Expense'), ('office', 'Office expense'),
                           ('material', 'Purchase (legacy)'),
                           ('purchase_v2', 'Purchase (v2)'), ('labour', 'Labour'),
                           ('subcontract', 'Subcontract'),
                           ('received', 'Client receipts')):
            w.writerow([f"  register {label}", f"{pos['register'][key]:.2f}"])
        section('Accounts')
        for acc in pos['accounts']:
            w.writerow([acc['name'], f"{acc['opening_balance']:.2f}",
                        f"{acc['current_balance']:.2f}"])

        filename = f"financial-position-{from_day.isoformat()}-to-{to_day.isoformat()}.csv"
        return Response(buf.getvalue(), mimetype='text/csv',
                        headers={'Content-Disposition': f'attachment; filename="{filename}"'})
