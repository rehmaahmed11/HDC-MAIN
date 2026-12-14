"""Tests for multi-item (batch) entry on Purchase V2 Delivery and Usage registers."""

import unittest

from hdc.extensions import db
from hdc.models import (
    Delivery,
    MaterialV2,
    Project,
    PurchaseV2,
    Stage,
    Supplier,
    UsageLogV2,
)
from tests.qa_support import IsolatedAppTest


class PurchaseBatchEntryTest(IsolatedAppTest):
    def setUp(self):
        super().setUp()
        self.login()
        with self.app.app_context():
            sup = Supplier(name='Batch Supplier')
            mat = MaterialV2(name='Batch Cement', unit='BAG')
            proj = Project(name='Batch Site', project_code='BATCH-01')
            db.session.add_all([sup, mat, proj])
            db.session.flush()
            stg = Stage(project_id=proj.id, name='Foundation')
            db.session.add(stg)
            db.session.flush()
            po = PurchaseV2(
                supplier_id=sup.id,
                material_id=mat.id,
                quantity=10.0,
                unit_price=500.0,
                total_amount=5000.0,
                payment_status='unpaid',
            )
            db.session.add(po)
            db.session.commit()
            self.sup_id = sup.id
            self.mat_id = mat.id
            self.proj_id = proj.id
            self.stage_id = stg.id
            self.po_id = po.id

    def test_delivery_multi_row_happy_path(self):
        resp = self.client.post(
            '/hdc/purchase-v2/delivered',
            data={
                '_csrf_token': self.token,
                'item_purchase_id[]': [str(self.po_id), str(self.po_id)],
                'item_project_id[]': [str(self.proj_id), str(self.proj_id)],
                'item_stage_id[]': [str(self.stage_id), str(self.stage_id)],
                'item_quantity[]': ['4', '3'],
                'item_date[]': ['2026-01-10', '2026-01-11'],
                'item_delivery_person[]': ['Ali', 'Bilal'],
                'item_notes[]': ['first', 'second'],
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('2 deliveries recorded successfully.', body)
        with self.app.app_context():
            rows = Delivery.query.filter_by(is_void=False).order_by(Delivery.id).all()
            self.assertEqual(len(rows), 2)
            self.assertEqual([r.quantity for r in rows], [4.0, 3.0])

    def test_delivery_cumulative_over_limit_rolls_back_all(self):
        resp = self.client.post(
            '/hdc/purchase-v2/delivered',
            data={
                '_csrf_token': self.token,
                'item_purchase_id[]': [str(self.po_id), str(self.po_id)],
                'item_project_id[]': [str(self.proj_id), str(self.proj_id)],
                'item_stage_id[]': [str(self.stage_id), str(self.stage_id)],
                'item_quantity[]': ['6', '5'],
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Cannot deliver more than', body)
        with self.app.app_context():
            self.assertEqual(Delivery.query.filter_by(is_void=False).count(), 0)

    def test_delivery_scalar_backward_compat(self):
        resp = self.client.post(
            '/hdc/purchase-v2/delivered',
            data={
                '_csrf_token': self.token,
                'purchase_id': str(self.po_id),
                'project_id': str(self.proj_id),
                'stage_id': str(self.stage_id),
                'quantity': '5',
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertRegex(resp.get_data(as_text=True), r'Delivery #\d+ recorded\.')

    def test_usage_multi_row_happy_path_and_cumulative_limit(self):
        # Deliver 10 units first
        self.form(
            '/hdc/purchase-v2/delivered',
            purchase_id=str(self.po_id),
            project_id=str(self.proj_id),
            stage_id=str(self.stage_id),
            quantity='10',
        )
        # Cumulative 6 + 5 = 11 > 10 -> rejected, 0 usage rows
        resp_bad = self.client.post(
            '/hdc/purchase-v2/usage',
            data={
                '_csrf_token': self.token,
                'item_purchase_id[]': [str(self.po_id), str(self.po_id)],
                'item_material_id[]': [str(self.mat_id), str(self.mat_id)],
                'item_project_id[]': [str(self.proj_id), str(self.proj_id)],
                'item_stage_id[]': [str(self.stage_id), str(self.stage_id)],
                'item_quantity[]': ['6', '5'],
            },
            follow_redirects=True,
        )
        self.assertIn('exceeds available stock', resp_bad.get_data(as_text=True).lower())
        with self.app.app_context():
            self.assertEqual(UsageLogV2.query.filter_by(is_void=False).count(), 0)

        # Cumulative 6 + 4 = 10 -> accepted
        resp_ok = self.client.post(
            '/hdc/purchase-v2/usage',
            data={
                '_csrf_token': self.token,
                'item_purchase_id[]': [str(self.po_id), str(self.po_id)],
                'item_material_id[]': [str(self.mat_id), str(self.mat_id)],
                'item_project_id[]': [str(self.proj_id), str(self.proj_id)],
                'item_stage_id[]': [str(self.stage_id), str(self.stage_id)],
                'item_quantity[]': ['6', '4'],
            },
            follow_redirects=True,
        )
        self.assertIn('2 usage entries recorded successfully.', resp_ok.get_data(as_text=True))
        with self.app.app_context():
            rows = UsageLogV2.query.filter_by(is_void=False).order_by(UsageLogV2.id).all()
            self.assertEqual(len(rows), 2)
            self.assertEqual([r.cost for r in rows], [3000.0, 2000.0])

    def test_delivery_shared_header_with_multiple_material_items(self):
        resp = self.client.post(
            '/hdc/purchase-v2/delivered',
            data={
                '_csrf_token': self.token,
                'item_purchase_id[]': [str(self.po_id), str(self.po_id)],
                'item_quantity[]': ['2', '3'],
                'project_id': str(self.proj_id),
                'stage_id': str(self.stage_id),
                'date': '2026-01-12',
                'delivery_person': 'Driver A',
                'notes': 'shared note',
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('2 deliveries recorded successfully.', resp.get_data(as_text=True))
        with self.app.app_context():
            rows = Delivery.query.filter_by(is_void=False).order_by(Delivery.id).all()
            self.assertEqual(len(rows), 2)
            self.assertEqual([r.project_id for r in rows], [self.proj_id, self.proj_id])
            self.assertEqual([r.delivery_person for r in rows], ['Driver A', 'Driver A'])

    def test_templates_render_add_item_controls(self):
        del_html = self.client.get('/hdc/purchase-v2/delivered').get_data(as_text=True)
        self.assertIn('id="addDeliveryItem"', del_html)
        self.assertIn('name="item_purchase_id[]"', del_html)
        self.assertIn('data-hdc-dialog-skip="true"', del_html)

        use_html = self.client.get('/hdc/purchase-v2/usage').get_data(as_text=True)
        self.assertIn('id="addUsageItem"', use_html)
        self.assertIn('name="item_purchase_id[]"', use_html)
        self.assertIn('data-hdc-dialog-skip="true"', use_html)


if __name__ == '__main__':
    unittest.main()
