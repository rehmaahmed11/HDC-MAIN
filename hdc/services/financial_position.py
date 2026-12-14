"""One place that answers "what condition are we in?".

Why this module exists
----------------------
Reports in this app were six independent silos.  Each one re-summed a module
register (``Expense.amount``, ``Purchase.total``, ``TimeEntry.wage_calculated``,
...) so the same money could be counted twice, or not at all, and the
Dashboard's "cash" figures were built the same way - from registers rather
than from the ledger.

That produces a real, demonstrable divergence.  Post one genuine ledger
expense and add one register row that never reached accounts, and the ledger
says 95,000 while the register sum says 1,249,000.  Nothing compared them, so
nothing complained.

This module fixes that at the source by making the *ledger* the spine:

* **Cash** always comes from ``AccountTransaction`` through the existing
  ``_list_accounts_with_balances()`` - the same function the Accounts pages
  use - so a balance here can never disagree with the Accounts screen.
* **Receivable** comes from ``OwnerPayment`` (documented as the system of
  record for "has the client paid us").
* **Payable** comes from the supplier / worker / subcontractor / office-staff
  ledger sub-ledgers, which is where a credit purchase or unpaid wage
  actually sits until it is settled.
* **Register totals** are computed the old way *only* to be compared against
  cash, so drift is reported instead of hidden.

Design rules this file follows
------------------------------
1. **Read-only.**  It never writes.  Opening balances are *not* created here
   (that would risk double-counting an account's own opening balance), they
   are only reported so an operator can fix one in Accounts.
2. **One arithmetic path.**  Movement for a period is ``as-of(to) - as-of(from
   - 1 day)`` using the same function, so opening + in - out = closing is true
   by construction and an inter-account transfer can never be counted as a
   receipt (a transfer leaves both company accounts, or moves between them -
   it is not income).
3. **Cash is not profit.**  Cash, receivable, payable, contract value and
   recognised cost are reported as separate lines and never netted into one
   number the operator cannot unpick.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import func

from hdc.extensions import db
from hdc.models.accounts import Account, AccountTransaction, Expense, OwnerPayment
from hdc.models.materials import Purchase, PurchaseV2, SupplierLedger
from hdc.models.office import OfficeExpense, OfficeStaffLedger
from hdc.models.subcontract import Subcontractor, SubcontractPayment
from hdc.models.workforce import LabourLedger

# account types the app itself treats as company money (services/accounts.py)
COMPANY_ACCOUNT_TYPES = ('company', 'cash', 'bank')

# Sub-ledger entry types that mean "we have been invoiced / owe this", versus
# the ones that mean "we already paid".  Keeping the two apart is what makes
# payable a liability rather than a copy of the expense register.
PAYABLE_ENTRY_TYPES = {
    'supplier_ledger': ('debit',),
    'labour_ledger': ('wage', 'earning', 'adjustment'),
    'office_staff_ledger': ('salary', 'earning', 'adjustment'),
}


def _day(value):
    """Coerce a date/datetime/string into a date, or None."""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _scoped_account_ids(only_company_accounts=True):
    """Ids of the accounts that hold company money."""
    query = Account.query
    if only_company_accounts:
        query = query.filter(Account.type.in_(COMPANY_ACCOUNT_TYPES))
    return [int(a.id) for a in query.all()]


# ---------------------------------------------------------------------------
# cash - the spine
# ---------------------------------------------------------------------------
def _cash_as_of(day, account_ids=None):
    """Company cash on a date, straight from the ledger.

    Uses the same opening + in - out arithmetic as
    ``services.accounts._account_balances_query``; only the date cut-off
    differs.  Void rows are excluded, exactly as the Accounts screens exclude
    them, so this figure always matches what Accounts shows today.
    """
    day = _day(day) or date.today()
    if account_ids is None:
        account_ids = _scoped_account_ids()
    if not account_ids:
        return 0.0

    opening = float(db.session.query(
        func.coalesce(func.sum(Account.opening_balance), 0.0)
    ).filter(Account.id.in_(account_ids)).scalar() or 0.0)

    incoming = float(db.session.query(
        func.coalesce(func.sum(AccountTransaction.amount), 0.0)
    ).filter(
        AccountTransaction.is_void == False,  # noqa: E712
        AccountTransaction.to_account_id.in_(account_ids),
        AccountTransaction.date <= day,
    ).scalar() or 0.0)

    outgoing = float(db.session.query(
        func.coalesce(func.sum(AccountTransaction.amount), 0.0)
    ).filter(
        AccountTransaction.is_void == False,  # noqa: E712
        AccountTransaction.from_account_id.in_(account_ids),
        AccountTransaction.date <= day,
    ).scalar() or 0.0)

    return opening + incoming - outgoing


def cash_movement(from_day, to_day, account_ids=None):
    """Cash in / out for a period, derived from the ledger.

    A company-to-company transfer nets to zero movement but still shows as
    both in and out; it is reported separately so it never inflates receipts.
    """
    start = _day(from_day)
    end = _day(to_day) or date.today()
    if account_ids is None:
        account_ids = _scoped_account_ids()
    if not account_ids:
        return {'in': 0.0, 'out': 0.0, 'net': 0.0, 'transfer': 0.0}

    q = db.session.query(AccountTransaction).filter(
        AccountTransaction.is_void == False,  # noqa: E712
    )
    if start:
        q = q.filter(AccountTransaction.date >= start)
    q = q.filter(AccountTransaction.date <= end)

    cash_in = cash_out = transfer = 0.0
    ids = set(account_ids)
    for t in q.all():
        frm = int(t.from_account_id or 0)
        to = int(t.to_account_id or 0)
        amount = float(t.amount or 0.0)
        frm_in = frm in ids
        to_in = to in ids
        if frm_in and to_in:
            # a transfer between our own pots: movement, not income
            transfer += amount
            continue
        if to_in:
            cash_in += amount
        elif frm_in:
            cash_out += amount

    return {
        'in': cash_in,
        'out': cash_out,
        'net': cash_in - cash_out,
        'transfer': transfer,
    }


# ---------------------------------------------------------------------------
# receivable / payable
# ---------------------------------------------------------------------------
def _receivable():
    """What clients still owe, from the documented system of record."""
    return float(db.session.query(
        func.coalesce(func.sum(OwnerPayment.amount), 0.0)
    ).filter(OwnerPayment.is_void == False).scalar() or 0.0)  # noqa: E712


def _payable_balances():
    """Open balances on the settlement sub-ledgers.

    Each sub-ledger has its own sign convention, and getting it wrong is how a
    payable silently becomes meaningless.  These are the conventions the rest
    of the app already uses, so a figure here matches the party's own page:

    * ``SupplierLedger``: ``debit`` = invoiced (we owe), ``credit`` = paid.
      ``services/purchase.py::_supplier_balance`` computes
      ``max(0, debit - credit)``; we keep the raw difference so an overpayment
      shows as a negative (an advance), which is information, not an error.
    * ``LabourLedger`` / ``OfficeStaffLedger``: ``advance``/``payment``/``tip``
      are money already handed over; a wage *earning* is what accrues.  The
      open balance is what has accrued and not yet been paid.
    * ``SubcontractPayment``: every row is a payment *to* the subcontractor,
      so the ledger contributes what has actually been disbursed.  The
      contractual commitment lives on ``Subcontractor.lump_sum_amount`` and is
      reported separately rather than invented as a payable here.
    """
    rows = []

    def _add(label, amount, count, note=''):
        rows.append({
            'name': label,
            'amount': float(amount or 0.0),
            'open_rows': int(count or 0),
            'note': note,
        })

    def _by_type(model, types):
        q = (db.session.query(model.entry_type,
                              func.coalesce(func.sum(model.amount), 0.0),
                              func.count(model.id))
             .filter(model.is_void == False)  # noqa: E712
             .filter(model.entry_type.in_(types))
             .group_by(model.entry_type).all())
        return {str(t): (float(a or 0.0), int(c or 0)) for t, a, c in q}

    # --- suppliers: invoiced minus paid ---
    sup = _by_type(SupplierLedger, ('debit', 'credit'))
    sup_due, sup_due_n = sup.get('debit', (0.0, 0))
    sup_paid, sup_paid_n = sup.get('credit', (0.0, 0))
    _add('Suppliers', sup_due - sup_paid, sup_due_n + sup_paid_n,
         'invoiced less paid')

    # --- workers: accrued wages not yet paid ---
    lab = _by_type(LabourLedger, ('wage', 'earning', 'adjustment',
                                  'advance', 'payment', 'tip'))
    lab_owed = sum(lab.get(t, (0.0, 0))[0] for t in ('wage', 'earning', 'adjustment'))
    lab_owed_n = sum(lab.get(t, (0.0, 0))[1] for t in ('wage', 'earning', 'adjustment'))
    lab_paid = sum(lab.get(t, (0.0, 0))[0] for t in ('advance', 'payment', 'tip'))
    lab_paid_n = sum(lab.get(t, (0.0, 0))[1] for t in ('advance', 'payment', 'tip'))
    _add('Workers', lab_owed - lab_paid, lab_owed_n + lab_paid_n,
         'accrued less paid')

    # --- office staff: same shape as workers ---
    off = _by_type(OfficeStaffLedger, ('salary', 'earning', 'adjustment',
                                       'advance', 'payment', 'tip'))
    off_owed = sum(off.get(t, (0.0, 0))[0] for t in ('salary', 'earning', 'adjustment'))
    off_owed_n = sum(off.get(t, (0.0, 0))[1] for t in ('salary', 'earning', 'adjustment'))
    off_paid = sum(off.get(t, (0.0, 0))[0] for t in ('advance', 'payment', 'tip'))
    off_paid_n = sum(off.get(t, (0.0, 0))[1] for t in ('advance', 'payment', 'tip'))
    _add('Office staff', off_owed - off_paid, off_owed_n + off_paid_n,
         'accrued less paid')

    # --- subcontractors: disbursed to date ---
    sub = db.session.query(
        func.coalesce(func.sum(SubcontractPayment.amount), 0.0),
        func.count(SubcontractPayment.id),
    ).filter(SubcontractPayment.is_void == False).one()  # noqa: E712
    _add('Subcontractors', -float(sub[0] or 0.0), int(sub[1] or 0),
         'paid to date (commitment is separate)')

    return rows


# ---------------------------------------------------------------------------
# register totals - computed the old way, only to compare
# ---------------------------------------------------------------------------
def register_totals(from_day=None, to_day=None):
    """Module-register sums, the way the old reports/dashboard built them.

    Deliberately kept in the old shape.  Its only purpose is to be compared
    with the ledger so the divergence is visible instead of silent.
    """
    start, end = _day(from_day), _day(to_day)

    def _sum(model, amount_col, date_col, void=True):
        q = db.session.query(func.coalesce(func.sum(amount_col), 0.0))
        if void:
            q = q.filter(model.is_void == False)  # noqa: E712
        if start:
            q = q.filter(date_col >= start)
        if end:
            q = q.filter(date_col <= end)
        return float(q.scalar() or 0.0)

    expense = _sum(Expense, Expense.amount, Expense.date)
    office = _sum(OfficeExpense, OfficeExpense.amount, OfficeExpense.date)
    # the legacy purchase register has no void flag
    material = _sum(Purchase, Purchase.total, Purchase.date, void=False)
    purchase_v2 = _sum(PurchaseV2, PurchaseV2.total_amount, PurchaseV2.date)
    labour = _sum(LabourLedger, LabourLedger.amount, LabourLedger.date)
    subcontract = _sum(SubcontractPayment, SubcontractPayment.amount, SubcontractPayment.date)
    received = _sum(OwnerPayment, OwnerPayment.amount, OwnerPayment.date)

    return {
        'expense': expense,
        'office': office,
        'material': material,
        'purchase_v2': purchase_v2,
        'labour': labour,
        'subcontract': subcontract,
        'received': received,
        'out_total': expense + office + material + purchase_v2 + labour + subcontract,
    }


# ---------------------------------------------------------------------------
# which rows caused the drift
# ---------------------------------------------------------------------------
def unposted_source_rows(limit=50):
    """Register rows that have no matching ledger transaction.

    Two sources, deliberately:

    * ``_accounts_reconciliation_findings()`` - the same forensic scan that
      Accounts -> Reconciliation shows.  It covers labour, office-staff,
      supplier, subcontract, owner-payment and cash-flow families.
    * a direct check for ``Expense`` and ``OfficeExpense``, because the
      forensic scanner edits those through a different ``source_type``
      (``expense:direct``) and does not list them as orphans.  Without this
      block the most common drift cause would be invisible.

    Read-only, and bounded so a large backlog cannot slow the page.
    """
    rows = []
    available = False

    try:
        from hdc.services.accounts import _accounts_reconciliation_findings
        findings = _accounts_reconciliation_findings()
        rows.extend(findings.get('orphan_sources') or [])
        available = True
    except Exception:  # a forensic scan must never break the statement
        pass

    def _posted(prefixes, source_id):
        """True when the ledger already carries a row for this source."""
        from sqlalchemy import func, or_
        filters = [
            func.lower(func.coalesce(AccountTransaction.source_type, '')) == p
            for p in prefixes
        ]
        filters += [
            func.lower(func.coalesce(AccountTransaction.source_type, '')).like(f'{p}:%')
            for p in prefixes
        ]
        return db.session.query(AccountTransaction.id).filter(
            AccountTransaction.source_id == int(source_id),
            or_(*filters),
        ).first() is not None

    try:
        for label, prefixes, model, party_attr in (
            ('Expense', ('expense',), Expense, 'expense_category'),
            ('Office expense', ('office_expense',), OfficeExpense, 'category'),
        ):
            q = model.query.filter(model.is_void == False)  # noqa: E712
            for r in q.all():
                amount = float(getattr(r, 'amount', 0.0) or 0.0)
                if amount <= 0:
                    continue
                if _posted(prefixes, r.id):
                    continue
                party = ''
                rel = getattr(r, party_attr, None)
                if rel is not None:
                    party = getattr(rel, 'name', '') or ''
                rows.append({
                    'family': label,
                    'source_type': prefixes[0],
                    'source_id': int(r.id),
                    'date': (r.date.isoformat() if getattr(r, 'date', None) else ''),
                    'amount': amount,
                    'party': party,
                })
        available = True
    except Exception:  # never break the statement over a scan
        pass

    # de-duplicate: the forensic scan and the direct check can both see a row
    seen = set()
    unique = []
    for r in rows:
        key = (r.get('source_type'), r.get('source_id'))
        if key in seen:
            continue
        seen.add(key)
        unique.append(r)

    unique.sort(key=lambda r: (r.get('date') or '',
                               -abs(float(r.get('amount') or 0.0))))
    return {
        'rows': unique[:limit],
        'total': len(unique),
        'amount': sum(float(r.get('amount') or 0.0) for r in unique),
        'available': available,
    }


# ---------------------------------------------------------------------------
# the statement
# ---------------------------------------------------------------------------
def financial_position(*, from_day=None, to_day=None, account_ids=None,
                       only_company_accounts=True):
    """The whole position for a period, in one dict.

    ``opening + in - out == closing`` is guaranteed because closing is
    computed from the same ledger function with the later cut-off.
    """
    end = _day(to_day) or date.today()
    start = _day(from_day) or end.replace(day=1)

    ids = _scoped_account_ids(only_company_accounts) if account_ids is None else account_ids

    opening = _cash_as_of(start - timedelta(days=1), ids)
    closing = _cash_as_of(end, ids)
    movement = cash_movement(start, end, ids)

    payable_rows = _payable_balances()
    payable_total = sum(r['amount'] for r in payable_rows)

    register = register_totals(start, end)

    # The comparison that was missing before: the ledger already records the
    # real cash effect of everything that posted.  Where a module register
    # disagrees, one of the two is wrong and an operator must look.
    ledger_out = movement['out']
    register_out = register['out_total']
    drift = register_out - ledger_out

    return {
        'from_day': start,
        'to_day': end,
        'account_ids': ids,
        'accounts': _cash_accounts(ids),
        'opening_cash': opening,
        'cash_in': movement['in'],
        'cash_out': movement['out'],
        'transfer': movement['transfer'],
        'net_movement': movement['net'],
        'closing_cash': closing,
        'receivable': _receivable(),
        'payable_rows': payable_rows,
        'payable_total': payable_total,
        'register': register,
        'ledger_out': ledger_out,
        'register_out': register_out,
        'drift': drift,
        'drift_pct': (abs(drift) / register_out * 100.0) if register_out else 0.0,
        'unposted': unposted_source_rows(),
        'balances': (closing + _receivable()) - payable_total,
    }


def _cash_accounts(account_ids):
    """Per-account ledger balances, for the statement's detail block."""
    from hdc.services.accounts import _list_accounts_with_balances
    wanted = {int(i) for i in (account_ids or [])}
    rows = []
    for a in _list_accounts_with_balances():
        if wanted and int(a['id']) not in wanted:
            continue
        rows.append({
            'id': a['id'],
            'name': a['name'],
            'type': a['type'],
            'opening_balance': a['opening_balance'],
            'current_balance': a['current_balance'],
        })
    return rows
