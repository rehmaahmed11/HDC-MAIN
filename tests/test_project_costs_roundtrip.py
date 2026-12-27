#!/usr/bin/env python3
"""Roundtrip test for Project -> Costs.

"Roundtrip" here means: put real money into the app the way an operator does,
then prove the new Costs tab reports exactly that money - and that all three
views agree with each other and with the numbers the rest of the app already
shows.

What this pins
--------------
1. An expense created through the real ``POST /hdc/expenses`` form shows up on
   the Costs tab at the right amount (the true roundtrip: form in, page out).
2. Each of the four cost heads reaches the page at its exact amount.
3. The three views reconcile: by-item == by-entry == by-stage == the Actual
   Cost KPI == ``_aggregate_stage_costs`` for the same stage.
4. Grouping is right: the same material bought twice becomes ONE row with the
   combined quantity.
5. A voided record never contributes cost.
6. A material return (negative) reduces the total rather than adding to it.
7. Drilling into an item shows exactly its own entries, summing to its row.
8. Filters are honoured; a swapped date range is tolerated, not an error.
9. The CSV total equals the page total.
10. Nothing else broke: project detail, stage ledger, cost entries and the
    shared section nav all still render, and viewing the tab writes nothing.

Run:
    HDC_ENV=test HDC_SECRET_KEY=t HDC_BOOTSTRAP_ADMIN_PASSWORD='Admin@1234' \
        .venv/bin/python -m unittest tests.test_project_costs_roundtrip -v
"""

from __future__ import annotations

import csv
import io
import re
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from hdc.extensions import db
from hdc.models.accounts import Account, Expense, ExpenseCategory
from hdc.models.materials import Material, MaterialV2, Purchase, UsageLogV2
from hdc.models.projects import Project, Stage
from hdc.models.subcontract import SubcontractPayment, Subcontractor
from hdc.models.workforce import TimeEntry, Worker
from hdc.services.aggregation import _aggregate_stage_costs
from hdc.services.project_costs import (
    project_cost_summary,
    project_entries,
    project_items,
    project_stages,
)
from tests.qa_support import IsolatedAppTest

# the exact money we plant
LABOUR_A = 12000.0
LABOUR_B = 8000.0
STEEL_1 = 30000.0
STEEL_2 = 20000.0
CEMENT = 15000.0
RETURN = -2000.0
EXPENSE_FORM = 7500.0      # created through the real form
EXPENSE_ORM = 5000.0       # created directly
SUBCON = 40000.0
VOIDED = 987654.0          # must never appear anywhere


class ProjectCostsRoundtripTest(IsolatedAppTest):
    def test_cost_print_controls_and_context(self):
        for view in ('item', 'entry', 'stage'):
            response = self.client.get(f'/hdc/projects/{self.project_id}/costs?view={view}&date_from=2024-01-01')
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'Print / PDF', response.data)
            self.assertIn(b'2024-01-01', response.data)
            self.assertIn(b'pc-stage-panel.collapse', response.data)
        for head in ('labour', 'material', 'expense'):
            response = self.client.get(f'/hdc/cost-entries/project/{self.project_id}/{head}')
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'Print / PDF', response.data)
            self.assertIn(b'cost-print-heading', response.data)

    def setUp(self):
        super().setUp()
        with self.app.app_context():
            project = Project(project_code='RT-1', name='Roundtrip Site',
                              client='Roundtrip Client')
            db.session.add(project)
            db.session.flush()
            self.project_id = project.id
            self.stage_a = Stage(project_id=project.id, name='Slab', status='Active')
            self.stage_b = Stage(project_id=project.id, name='Finishing', status='Active')
            db.session.add_all([self.stage_a, self.stage_b])
            db.session.commit()
            self.stage_a_id = self.stage_a.id
            self.stage_b_id = self.stage_b.id

            self._plant_direct_records()

            # --- the genuine roundtrip: money entered through the real form ---
            # The expense form posts to unified accounts and refuses to
            # overdraw, so a funded company account is part of the fixture -
            # exactly the state a real site would be in before spending.
            # top up the treasury account the app already created on boot
            treasury = Account.query.filter(
                Account.type.in_(('company', 'cash')), Account.auto_generated.isnot(True)
            ).first() or Account.query.filter(Account.type == 'company').first()
            if treasury is None:
                treasury = Account(name='Company Cash', type='company')
                db.session.add(treasury)
            treasury.opening_balance = 1_000_000.0
            category = ExpenseCategory(name='Site Utilities')
            db.session.add(category)
            db.session.commit()
            self.form('/hdc/expenses',
                      project_id=self.project_id,
                      stage_id=self.stage_a_id,
                      date=date.today().isoformat(),
                      item_category_id=category.id,
                      item_amount=f'{EXPENSE_FORM:.2f}',
                      item_remarks='Roundtrip form entry')

    # ------------------------------------------------------------------ setup
    def _plant_direct_records(self):
        """Records written by the modules that own them, in their own shape."""
        today = date.today()
        worker = Worker(worker_code='RT-W1', name='Roundtrip Worker')
        db.session.add(worker)
        db.session.flush()

        for stage_id, amount, day in ((self.stage_a_id, LABOUR_A, today),
                                      (self.stage_b_id, LABOUR_B,
                                       today - timedelta(days=5))):
            start = datetime.combine(day, datetime.min.time()) + timedelta(hours=8)
            db.session.add(TimeEntry(
                worker_id=worker.id, project_id=self.project_id, stage_id=stage_id,
                check_in=start, check_out=start + timedelta(hours=10),
                hours=10.0, overtime=0.0, wage_calculated=amount,
                is_void=False,
            ))

        # a VOIDED time entry that must be ignored entirely
        start = datetime.combine(today, datetime.min.time()) + timedelta(hours=8)
        db.session.add(TimeEntry(
            worker_id=worker.id, project_id=self.project_id, stage_id=self.stage_a_id,
            check_in=start, check_out=start + timedelta(hours=1),
            hours=1.0, wage_calculated=VOIDED, is_void=True,
        ))

        # SAME material bought twice -> must group into ONE item row
        material = Material(name='Steel Bar 12mm', unit='kg')
        db.session.add(material)
        db.session.flush()
        for amount, qty, rate, day in ((STEEL_1, 100.0, 300.0, today),
                                       (STEEL_2, 100.0, 200.0,
                                        today - timedelta(days=3))):
            db.session.add(Purchase(
                project_id=self.project_id, stage_id=self.stage_a_id,
                material_id=material.id, entry_type='purchase',
                qty=qty, rate=rate, total=amount, date=day,
            ))

        # a return (negative) that must reduce the total
        db.session.add(Purchase(
            project_id=self.project_id, stage_id=self.stage_a_id,
            material_id=material.id, entry_type='return',
            qty=-10.0, rate=200.0, total=RETURN, date=today,
        ))

        # site usage of a different material
        cement = MaterialV2(name='Cement OPC', unit='bags')
        db.session.add(cement)
        db.session.flush()
        db.session.add(UsageLogV2(
            material_id=cement.id, project_id=self.project_id,
            stage_id=self.stage_b_id, quantity=300.0, cost=CEMENT,
            date=today, is_void=False,
        ))

        # a direct expense (the form already created another one)
        db.session.add(Expense(project_id=self.project_id, stage_id=self.stage_a_id,
                               amount=EXPENSE_ORM, is_void=False))

        sub = Subcontractor(name='Roundtrip Steel Works', project_id=self.project_id,
                            stage_id=self.stage_a_id, lump_sum_amount=SUBCON)
        db.session.add(sub)
        db.session.flush()
        db.session.add(SubcontractPayment(subcontractor_id=sub.id,
                                          stage_id=self.stage_a_id,
                                          amount=SUBCON, is_void=False))
        db.session.commit()

    # ---------------------------------------------------------------- helpers
    def _get(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, f'{path} did not render')
        return response.get_data(as_text=True)

    def _expected_total(self):
        return (LABOUR_A + LABOUR_B + STEEL_1 + STEEL_2 + CEMENT + RETURN
                + EXPENSE_FORM + EXPENSE_ORM + SUBCON)

    def _money(self, html):
        """Every thousands-separated number on the page, as floats."""
        return [float(v.replace(',', ''))
                for v in re.findall(r'\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b', html)]

    # ------------------------------------------- the true roundtrip (form)
    def test_expense_entered_through_the_form_appears_on_the_costs_tab(self):
        self.app.app_context().push()
        created = Expense.query.filter_by(remarks='Roundtrip form entry').one()
        self.assertAlmostEqual(created.amount, EXPENSE_FORM, places=2)

        html = self._get(f'/hdc/projects/{self.project_id}/costs?view=entry')
        self.assertIn(f'EXP#{created.id}', html,
                      'the expense created through the form must be listed')
        self.assertIn('Roundtrip form entry', html)
        summary = project_cost_summary(
            Project.query.get(self.project_id))['actual_cost']
        self.assertAlmostEqual(summary, self._expected_total(), places=2)

    # ------------------------------------------------------- service level
    def test_every_cost_head_reaches_the_summary(self):
        with self.app.app_context():
            summary = project_cost_summary(Project.query.get(self.project_id))
        self.assertAlmostEqual(summary['actual_cost'], self._expected_total(), places=2)
        heads = summary['head_totals']
        self.assertAlmostEqual(heads['labour'], LABOUR_A + LABOUR_B, places=2)
        self.assertAlmostEqual(heads['material'],
                               STEEL_1 + STEEL_2 + CEMENT + RETURN, places=2)
        self.assertAlmostEqual(heads['expense'], EXPENSE_FORM + EXPENSE_ORM, places=2)
        self.assertAlmostEqual(heads['subcontract'], SUBCON, places=2)

    def test_voided_records_are_excluded(self):
        with self.app.app_context():
            data = project_entries(self.project_id)
        amounts = [round(r['amount'], 2) for r in data['rows']]
        self.assertNotIn(round(VOIDED, 2), amounts,
                         'a voided time entry must never contribute cost')
        self.assertAlmostEqual(data['grand_total'], self._expected_total(), places=2)

    def test_the_three_views_reconcile(self):
        with self.app.app_context():
            entries = project_entries(self.project_id)['grand_total']
            items = project_items(self.project_id)['grand_total']
            stages = project_stages(self.project_id)['project_total']
            summary = project_cost_summary(Project.query.get(self.project_id))['actual_cost']
        for label, value in (('entries', entries), ('items', items),
                             ('stages', stages), ('summary', summary)):
            self.assertAlmostEqual(
                value, self._expected_total(), places=2,
                msg=f'the {label} view disagrees with the planted total')

    def test_stage_totals_match_the_existing_aggregation_service(self):
        """The whole point: the tab must not invent its own arithmetic."""
        with self.app.app_context():
            existing = _aggregate_stage_costs([self.stage_a_id, self.stage_b_id])
            ours = {st['id']: st for st in project_stages(self.project_id)['stages']}
            for stage_id in (self.stage_a_id, self.stage_b_id):
                self.assertAlmostEqual(
                    ours[stage_id]['total'], existing[stage_id]['total'], places=2,
                    msg=f'stage {stage_id} total disagrees with _aggregate_stage_costs')
                for head in ('labour', 'material', 'expense', 'subcontract'):
                    self.assertAlmostEqual(
                        ours[stage_id]['head_totals'][head], existing[stage_id][head],
                        places=2, msg=f'stage {stage_id} {head} disagrees')

    def test_stage_filters_match_entries_and_csv_including_unassigned(self):
        with self.app.app_context():
            db.session.add(Expense(project_id=self.project_id, stage_id=None,
                                   amount=321, is_void=False))
            db.session.commit()
            combinations = ((None, None), (None, 'material'), (None, 'expense'),
                            (self.stage_a_id, 'material'), (self.stage_b_id, 'labour'),
                            (999999, 'expense'))
            for stage_id, head in combinations:
                with self.subTest(stage=stage_id, head=head):
                    stages = project_stages(self.project_id, stage_id=stage_id, head=head)
                    entries = project_entries(self.project_id, stage_id=stage_id, head=head)
                    self.assertAlmostEqual(stages['project_total'], entries['grand_total'])
                    if stage_id is not None:
                        self.assertEqual(stages['unassigned_count'], 0)
                        self.assertTrue(all(s['id'] == stage_id for s in stages['stages']))
                    query = f'view=stage&stage_id={stage_id or ""}&head={head or ""}'
                    html = self._get(f'/hdc/projects/{self.project_id}/costs?{query}')
                    summary = html.split('Filtered total (', 1)[1].split('</div></div>', 1)[0]
                    self.assertIn(f"{stages['project_total']:,.0f}", summary)
                    if stage_id == self.stage_a_id:
                        self.assertIn('Slab', html)
                        self.assertNotIn('id="pc-stage-%s"' % self.stage_b_id, html)
                    response = self.client.get(f'/hdc/projects/{self.project_id}/costs.csv?{query}')
                    csv_rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
                    self.assertAlmostEqual(float(csv_rows[-1][-1]), stages['project_total'])

    def test_stage_date_filter_matches_entries(self):
        with self.app.app_context():
            start = date.today() - timedelta(days=1)
            filtered = project_stages(self.project_id, head='material', date_from=start)
            entries = project_entries(self.project_id, head='material', date_from=start)
            self.assertAlmostEqual(filtered['project_total'], entries['grand_total'])

    def test_same_material_groups_into_one_item(self):
        with self.app.app_context():
            data = project_items(self.project_id)
        steel = [i for i in data['rows'] if i['name'] == 'Steel Bar 12mm']
        self.assertEqual(len(steel), 1, 'the same material must be one row, not two')
        item = steel[0]
        self.assertEqual(item['entry_count'], 3, '2 purchases + 1 return')
        self.assertAlmostEqual(item['amount'], STEEL_1 + STEEL_2 + RETURN, places=2)
        self.assertAlmostEqual(item['quantity'], 190.0, places=2)  # 100 + 100 - 10

    def test_net_average_weights_quantity_and_subtracts_return(self):
        with self.app.app_context():
            item = next(i for i in project_items(self.project_id)['rows']
                        if i['name'] == 'Steel Bar 12mm')
            stage = next(s for s in project_stages(self.project_id)['stages']
                         if s['id'] == self.stage_a_id)
            stage_item = next(i for i in stage['rows'] if i['name'] == item['name'])
        self.assertAlmostEqual(item['avg_rate'], 48000 / 190)
        self.assertAlmostEqual(stage_item['avg_rate'], 48000 / 190)

    def test_same_name_different_materials_are_not_combined(self):
        with self.app.app_context():
            for unit, amount in [('bags', 1200), ('kg', 2400)]:
                material = Material(name='Steel Bar 12mm', unit=unit)
                db.session.add(material)
                db.session.flush()
                db.session.add(Purchase(project_id=self.project_id, stage_id=self.stage_a_id,
                                        material_id=material.id, entry_type='purchase',
                                        qty=10, rate=amount / 10, total=amount, date=date.today()))
            db.session.commit()
            items = [i for i in project_items(self.project_id)['rows']
                     if i['name'] == 'Steel Bar 12mm']
        self.assertEqual(len(items), 3)  # Includes a different material with the same unit.
        self.assertEqual(len({i['key'] for i in items}), 3)
        for item in items:
            html = self._get(f'/hdc/projects/{self.project_id}/costs?view=item&item={item["key"]}')
            self.assertEqual(html.count('PUR#'), item['entry_count'])
        # A legacy name-only bookmark must not merge multiple groups.
        html = self._get(f'/hdc/projects/{self.project_id}/costs?view=item&item=material::Steel%20Bar%2012mm')
        self.assertIn('That item has no entries in the current filter', html)

    def test_average_uses_quantity_not_number_of_entries(self):
        from hdc.services.project_costs import _entry
        rows = [_entry(head='material', dt=None, stage_id=None, stage_name=None,
                       source='Test', details='', qty=qty, unit='kg', amount=amount, ref='test')
                for qty, amount in ((1, 100), (9, 1800))]
        data = {'rows': rows, 'grand_total': 1900, 'head_totals': {}, 'entry_count': 2}
        with patch('hdc.services.project_costs.project_entries', return_value=data):
            self.assertEqual(project_items(self.project_id)['rows'][0]['avg_rate'], 190)

    def test_no_average_when_quantity_zero_or_cost_unquantified(self):
        from hdc.services.project_costs import _entry
        def row(qty, amount):
            return _entry(head='material', dt=None, stage_id=None, stage_name=None,
                          source='Test', details='', qty=qty, unit='kg', amount=amount, ref='test')
        for rows in ([row(10, 100), row(-10, -100)],
                     [row(10, 100), row(0, 50)],
                     [row(10, 100), row(None, 50)]):
            data = {'rows': rows, 'grand_total': sum(r['impact'] for r in rows),
                    'head_totals': {}, 'entry_count': len(rows)}
            with patch('hdc.services.project_costs.project_entries', return_value=data):
                self.assertIsNone(project_items(self.project_id)['rows'][0]['avg_rate'])

    def test_item_shares_sum_to_one_hundred_percent(self):
        with self.app.app_context():
            data = project_items(self.project_id)
        self.assertAlmostEqual(sum(i['share_pct'] for i in data['rows']), 100.0, places=4)

    def test_return_reduces_rather_than_increases_the_total(self):
        with self.app.app_context():
            data = project_items(self.project_id)
        steel = next(i for i in data['rows'] if i['name'] == 'Steel Bar 12mm')
        self.assertLess(steel['amount'], STEEL_1 + STEEL_2,
                        'a return must reduce the material total')

    def test_stage_breakdown_adds_up(self):
        with self.app.app_context():
            data = project_stages(self.project_id)
        per_stage = sum(st['total'] for st in data['stages'])
        self.assertAlmostEqual(per_stage + data['unassigned_total'],
                               data['project_total'], places=2)
        self.assertAlmostEqual(data['project_total'], self._expected_total(), places=2)
        slab = next(st for st in data['stages'] if st['name'] == 'Slab')
        self.assertAlmostEqual(
            slab['total'],
            LABOUR_A + STEEL_1 + STEEL_2 + RETURN + EXPENSE_FORM + EXPENSE_ORM + SUBCON,
            places=2)

    # ------------------------------------------------------------- the page
    def test_by_item_page_shows_the_total_and_the_items(self):
        html = self._get(f'/hdc/projects/{self.project_id}/costs?view=item')
        self.assertIn('Steel Bar 12mm', html)
        self.assertIn('Cement OPC', html)
        self.assertIn(f'{self._expected_total():,.0f}', self._html_money(html))

    def test_by_entry_page_shows_every_kind_of_entry(self):
        html = self._get(f'/hdc/projects/{self.project_id}/costs?view=entry')
        for ref in ('PUR#', 'TIME#', 'SUBP#', 'EXP#', 'USEV2#'):
            self.assertIn(ref, html, f'{ref} rows are missing from the entry view')
        self.assertNotIn(f'{VOIDED:,.0f}', html)

    def test_by_stage_page_shows_stages_and_their_items(self):
        html = self._get(f'/hdc/projects/{self.project_id}/costs?view=stage')
        self.assertIn('Slab', html)
        self.assertIn('Finishing', html)
        self.assertIn('Steel Bar 12mm', html)

    def test_drill_into_an_item_matches_the_row(self):
        with self.app.app_context():
            items = project_items(self.project_id)
        steel = next(i for i in items['rows'] if i['name'] == 'Steel Bar 12mm')
        html = self._get(
            f'/hdc/projects/{self.project_id}/costs'
            f'?view=item&item={steel["key"]}')
        self.assertIn('Steel Bar 12mm', html)
        self.assertIn(f"{steel['amount']:,.0f}", self._html_money(html),
                      'the drilled panel total must match the row that was clicked')

    def test_drilled_item_shows_net_quantity_in_footer(self):
        with self.app.app_context():
            steel = next(i for i in project_items(self.project_id)['rows']
                         if i['name'] == 'Steel Bar 12mm')
        html = self._get(f'/hdc/projects/{self.project_id}/costs?view=item&item={steel["key"]}')
        detail = html.split('id="item-entries"', 1)[1].split('</tfoot>', 1)[0]
        self.assertIn('Total qty: 190.00 kg', detail)
        self.assertRegex(detail, r'Total for this item</td>\s*<td class="text-end fw-bold">190\.00 kg</td>')

    def test_drilled_item_displays_zero_and_unavailable_quantities(self):
        with self.app.app_context():
            steel_material = Material.query.filter_by(name='Steel Bar 12mm').first()
            db.session.add(Purchase(project_id=self.project_id, stage_id=self.stage_a_id,
                                    material_id=steel_material.id, entry_type='return',
                                    qty=-190, rate=200, total=-38000, date=date.today()))
            db.session.commit()
            items = project_items(self.project_id)['rows']
            steel = next(i for i in items if i['name'] == 'Steel Bar 12mm')
            expense = next(i for i in items if i['head'] == 'expense')
        for item, expected in ((steel, '0.00 kg'), (expense, '—')):
            html = self._get(f'/hdc/projects/{self.project_id}/costs?view=item&item={item["key"]}')
            detail = html.split('id="item-entries"', 1)[1].split('</tfoot>', 1)[0]
            self.assertIn(f'Total qty: {expected}', detail)
            self.assertIn(f'<td class="text-end fw-bold">{expected}</td>', detail)

    def test_drill_in_lists_only_that_items_entries(self):
        with self.app.app_context():
            items = project_items(self.project_id)
        steel = next(i for i in items['rows'] if i['name'] == 'Steel Bar 12mm')
        html = self._get(
            f'/hdc/projects/{self.project_id}/costs'
            f'?view=item&item={steel["key"]}')
        self.assertEqual(html.count('PUR#'), 3,
                         'three steel purchases/returns, and nothing else')

    # ------------------------------------------------------------ filtering
    def test_head_filter_narrows_the_result(self):
        with self.app.app_context():
            data = project_entries(self.project_id, head='labour')
        self.assertTrue(all(r['head'] == 'labour' for r in data['rows']))
        self.assertAlmostEqual(data['grand_total'], LABOUR_A + LABOUR_B, places=2)

    def test_stage_filter_narrows_the_result(self):
        with self.app.app_context():
            data = project_entries(self.project_id, stage_id=self.stage_b_id)
        self.assertTrue(all(r['stage_id'] == self.stage_b_id for r in data['rows']))
        self.assertAlmostEqual(data['grand_total'], LABOUR_B + CEMENT, places=2)

    def test_head_filter_page_renders(self):
        html = self._get(f'/hdc/projects/{self.project_id}/costs?head=material')
        self.assertIn('Steel Bar 12mm', html)
        self.assertNotIn('Roundtrip Worker', html)

    def test_swapped_date_range_is_tolerated(self):
        today = date.today()
        future = today + timedelta(days=10)
        html = self._get(
            f'/hdc/projects/{self.project_id}/costs'
            f'?date_from={future.isoformat()}&date_to={today.isoformat()}')
        self.assertIn('By item', html)

    def test_bad_view_falls_back_instead_of_erroring(self):
        html = self._get(f'/hdc/projects/{self.project_id}/costs?view=nonsense')
        self.assertIn('By item', html)

    def test_unknown_item_key_does_not_error(self):
        html = self._get(
            f'/hdc/projects/{self.project_id}/costs?view=item&item=made::up')
        self.assertIn('By item', html)

    def test_missing_project_is_a_404_not_a_500(self):
        self.assertEqual(self.client.get('/hdc/projects/999999/costs').status_code, 404)

    # ------------------------------------------------------------------ CSV
    def test_csv_total_matches_the_page(self):
        response = self.client.get(f'/hdc/projects/{self.project_id}/costs.csv')
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0][0], 'Date')
        total_row = [r for r in rows if r and 'Total' in r]
        self.assertTrue(total_row, 'the CSV must state its total')
        self.assertAlmostEqual(float(total_row[-1][-1]), self._expected_total(), places=2)

    def test_csv_contains_the_form_created_expense(self):
        response = self.client.get(f'/hdc/projects/{self.project_id}/costs.csv')
        text = response.get_data(as_text=True)
        self.assertIn('Roundtrip form entry', text)

    # ------------------------------------------------- nothing else broke
    def test_existing_project_page_still_renders(self):
        self._get(f'/hdc/projects/{self.project_id}')

    def test_existing_project_list_still_renders(self):
        self._get('/hdc/projects')

    def test_existing_expenses_page_still_renders(self):
        self._get('/hdc/expenses')

    def test_existing_stage_ledger_still_renders(self):
        self._get(f'/hdc/stage/{self.stage_a_id}/ledger')

    def test_costs_tab_is_reachable_from_the_project_page(self):
        expected = f'/hdc/projects/{self.project_id}/costs'
        html = self._get(f'/hdc/projects/{self.project_id}')
        self.assertIn(expected, html,
                      'the project page must link to that project\'s costs')

    def test_costs_action_is_reachable_from_the_project_list(self):
        expected = f'/hdc/projects/{self.project_id}/costs'
        html = self._get('/hdc/projects')
        self.assertIn(expected, html,
                      'the project list must offer a cost breakdown per project')

    def test_shared_projects_rail_has_no_self_linking_costs_tab(self):
        """The rail is shared by pages with no project in the URL.

        A Costs tab there could only point at the list it already sits on, so
        the entry points are the project page and the project list row instead.
        """
        html = self._get('/hdc/stages')
        self.assertNotIn('/costs', html,
                         'the shared projects rail must not carry a Costs tab')

    def test_page_is_read_only(self):
        """Viewing costs must not change a single number."""
        with self.app.app_context():
            def snapshot():
                return (round(project_entries(self.project_id)['grand_total'], 2),
                        Purchase.query.count(), TimeEntry.query.count(),
                        Expense.query.count(), SubcontractPayment.query.count(),
                        UsageLogV2.query.count(), Stage.query.count())
            before = snapshot()
        for view in ('item', 'entry', 'stage'):
            self.client.get(f'/hdc/projects/{self.project_id}/costs?view={view}')
        self.client.get(f'/hdc/projects/{self.project_id}/costs.csv')
        with self.app.app_context():
            after = snapshot()
        self.assertEqual(before, after, 'viewing costs must not write anything')

    # -------------------------------------------------------- tiny utilities
    @staticmethod
    def _html_money(html):
        return [f'{v:,.0f}' for v in
                (float(x.replace(',', ''))
                 for x in re.findall(r'\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b', html))]


if __name__ == '__main__':
    unittest.main(verbosity=2)
