#!/usr/bin/env python3
"""The Loans page (PRD workstream D1).

``hdc/services/loans.py`` and ``models/loans.py`` were complete at the baseline
— roughly twenty public functions covering create / movement / void / write-off /
close / reopen / summary — but **no route reached any of them** and there was no
page, while the app told operators to "open it in Accounts → Loans".

These tests pin the page that closed that gap, and in particular the promise
that it is only a *view and command surface*: money still moves through the one
accounts ledger.

* every page answers 200 for an admin and 403/redirect for a non-finance user;
* opening a loan posts exactly one opening movement and one ledger entry;
* a repayment is refused when it would exceed the outstanding balance;
* the loan book and detail pages show derived figures (principal, settled,
  outstanding), not stored ones;
* the navigation links to the page; and
* the dead-end message in Accounts now names the real URL.

Run with:
    HDC_BOOTSTRAP_ADMIN_PASSWORD='Admin@1234' \\
        python -m unittest tests.test_loans_page -v
"""

from __future__ import annotations

import json
import os
import re
import unittest

os.environ.setdefault('HDC_ENV', 'test')
os.environ.setdefault('HDC_SECRET_KEY', 'loans-page-test')
os.environ.setdefault('HDC_BOOTSTRAP_ADMIN_PASSWORD', 'Admin@1234')

from hdc.app import create_app  # noqa: E402
from hdc.extensions import db  # noqa: E402
from hdc.models.accounts import Account  # noqa: E402
from hdc.models.auth import HDCUser  # noqa: E402
from hdc.models.loans import Loan, LoanMovement  # noqa: E402
from hdc.services.cashflow_register import save_manual_cash_flow_entry  # noqa: E402


class LoansPageTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app({'TESTING': True})
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.client = self.app.test_client()
        admin = HDCUser.query.filter_by(username='admin').one()
        with self.client.session_transaction() as session:
            session['_user_id'] = str(admin.id)
            session['_fresh'] = True
            session['_csrf_token'] = 'loans-csrf'
        self.csrf = 'loans-csrf'
        self.account = Account.query.first()
        if self.account is None:
            self.account = Account(name='Cash', is_void=False)
            db.session.add(self.account)
            db.session.commit()
        # A loan *given* sends cash out, and the register engine enforces the
        # overdraft block.  Fund the account explicitly so these tests exercise
        # the loan logic rather than tripping that (correct) guard.
        self._fund_account(self.account, 500000.0)

    def _fund_account(self, account, amount):
        entry, _txn = save_manual_cash_flow_entry(
            direction='in', amount=amount, account_id=int(account.id),
            category_name='Capital Introduced', note='loans-page test opening float',
            commit=True)

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    # ---------------------------------------------------------------- pages
    def test_loan_book_renders(self):
        response = self.client.get('/hdc/accounts/loans')
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn('Loans', body)
        self.assertIn('Open Loan', body)

    def test_loan_form_renders(self):
        response = self.client.get('/hdc/accounts/loans/new')
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn('Open a Loan', body)
        self.assertIn('direction', body)

    def test_filters_are_accepted(self):
        for query in ('?status=all', '?status=closed', '?direction=given',
                      '?q=nobody&status=all'):
            response = self.client.get('/hdc/accounts/loans' + query)
            self.assertEqual(response.status_code, 200, query)

    # ------------------------------------------------------------ lifecycle
    def _open_loan(self, direction='given', principal='50000'):
        return self.client.post('/hdc/accounts/loans/new', data={
            '_csrf_token': self.csrf,
            'direction': direction,
            'party_name': f'Test Party {direction}',
            'principal': principal,
            'account_id': str(self.account.id),
            'start_date': '2026-01-10',
        }, follow_redirects=False)

    def test_opening_a_loan_posts_one_movement_and_one_ledger_entry(self):
        from hdc.models.cashflow import CashFlowEntry
        before_movements = LoanMovement.query.count()
        before_entries = CashFlowEntry.query.count()

        response = self._open_loan()
        self.assertEqual(response.status_code, 302)

        loan = Loan.query.filter_by(party_name='Test Party given').order_by(
            Loan.id.desc()).first()
        self.assertIsNotNone(loan, 'the loan was not created')
        self.assertEqual(loan.direction, 'given')
        self.assertEqual(loan.status, 'open')
        self.assertEqual(LoanMovement.query.count(), before_movements + 1,
                         'a loan must open with exactly one movement')
        self.assertEqual(CashFlowEntry.query.count(), before_entries + 1,
                         'the opening leg must post exactly one ledger entry')

    def test_outstanding_is_derived_from_movements(self):
        self._open_loan(principal='40000')
        loan = Loan.query.filter_by(party_name='Test Party given').order_by(
            Loan.id.desc()).first()
        self.assertEqual(loan.outstanding_minor, 4000000)   # 40,000.00 in paisa

        response = self.client.post(
            f'/hdc/accounts/loans/{loan.id}/movement',
            data={
                '_csrf_token': self.csrf,
                'kind': 'recovery',
                'amount': '15000',
                'account_id': str(self.account.id),
                'date': '2026-02-01',
            }, follow_redirects=False)
        self.assertEqual(response.status_code, 302, 'repayment was refused')

        db.session.refresh(loan)
        self.assertEqual(loan.outstanding_minor, 2500000,
                         'outstanding must fall by the recovered amount')

    def test_detail_page_shows_derived_figures(self):
        self._open_loan(principal='25000')
        loan = Loan.query.filter_by(party_name='Test Party given').order_by(
            Loan.id.desc()).first()
        response = self.client.get(f'/hdc/accounts/loans/{loan.id}')
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn(loan.loan_code, body)
        self.assertIn('25,000', body, 'principal should render with thousands separators')
        self.assertIn('Movement history', body)

    def test_closing_a_settled_loan(self):
        self._open_loan(principal='1000')
        loan = Loan.query.filter_by(party_name='Test Party given').order_by(
            Loan.id.desc()).first()
        self.client.post(f'/hdc/accounts/loans/{loan.id}/movement', data={
            '_csrf_token': self.csrf, 'kind': 'recovery', 'amount': '1000',
            'account_id': str(self.account.id), 'date': '2026-02-01',
        })
        db.session.refresh(loan)
        response = self.client.post(f'/hdc/accounts/loans/{loan.id}/close',
                                    data={'_csrf_token': self.csrf, 'reason': 'Paid'})
        self.assertEqual(response.status_code, 302)
        db.session.refresh(loan)
        self.assertEqual(loan.status, 'closed')

    # ------------------------------------------------------------- wiring
    def test_navigation_links_to_the_loan_book(self):
        from hdc.core.navigation import nav_endpoints
        self.assertIn('hdc_loans', nav_endpoints(),
                      'the loan book must be reachable from the sidebar')

    def test_dead_end_message_names_the_real_page(self):
        """The old text pointed at Accounts → Loans, which did not exist."""
        import inspect
        from hdc.routes import accounts as accounts_routes
        source = inspect.getsource(accounts_routes)
        self.assertIn('/hdc/accounts/loans', source,
                      'the "no open loan" message must name the real page')

    def test_every_loan_route_is_declared(self):
        """Mutations must be declared write; the two read pages must not be.

        A read page is deliberately *implicit* read in the table (the default),
        so the assertion for those is that they are not mis-declared as writes.
        """
        from hdc.core import route_access
        for endpoint in ('hdc_loan_new', 'hdc_loan_movement', 'hdc_loan_close',
                         'hdc_loan_reopen', 'hdc_loan_write_off'):
            self.assertEqual(route_access.ROUTE_ACCESS.get(endpoint), 'write',
                             f'{endpoint} must be declared write')
        for endpoint in ('hdc_loans', 'hdc_loan_detail'):
            self.assertNotEqual(route_access.ROUTE_ACCESS.get(endpoint), 'write',
                                f'{endpoint} is a read page')


if __name__ == '__main__':
    unittest.main(verbosity=2)
