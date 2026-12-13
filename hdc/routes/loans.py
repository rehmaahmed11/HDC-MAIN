"""HDC routes: Loans (part of the Accounts section).

    /hdc/accounts/loans                     the loan book (all, open, closed, void)
    /hdc/accounts/loans/new                 open a loan (taken or given)
    /hdc/accounts/loans/<id>                one loan: schedule, movements, actions
    /hdc/accounts/loans/<id>/movement       record a repayment / recovery / drawdown
    /hdc/accounts/loans/<id>/close          close a settled loan
    /hdc/accounts/loans/<id>/reopen         reopen a closed loan
    /hdc/accounts/loans/<id>/write-off      write the balance off
    /hdc/accounts/loans/<id>/void           void a loan entered in error

**Why this page exists.** ``hdc/services/loans.py`` and ``models/loans.py`` were
complete and documented at the baseline — roughly twenty public functions
covering creation, movements, void/restore, write-off, close/reopen and
summary — but **no route reached any of them**, and there was no page.  The app
nonetheless told operators to *"open it in Accounts → Loans"* when a repayment
arrived against no open loan, which was a dead end.  This module closes that gap
(PRD workstream D1).

**Money still moves one way only.** Nothing here creates a ledger row itself.
Every money movement calls ``hdc.services.loans``, which posts through the Cash
Flow register engine using the matching loan category — so the day lock, the
overdraft block, the idempotency guard, the audit trail and the derived balances
all apply exactly as they do everywhere else.  Delete this module and the
accounts ledger would be unchanged.

The four existing transaction types (``loan_taken``, ``loan_given``,
``loan_repayment``, ``loan_recovery``) keep working exactly as before; this page
is an additional way in, not a replacement.
"""

from datetime import date

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from hdc.extensions import _money_write_required, db
from hdc.models.accounts import Account
from hdc.services.loans import (
    LOAN_DIRECTIONS,
    add_movement,
    close_loan,
    create_loan,
    loan_detail,
    loan_rows,
    loan_summary,
    movement_row,
    reopen_loan,
    write_off,
)


def _account_options():
    """Live cash / bank accounts for the "money moved through" picker."""
    return (Account.query
            .filter(Account.is_void.is_(False))
            .order_by(Account.name.asc())
            .all())


def _actor():
    return getattr(current_user, 'username', None) or 'system'


def _money(value):
    """'12,500' / '12500.50' -> 12500.5 (blank -> 0.0)."""
    try:
        return float(str(value or '0').replace(',', '').replace(' ', '') or 0)
    except (TypeError, ValueError):
        return 0.0


def _search_filters():
    return {
        'search': (request.args.get('q') or '').strip(),
        'direction': (request.args.get('direction') or '').strip().lower(),
        'status': (request.args.get('status') or 'open').strip().lower(),
    }


def register(app):
    """Register the Loans pages."""

    # ------------------------------------------------------------------
    # the loan book
    # ------------------------------------------------------------------
    @app.route('/hdc/accounts/loans')
    @login_required
    def hdc_loans():
        flt = _search_filters()
        if flt['status'] not in ('open', 'closed', 'void', 'all'):
            flt['status'] = 'open'
        rows = loan_rows(search=flt['search'], direction=flt['direction'],
                         status=flt['status'])
        return render_template(
            'accounts/loans.html',
            loans=rows,
            summary=loan_summary(),
            flt=flt,
            directions=LOAN_DIRECTIONS,
            today=date.today(),
        )

    # ------------------------------------------------------------------
    # open a loan
    # ------------------------------------------------------------------
    @app.route('/hdc/accounts/loans/new', methods=['GET', 'POST'])
    @login_required
    @_money_write_required()
    def hdc_loan_new():
        form = {}
        if request.method == 'POST':
            form = {key: (request.form.get(key) or '').strip() for key in (
                'direction', 'party_name', 'party_type', 'phone', 'principal',
                'start_date', 'due_date', 'interest_rate', 'purpose', 'note',
                'reference', 'account_id',
            )}
            try:
                loan, _entry = create_loan(
                    direction=form['direction'],
                    party_name=form['party_name'],
                    principal=_money(form['principal']),
                    account_id=request.form.get('account_id', type=int),
                    start_date=form['start_date'] or None,
                    due_date=form['due_date'] or None,
                    party_type=form['party_type'] or None,
                    phone=form['phone'] or None,
                    interest_rate=form['interest_rate'] or None,
                    purpose=form['purpose'] or None,
                    note=form['note'] or None,
                    reference=form['reference'] or None,
                    actor=_actor(),
                )
            except ValueError as exc:
                flash(str(exc), 'danger')
                return render_template('accounts/loan_form.html', form=form,
                                       accounts=_account_options(),
                                       directions=LOAN_DIRECTIONS)
            flash(f'Loan {loan.loan_code} opened and posted to Accounts.', 'success')
            return redirect(url_for('hdc_loan_detail', loan_id=loan.id))

        return render_template('accounts/loan_form.html', form=form,
                               accounts=_account_options(),
                               directions=LOAN_DIRECTIONS)

    # ------------------------------------------------------------------
    # one loan
    # ------------------------------------------------------------------
    @app.route('/hdc/accounts/loans/<int:loan_id>')
    @login_required
    def hdc_loan_detail(loan_id):
        from hdc.models.loans import Loan
        loan = db.session.get(Loan, int(loan_id))
        if loan is None:
            flash('That loan no longer exists.', 'danger')
            return redirect(url_for('hdc_loans'))
        return render_template(
            'accounts/loan_detail.html',
            loan=loan_detail(loan),
            accounts=_account_options(),
            today=date.today(),
        )

    # ------------------------------------------------------------------
    # movements
    # ------------------------------------------------------------------
    @app.route('/hdc/accounts/loans/<int:loan_id>/movement', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_loan_movement(loan_id):
        from hdc.models.loans import Loan
        loan = db.session.get(Loan, int(loan_id))
        if loan is None:
            flash('That loan no longer exists.', 'danger')
            return redirect(url_for('hdc_loans'))
        kind = (request.form.get('kind') or '').strip().lower()
        amount = _money(request.form.get('amount'))
        principal = request.form.get('principal_amount')
        interest = request.form.get('interest_amount')
        try:
            entry = add_movement(
                loan,
                kind=kind,
                amount=amount,
                principal_amount=_money(principal) if principal not in (None, '') else None,
                interest_amount=_money(interest) if interest not in (None, '') else None,
                account_id=request.form.get('account_id', type=int),
                day=(request.form.get('date') or '').strip() or None,
                reference=(request.form.get('reference') or '').strip() or None,
                note=(request.form.get('note') or '').strip() or None,
                actor=_actor(),
            )
        except ValueError as exc:
            flash(str(exc), 'danger')
            return redirect(url_for('hdc_loan_detail', loan_id=loan.id))
        # ``add_movement`` returns the Cash Flow entry it posted (the loan entry
        # is already linked to it), so label the movement from the request.
        _labels = {'repayment': 'Repayment', 'recovery': 'Recovery',
                   'disbursement': 'Disbursement'}
        flash(f'{_labels.get(kind, "Movement")} of {amount:,.2f} recorded and posted '
              f'to Accounts (entry #{entry.id}).', 'success')
        return redirect(url_for('hdc_loan_detail', loan_id=loan.id))

    # ------------------------------------------------------------------
    # life cycle
    # ------------------------------------------------------------------
    @app.route('/hdc/accounts/loans/<int:loan_id>/close', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_loan_close(loan_id):
        from hdc.models.loans import Loan
        loan = db.session.get(Loan, int(loan_id))
        if loan is None:
            flash('That loan no longer exists.', 'danger')
            return redirect(url_for('hdc_loans'))
        try:
            close_loan(loan, reason=(request.form.get('reason') or '').strip() or None,
                       actor=_actor())
        except ValueError as exc:
            flash(str(exc), 'danger')
        else:
            flash('Loan closed.', 'success')
        return redirect(url_for('hdc_loan_detail', loan_id=loan.id))

    @app.route('/hdc/accounts/loans/<int:loan_id>/reopen', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_loan_reopen(loan_id):
        from hdc.models.loans import Loan
        loan = db.session.get(Loan, int(loan_id))
        if loan is None:
            flash('That loan no longer exists.', 'danger')
            return redirect(url_for('hdc_loans'))
        try:
            reopen_loan(loan, actor=_actor())
        except ValueError as exc:
            flash(str(exc), 'danger')
        else:
            flash('Loan reopened.', 'success')
        return redirect(url_for('hdc_loan_detail', loan_id=loan.id))

    @app.route('/hdc/accounts/loans/<int:loan_id>/write-off', methods=['POST'])
    @login_required
    @_money_write_required()
    def hdc_loan_write_off(loan_id):
        from hdc.models.loans import Loan
        loan = db.session.get(Loan, int(loan_id))
        if loan is None:
            flash('That loan no longer exists.', 'danger')
            return redirect(url_for('hdc_loans'))
        amount = request.form.get('amount')
        try:
            write_off(loan,
                      amount=_money(amount) if amount not in (None, '') else None,
                      reason=(request.form.get('reason') or '').strip() or None,
                      actor=_actor())
        except ValueError as exc:
            flash(str(exc), 'danger')
        else:
            flash('Amount written off.', 'success')
        return redirect(url_for('hdc_loan_detail', loan_id=loan.id))
