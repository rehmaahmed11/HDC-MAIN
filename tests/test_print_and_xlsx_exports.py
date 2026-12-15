"""Tests for Print/PDF and XLSX export endpoints on Projects, Stage Ledger, and Suppliers."""

import unittest
from datetime import date

from hdc.extensions import db
from hdc.models import Expense, Project, Stage, Supplier, PurchaseV2, MaterialV2
from tests.qa_support import IsolatedAppTest


class PrintAndXlsxExportsTest(IsolatedAppTest):
    def setUp(self):
        super().setUp()
        self.login()
        with self.app.app_context():
            proj = Project(name='Export Site', project_code='EXP-01', status='Active')
            db.session.add(proj)
            db.session.flush()
            stg = Stage(project_id=proj.id, name='Structure')
            sup = Supplier(name='Export Supplier')
            mat = MaterialV2(name='Export Steel', unit='KG')
            db.session.add_all([stg, sup, mat])
            db.session.flush()
            exp = Expense(
                project_id=proj.id,
                stage_id=stg.id,
                amount=1500.0,
                date=date(2026, 1, 5),
            )
            po = PurchaseV2(
                supplier_id=sup.id,
                material_id=mat.id,
                quantity=10.0,
                unit_price=200.0,
                total_amount=2000.0,
                date=date(2026, 1, 6),
                payment_status='unpaid',
            )
            db.session.add_all([exp, po])
            db.session.commit()
            self.proj_id = proj.id
            self.stage_id = stg.id
            self.sup_id = sup.id

    def test_projects_print_and_xlsx(self):
        r_xlsx = self.client.get('/hdc/projects/export.xlsx')
        self.assertEqual(r_xlsx.status_code, 200)
        self.assertIn('spreadsheetml.sheet', r_xlsx.mimetype)
        self.assertTrue(r_xlsx.data.startswith(b'PK'))
        r_xlsx.close()

        r_print = self.client.get('/hdc/projects/print')
        self.assertEqual(r_print.status_code, 200)
        body = r_print.get_data(as_text=True)
        self.assertIn('window.print()', body)
        self.assertIn('Export Site', body)

    def test_stage_ledger_print_and_xlsx(self):
        r_xlsx = self.client.get(f'/hdc/stage/{self.stage_id}/ledger/export.xlsx')
        self.assertEqual(r_xlsx.status_code, 200)
        self.assertTrue(r_xlsx.data.startswith(b'PK'))
        r_xlsx.close()

        r_print = self.client.get(f'/hdc/stage/{self.stage_id}/ledger/print')
        self.assertEqual(r_print.status_code, 200)
        self.assertIn('1,500.00', r_print.get_data(as_text=True))

    def test_supplier_ledger_print_and_xlsx(self):
        r_xlsx = self.client.get(f'/hdc/purchase-v2/suppliers/{self.sup_id}/export.xlsx')
        self.assertEqual(r_xlsx.status_code, 200)
        self.assertTrue(r_xlsx.data.startswith(b'PK'))
        r_xlsx.close()

        r_print = self.client.get(f'/hdc/purchase-v2/suppliers/{self.sup_id}/print')
        self.assertEqual(r_print.status_code, 200)
        self.assertIn('Export Supplier', r_print.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
