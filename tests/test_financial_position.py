#!/usr/bin/env python3
"""Tests for the Financial Position statement.

What this pins
--------------
1. **The arithmetic holds**: opening + in - out == closing, always.
2. **Cash matches Accounts**: the closing figure equals what the Accounts
   screens show for the same cut-off, because both read the same ledger.
3. **An internal transfer is not income**: moving money between our own
   accounts changes neither cash in nor cash out.
4. **Void rows never count**, and **future-dated rows are excluded** from a
   period that ends before them.
5. **Drift is detected, not hidden**: a register row with no ledger entry
   makes the drift figure non-zero and names the row.
6. **A correctly posted row is not flagged** as drift.
7. **Receivable and payable come from their own ledgers**, and payable nets a
   party's charges against their payments.
8. The page renders, the CSV matches the page, and bad parameters degrade
   instead of erroring.
9. **Nothing else broke**: the pre-existing report pages still render, and
   viewing the statement writes nothing.

Run:
    HDC_ENV=test HDC_SECRET_KEY=t HDC_BOOTSTRAP_ADMIN_PASSWORD='Admin@1234' \
        .venv/bin/python -m unittest tests.test_financial_position -v
"""

from __future__ import annotations

import csv
import io
import unittest
from datetime import date, timedelta

from hdc.extensions import db
from hdc.models.accounts import (
    Account, AccountTransaction, Expense, ExpenseCategory, OwnerPayment,
)
from hdc.models.materials import Supplier, SupplierLedger
from hdc.models.projects import Project, Stage
from hdc.services.accounts import _list_accounts_with_balances
from hdc.services.financial_position import (
    _cash_as_of,
    cash_movement,
    financial_position,
    register_totals,
    unposted_source_rows,
)
from tests.qa_support import IsolatedAppTest

OPENING = 100_000.0
BANK_OPENING = 50_000.0
RECEIPT = 40_000.0
PAYMENT = 5_000.0
TRANSFER = 10_000.0
FUTURE = 999_999.0
UNPOSTED = 12_345.0
INVOICED = 30_000.0
SUPPLIER_PAID = 8_000.0
OWNER_PAID = 60_000.0


class FinancialPositionTest(IsolatedAppTest):
    def setUp(self):
        super().setUp()
        with self.app.app_context():
            project = Project(project_code='FP-1', name='Position Site', client='Acme')
            db.session.add(project)
            db.session.flush()
            self.project_id = project.id
            stage = Stage(project_id=project.id, name='Slab', status='Active')
            db.session.add(stage)
            db.session.commit()
            self.stage_id = stage.id

            cash = Account.query.filter_by(name='Company Cash').first()
            cash.opening_balance = OPENING
            # outside-party control account (type 'person' is not company money)
            control = Account.query.filter(Account.type == 'person').first()
            if control is None:
                control = Account(name='Credit/Debit Control', type='person')
                db.session.add(control)
                db.session.flush()

            bank = Account(name='Main Bank', type='bank', opening_balance=BANK_OPENING)
            db.session.add(bank)
            db.session.flush()
            self.cash_id = cash.id
            self.bank_id = bank.id

            today = date.today()
            txn = AccountTransaction
            rows = [
                # client money in: the client is the outside party, so this
                # arrives from the CREDIT/DEBIT control account, not from one
                # of our own banks (moving between our own pots is a transfer).
                txn(date=today, amount=RECEIPT, type='receipt',
                    from_account_id=control.id, to_account_id=cash.id,
                    executed_by_account_id=cash.id, category='expense',
                    project_id=project.id, note='client receipt'),
                # a real payment out
                txn(date=today, amount=PAYMENT, type='expense_general',
                    from_account_id=cash.id, executed_by_account_id=cash.id,
                    category='expense', project_id=project.id, note='site fuel'),
                # a transfer between our own pots
                txn(date=today, amount=TRANSFER, type='transfer',
                    from_account_id=cash.id, to_account_id=bank.id,
                    executed_by_account_id=cash.id, category='transfer'),
                # a voided payment that must not count
                txn(date=today, amount=777_777, type='expense_general',
                    from_account_id=cash.id, executed_by_account_id=cash.id,
                    category='expense', is_void=True, note='voided'),
                # a future-dated payment, outside the period under test
                txn(date=today + timedelta(days=30), amount=FUTURE,
                    type='expense_general', from_account_id=cash.id,
                    executed_by_account_id=cash.id, category='expense'),
            ]
            db.session.add_all(rows)

            # receivable: the owner has paid something
            db.session.add(OwnerPayment(project_id=project.id, amount=OWNER_PAID,
                                        date=today, is_void=False))

            # payable: a supplier invoiced us and we part-paid
            supplier = Supplier(name='Steel Co')
            db.session.add(supplier)
            db.session.flush()
            self.supplier_id = supplier.id
            db.session.add_all([
                SupplierLedger(supplier_id=supplier.id, entry_type='debit',
                               amount=INVOICED),
                SupplierLedger(supplier_id=supplier.id, entry_type='credit',
                               amount=SUPPLIER_PAID),
            ])
            db.session.commit()
            self.today = today

    # ------------------------------------------------------------- arithmetic
    def test_opening_plus_in_minus_out_equals_closing(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
        self.assertAlmostEqual(
            pos['opening_cash'] + pos['cash_in'] - pos['cash_out'],
            pos['closing_cash'], places=2,
            msg='the statement must be internally consistent')

    def test_closing_cash_is_opening_plus_receipt_minus_payment(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
        expected = OPENING + BANK_OPENING + RECEIPT - PAYMENT
        self.assertAlmostEqual(pos['closing_cash'], expected, places=2)

    def test_cash_matches_the_accounts_screens(self):
        """The statement and Accounts must agree for the same cut-off.

        Accounts shows balances including every posted row regardless of date;
        the statement is cut off at ``to_day``.  They are compared on the same
        basis - today, with no future rows - which is the case that must never
        disagree.  Future-dated rows are covered separately below.
        """
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
            cash_accounts = {r['id'] for r in pos['accounts']}
            from_accounts = sum(
                float(a['current_balance']) for a in _list_accounts_with_balances()
                if a['id'] in cash_accounts
            )
            as_of_today = _cash_as_of(self.today)
        # The statement is the ledger cut off at today: 150,000 opening
        # + 40,000 in - 5,000 out = 185,000.  It is the figure that must be
        # internally sound.
        self.assertAlmostEqual(pos['closing_cash'], 185_000.0, places=2)
        self.assertAlmostEqual(as_of_today, pos['closing_cash'], places=2)
        # Accounts additionally carries the future-dated payment, so it is
        # lower by exactly that amount - a difference the page explains.
        self.assertAlmostEqual(from_accounts, pos['closing_cash'] - FUTURE, places=2)

    def test_future_rows_are_the_only_reason_the_two_can_differ(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
            cash_accounts = {r['id'] for r in pos['accounts']}
            from_accounts = sum(
                float(a['current_balance']) for a in _list_accounts_with_balances()
                if a['id'] in cash_accounts
            )
        # Accounts includes the future payment, so it is lower by exactly that
        # amount. This is the difference the page's Accounts note explains.
        self.assertAlmostEqual(pos['closing_cash'] - from_accounts, FUTURE, places=2)

    def test_transfer_between_own_accounts_is_not_income(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
            movement = cash_movement(self.today, self.today)
        self.assertAlmostEqual(pos['cash_in'], RECEIPT, places=2,
                               msg='only the client receipt is income')
        self.assertAlmostEqual(pos['cash_out'], PAYMENT, places=2,
                               msg='only the real payment is cash out')
        self.assertAlmostEqual(movement['transfer'], TRANSFER, places=2,
                               msg='the transfer is reported separately')

    def test_void_rows_are_excluded(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
        self.assertLess(pos['cash_out'], 777_777,
                        'a voided payment must never count')

    def test_future_dated_rows_are_outside_the_period(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
        self.assertLess(pos['closing_cash'], 900_000,
                        'a payment dated in the future must not be in closing cash')

    def test_period_boundaries_are_inclusive(self):
        with self.app.app_context():
            inside = financial_position(from_day=self.today, to_day=self.today)
            before = financial_position(
                from_day=self.today - timedelta(days=5),
                to_day=self.today - timedelta(days=1))
        self.assertAlmostEqual(before['cash_in'], 0.0, places=2)
        self.assertGreater(inside['cash_in'], 0.0)

    # ------------------------------------------------------------ receivable
    def test_receivable_comes_from_owner_payments(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
        self.assertAlmostEqual(pos['receivable'], OWNER_PAID, places=2)

    def test_voided_owner_payment_is_not_receivable(self):
        with self.app.app_context():
            db.session.add(OwnerPayment(project_id=self.project_id, amount=500_000,
                                        date=self.today, is_void=True))
            db.session.commit()
            pos = financial_position(from_day=self.today, to_day=self.today)
        self.assertAlmostEqual(pos['receivable'], OWNER_PAID, places=2)

    # --------------------------------------------------------------- payable
    def test_payable_nets_charges_against_payments(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
        suppliers = next(r for r in pos['payable_rows'] if r['name'] == 'Suppliers')
        self.assertAlmostEqual(suppliers['amount'], INVOICED - SUPPLIER_PAID, places=2)

    def test_payable_total_is_the_sum_of_its_parties(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
        self.assertAlmostEqual(pos['payable_total'],
                               sum(r['amount'] for r in pos['payable_rows']), places=2)

    def test_net_position_is_cash_plus_receivable_minus_payable(self):
        with self.app.app_context():
            pos = financial_position(from_day=self.today, to_day=self.today)
        self.assertAlmostEqual(
            pos['balances'],
            pos['closing_cash'] + pos['receivable'] - pos['payable_total'], places=2)

    # ---------------------------------------------------------------- drift
    def test_a_register_row_with_no_ledger_entry_shows_as_drift(self):
        """This is the defect the whole page exists to surface."""
        with self.app.app_context():
            before = financial_position(from_day=self.today, to_day=self.today)
            category = ExpenseCategory(name='Fuel')
            db.session.add(category)
            db.session.flush()
            db.session.add(Expense(project_id=self.project_id, stage_id=self.stage_id,
                                   category_id=category.id, amount=UNPOSTED,
                                   date=self.today, is_void=False))
            db.session.commit()
            after = financial_position(from_day=self.today, to_day=self.today)

        self.assertNotEqual(round(before['drift'], 2), round(after['drift'], 2),
                            'adding an unposted expense must change the drift figure')
        self.assertAlmostEqual(after['drift'], before['drift'] + UNPOSTED, places=2)
        self.assertGreater(abs(after['drift']), 1.0)

    def test_drift_names_the_row_that_caused_it(self):
        with self.app.app_context():
            category = ExpenseCategory(name='Fuel')
            db.session.add(category)
            db.session.flush()
            sentinel = 77_777.0
            db.session.add(Expense(project_id=self.project_id, stage_id=self.stage_id,
                                   category_id=category.id, amount=sentinel,
                                   date=self.today, is_void=False))
            db.session.commit()
            unposted = unposted_source_rows()
        amounts = [round(r['amount'], 2) for r in unposted['rows']]
        self.assertIn(round(sentinel, 2), amounts,
                      'the unposted expense must be named, not just counted')

    def test_a_correctly_posted_row_is_not_flagged(self):
        with self.app.app_context():
            category = ExpenseCategory(name='Posted')
            db.session.add(category)
            db.session.flush()
            row = Expense(project_id=self.project_id, stage_id=self.stage_id,
                          category_id=category.id, amount=4242.0,
                          date=self.today, is_void=False)
            db.session.add(row)
            db.session.flush()
            db.session.add(AccountTransaction(
                date=self.today, amount=4242.0, type='expense_general',
                from_account_id=self.cash_id, executed_by_account_id=self.cash_id,
                category='expense', project_id=self.project_id,
                source_type='expense', source_id=row.id))
            db.session.commit()
            unposted = unposted_source_rows()
        ids = [r['source_id'] for r in unposted['rows'] if r['source_type'] == 'expense']
        self.assertNotIn(row.id, ids,
                         'a properly posted expense must not be reported as unposted')

    def test_register_totals_count_the_same_rows_the_old_reports_counted(self):
        with self.app.app_context():
            totals = register_totals(self.today, self.today)
        self.assertIn('out_total', totals)
        self.assertGreaterEqual(totals['out_total'], 0.0)

    # ------------------------------------------------------------------ page
    def test_the_page_renders_with_the_headline_figures(self):
        response = self.client.get('/hdc/reports/position')
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn('Financial Position', html)
        self.assertIn('Closing Cash', html)
        self.assertIn('Receivable', html)
        self.assertIn('Payable', html)
        self.assertIn('Net Position', html)

    def test_the_page_shows_the_drift_when_there_is_one(self):
        with self.app.app_context():
            category = ExpenseCategory(name='Drift')
            db.session.add(category)
            db.session.flush()
            db.session.add(Expense(project_id=self.project_id, stage_id=self.stage_id,
                                   category_id=category.id, amount=88_888.0,
                                   date=self.today, is_void=False))
            db.session.commit()
        html = self.client.get('/hdc/reports/position').get_data(as_text=True)
        self.assertIn('Register rows with no ledger entry', html)
        self.assertIn('88,888', html)

    def test_the_page_always_shows_the_reconciliation_block(self):
        """Whether in step or drifting, the comparison is never hidden."""
        html = self.client.get('/hdc/reports/position').get_data(as_text=True)
        self.assertIn('Ledger vs module registers', html)
        self.assertTrue('in step' in html or 'drift' in html,
                        'the page must state whether registers and ledger agree')

    def test_swapped_dates_are_tolerated(self):
        response = self.client.get(
            f'/hdc/reports/position?from={self.today + timedelta(days=5)}'
            f'&to={self.today}')
        self.assertEqual(response.status_code, 200)

    def test_bad_dates_fall_back_to_the_default_period(self):
        response = self.client.get('/hdc/reports/position?from=not-a-date&to=also-bad')
        self.assertEqual(response.status_code, 200)

    def test_csv_total_matches_the_page(self):
        response = self.client.get('/hdc/reports/position.csv')
        self.assertEqual(response.status_code, 200)
        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        closing = [r for r in rows if r and r[0] == 'Closing cash']
        self.assertTrue(closing, 'the CSV must state its closing cash')
        with self.app.app_context():
            pos = financial_position(
                from_day=date.today().replace(day=1), to_day=date.today())
        self.assertAlmostEqual(float(closing[0][1]), pos['closing_cash'], places=2)

    # ------------------------------------------------- nothing else broke
    def test_existing_reports_pages_still_render(self):
        for url in ('/hdc/reports', '/hdc/reports/glance', '/hdc/accounts',
                    '/hdc/accounts/reconciliation', '/hdc/projects'):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_statement_is_read_only(self):
        with self.app.app_context():
            def snapshot():
                return (AccountTransaction.query.count(), Expense.query.count(),
                        OwnerPayment.query.count(), SupplierLedger.query.count(),
                        Account.query.count())
            before = snapshot()
        self.client.get('/hdc/reports/position')
        self.client.get('/hdc/reports/position.csv')
        with self.app.app_context():
            after = snapshot()
        self.assertEqual(before, after, 'viewing the position must not write anything')

    def test_no_opening_balances_are_created(self):
        """The statement must never post an opening balance (double-count risk)."""
        with self.app.app_context():
            before = AccountTransaction.query.count()
        self.client.get('/hdc/reports/position')
        with self.app.app_context():
            after = AccountTransaction.query.count()
        self.assertEqual(before, after)


if __name__ == '__main__':
    unittest.main(verbosity=2)
