"""Tests that entry-form dropdowns exclude Stopped/Completed projects and Suspended workers."""

import unittest

from hdc.extensions import db
from hdc.models import Project, Worker
from tests.qa_support import IsolatedAppTest


class ActiveDropdownsTest(IsolatedAppTest):
    def setUp(self):
        super().setUp()
        self.login()
        with self.app.app_context():
            db.session.add_all([
                Project(name='Drop Active Site', project_code='DA-01', status='Active'),
                Project(name='Drop Stopped Site', project_code='DS-01', status='Stopped'),
                Project(name='Drop Completed Site', project_code='DC-01', status='Completed'),
                Worker(name='Drop Active Worker', worker_code='DW-01', active_status=True),
                Worker(name='Drop Suspended Worker', worker_code='DW-02', active_status=False),
            ])
            db.session.commit()

    def test_delivery_and_usage_dropdowns_show_only_active_projects(self):
        for url in ('/hdc/purchase-v2/delivered', '/hdc/purchase-v2/usage'):
            html = self.client.get(url).get_data(as_text=True)
            self.assertIn('Drop Active Site', html)
            self.assertNotIn('Drop Stopped Site', html)
            self.assertNotIn('Drop Completed Site', html)

    def test_accounts_dropdowns_show_only_active_projects_and_workers(self):
        html = self.client.get('/hdc/accounts').get_data(as_text=True)
        self.assertIn('"projectsNames": ["Drop Active Site"]', html)
        self.assertIn('Drop Active Worker', html)
        self.assertNotIn('Drop Suspended Worker', html)


if __name__ == '__main__':
    unittest.main()
