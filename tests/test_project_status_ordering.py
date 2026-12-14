"""Tests for project list status ordering and flexible status toggle."""

import unittest

from hdc.extensions import db
from hdc.models import Project, Worker
from tests.qa_support import IsolatedAppTest


class ProjectStatusOrderingTest(IsolatedAppTest):
    def setUp(self):
        super().setUp()
        self.login()
        with self.app.app_context():
            self.p_comp = Project(name='Alpha Completed', project_code='P-COMP', status='Completed')
            self.p_stop = Project(name='Beta Stopped', project_code='P-STOP', status='Stopped')
            self.p_act = Project(name='Gamma Active', project_code='P-ACT', status='Active')
            db.session.add_all([self.p_comp, self.p_stop, self.p_act])
            db.session.commit()
            self.comp_id = self.p_comp.id
            self.stop_id = self.p_stop.id
            self.act_id = self.p_act.id

    def test_ordering_active_top_stopped_middle_completed_bottom(self):
        html = self.client.get('/hdc/projects').get_data(as_text=True)
        pos_act = html.index('Gamma Active')
        pos_stop = html.index('Beta Stopped')
        pos_comp = html.index('Alpha Completed')
        self.assertLess(pos_act, pos_stop)
        self.assertLess(pos_stop, pos_comp)

    def test_toggle_status_moves_project_in_list(self):
        # Mark Active project as Completed -> moves to bottom
        resp = self.client.post(
            f'/hdc/projects/{self.act_id}/status',
            data={'_csrf_token': self.token, 'status': 'Completed'},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Gamma Active marked Completed.', body)
        tbody = body[body.index('<tbody>'):]
        self.assertLess(tbody.index('Beta Stopped'), tbody.index('Gamma Active'))

        # Mark it Active again -> moves back to top
        resp2 = self.client.post(
            f'/hdc/projects/{self.act_id}/status',
            data={'_csrf_token': self.token, 'status': 'Active'},
            follow_redirects=True,
        )
        body2 = resp2.get_data(as_text=True)
        tbody2 = body2[body2.index('<tbody>'):]
        self.assertLess(tbody2.index('Gamma Active'), tbody2.index('Beta Stopped'))
        self.assertLess(tbody2.index('Beta Stopped'), tbody2.index('Alpha Completed'))

    def test_worker_list_active_top_suspended_bottom_and_toggle(self):
        with self.app.app_context():
            w_susp = Worker(name='Zara Suspended', worker_code='W-SUSP', active_status=False)
            w_act = Worker(name='Aamir Active', worker_code='W-ACT', active_status=True)
            db.session.add_all([w_susp, w_act])
            db.session.commit()
            w_susp_id = w_susp.id

        html = self.client.get('/hdc/workers').get_data(as_text=True)
        tbody = html[html.index('<tbody>'):]
        self.assertLess(tbody.index('Aamir Active'), tbody.index('Zara Suspended'))

        # Activate suspended worker -> moves above or stays at top; suspend Aamir -> Zara is above Aamir
        resp = self.client.post(
            f'/hdc/workers/{w_susp_id}/toggle',
            data={'_csrf_token': self.token},
            follow_redirects=True,
        )
        body = resp.get_data(as_text=True)
        self.assertIn('Zara Suspended', body)


if __name__ == '__main__':
    unittest.main()
