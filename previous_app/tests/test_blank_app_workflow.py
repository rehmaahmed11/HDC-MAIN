"""Fresh-install guide and category-to-record acceptance tests (isolated DB)."""
import re

from qa_support import IsolatedAppTest
from hdc.extensions import db
from hdc.models.accounts import Account, Expense, ExpenseCategory
from hdc.models.projects import Project, Stage
from hdc.utils.dates import _pkt_today


class BlankAppWorkflowTests(IsolatedAppTest):
    def test_guide_opens_on_blank_app_and_links_reach_real_pages(self):
        html = self.client.get('/hdc/').get_data(as_text=True)
        self.assertIn('<details open>', html)
        links = re.findall(r'href="([^"]+)" data-workflow-link', html)
        self.assertGreaterEqual(len(links), 20)
        for link in links:
            with self.subTest(link=link):
                response = self.client.get(link, follow_redirects=True)
                self.assertEqual(response.status_code, 200)

    def test_category_can_be_created_then_selected_on_real_expense(self):
        self.form('/hdc/expense_categories', action='add_category',
                  category_name='QA Site Utilities')
        self.form('/hdc/projects/add', project_code='FIRST-SITE', name='First Site',
                  client='First Client', lump_sum=10000, start_date=_pkt_today().isoformat())
        with self.app.app_context():
            category_id = ExpenseCategory.query.filter_by(name='QA Site Utilities').one().id
            project_id = Project.query.filter_by(project_code='FIRST-SITE').one().id
        self.form(f'/hdc/projects/{project_id}/stage/add', name='Structure',
                  contract_basis='Lump Sum', lump_sum_value=10000, status='Active')
        with self.app.app_context():
            stage_id = Stage.query.filter_by(project_id=project_id).one().id
        entry_page = self.client.get('/hdc/expenses').get_data(as_text=True)
        self.assertIn('QA Site Utilities', entry_page)
        with self.app.app_context():
            cash_id = Account.query.filter_by(name='Company Cash').one().id
        self.api(f'/api/accounts/account/{cash_id}', {'opening_balance': 1000}, 'PUT')
        self.form('/hdc/expenses', project_id=project_id, stage_id=stage_id, category_id=category_id,
                  date=_pkt_today().isoformat(), amount=250, remarks='First utility bill')
        with self.app.app_context():
            entry = Expense.query.filter_by(project_id=project_id, is_void=False).one()
            self.assertEqual(entry.category_id, category_id)
            self.assertEqual(entry.amount, 250)
        html = self.client.get('/hdc/').get_data(as_text=True)
        self.assertIn('<details >', html)  # guide remains available, collapsed
        self.assertNotIn('<details open>', html)

    def test_guide_hides_links_when_access_is_not_granted(self):
        with self.app.test_request_context('/hdc/'):
            template = self.app.jinja_env.get_template('dashboard/workflow_guide.html')
            html = template.render(total_project_count=0,
                                   hdc_page_allowed=lambda *args: False,
                                   hdc_page_id_for_path=lambda path: 'denied')
        self.assertNotIn('data-workflow-link', html)
        self.assertIn('Ask an administrator', html)
