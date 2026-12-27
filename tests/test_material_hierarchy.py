"""Purchase hierarchy management and project cost reconciliation."""
from datetime import date, datetime

from hdc.extensions import db
from hdc.models.materials import (Material, MaterialCategory, MaterialClassification,
                                  MaterialSubcategory, MaterialV2, Purchase, PurchaseV2,
                                  Supplier, UsageLogV2)
from hdc.models.projects import Project, Stage
from hdc.services.material_hierarchy import project_material_hierarchy
from hdc.services.project_costs import project_entries
from tests.qa_support import IsolatedAppTest


class MaterialHierarchyTest(IsolatedAppTest):
    def setUp(self):
        super().setUp()
        with self.app.app_context():
            cat = MaterialCategory(name='Electrical Test', status='active', is_void=False)
            other = MaterialCategory(name='Other Test', status='active', is_void=False)
            project = Project(project_code='HIER', name='Hierarchy Site')
            db.session.add_all([cat, other, project]); db.session.flush()
            stage = Stage(project_id=project.id, name='Wiring')
            sub = MaterialSubcategory(category_id=cat.id, name='Wire')
            legacy = Material(name='Legacy Wire', unit='m')
            material = MaterialV2(name='2mm Wire', unit='M', category_id=cat.id, is_void=False)
            supplier = Supplier(name='Wire Supplier', is_void=False)
            db.session.add_all([stage, sub, legacy, material, supplier]); db.session.flush()
            po = PurchaseV2(supplier_id=supplier.id, material_id=material.id, category_id=cat.id,
                            quantity=50, unit_price=20, total_amount=1000, is_void=False)
            db.session.add(po); db.session.flush()
            db.session.add_all([
                MaterialClassification(material_kind='v2', material_id=material.id, category_id=cat.id, subcategory_id=sub.id),
                MaterialClassification(material_kind='legacy', material_id=legacy.id, category_id=cat.id, subcategory_id=sub.id),
                Purchase(project_id=project.id, stage_id=stage.id, material_id=legacy.id,
                         qty=10, rate=10, total=100, date=date.today(), activity_at=datetime.now()),
                Purchase(project_id=project.id, stage_id=stage.id, material_id=legacy.id,
                         qty=-2, rate=10, total=-20, entry_type='return', date=date.today(), activity_at=datetime.now()),
                UsageLogV2(project_id=project.id, stage_id=stage.id, material_id=material.id,
                           purchase_id=po.id, quantity=5, cost=100, is_void=False),
                UsageLogV2(project_id=project.id, stage_id=stage.id, material_id=material.id,
                           purchase_id=po.id, quantity=99, cost=9999, is_void=True),
            ])
            db.session.commit()
            self.pid, self.sid, self.cat, self.other = project.id, stage.id, cat.id, other.id
            self.sub, self.mat, self.po = sub.id, material.id, po.id

    def test_reporting_totals_details_and_filters(self):
        with self.app.app_context():
            report = project_material_hierarchy(self.pid)
            group = report['groups'][self.cat]
            wire = group['subgroups'][self.sub]
            self.assertEqual(report['grand_total'], 180)
            self.assertEqual(report['grand_total'], project_entries(self.pid, head='material')['grand_total'])
            self.assertEqual(wire['amount'], 180)
            items = {i['name']: i for i in wire['items'].values()}
            self.assertEqual(items['Legacy Wire']['quantity'], 8)
            self.assertEqual(items['Legacy Wire']['avg_rate'], 10)
            self.assertEqual(items['2mm Wire']['amount'], 100)
            self.assertEqual(project_material_hierarchy(self.pid, stage_id=99999)['grand_total'], 0)
        response = self.client.get(f'/hdc/projects/{self.pid}/costs?view=material')
        self.assertEqual(response.status_code, 200)
        for text in ('Electrical Test', 'Wire', '2mm Wire', 'Legacy Wire', 'PUR#', 'USEV2#'):
            self.assertIn(text, response.get_data(as_text=True))
        csv = self.client.get(f'/hdc/projects/{self.pid}/costs.csv?view=material').get_data(as_text=True)
        self.assertIn('Category,Subcategory,Date', csv)
        self.assertIn('180.00', csv)
        filtered = self.client.get(f'/hdc/projects/{self.pid}/costs?view=material&material_category={self.other}').get_data(as_text=True)
        self.assertIn('No material costs for this filter.', filtered)
        csv_filtered = self.client.get(f'/hdc/projects/{self.pid}/costs.csv?view=material&material_category={self.other}').get_data(as_text=True)
        self.assertNotIn('2mm Wire', csv_filtered)
        self.assertIn('0.00', csv_filtered)
        filtered = self.client.get(f'/hdc/projects/{self.pid}/costs?view=material&material_subcategory={self.sub}').get_data(as_text=True)
        self.assertIn('180', filtered)


    def test_purchase_override_does_not_attach_wrong_subcategory(self):
        with self.app.app_context():
            db.session.get(PurchaseV2, self.po).category_id = self.other
            db.session.commit()
            groups = project_material_hierarchy(self.pid)['groups']
            self.assertEqual(groups[self.other]['amount'], 100)
            self.assertIn(None, groups[self.other]['subgroups'])
            self.assertEqual(groups[self.cat]['amount'], 80)

    def test_assigned_subcategory_cannot_be_deleted(self):
        self.form(f'/hdc/purchase-v2/categories/hierarchy/subcategories/{self.sub}/delete')
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(MaterialSubcategory, self.sub))
            self.assertEqual(MaterialClassification.query.filter_by(subcategory_id=self.sub).count(), 2)

    def test_unclassified_is_visible_without_guessing(self):
        with self.app.app_context():
            assignment = MaterialClassification.query.filter_by(material_kind='v2', material_id=self.mat).one()
            assignment.subcategory_id = None
            db.session.commit()
            report = project_material_hierarchy(self.pid, subcategory_filter='unclassified')
            self.assertEqual(report['grand_total'], 100)
            self.assertIn(None, report['groups'][self.cat]['subgroups'])

    def test_hierarchy_is_findable_and_new_controls_are_labelled(self):
        catalogue = self.client.get('/hdc/purchase-v2/materials').get_data(as_text=True)
        self.assertIn('Manage categories &amp; subcategories', catalogue)
        page = self.client.get('/hdc/purchase-v2/categories/hierarchy').get_data(as_text=True)
        self.assertIn('for="newHierarchyCategory"', page)
        self.assertIn('id="newHierarchyCategory"', page)
        self.assertIn('for="newHierarchySubcategory"', page)
        self.assertIn('id="newHierarchySubcategory"', page)
        self.assertIn('for="hierarchySearch"', page)
        self.assertIn('Save classification for 2mm Wire', page)

    def test_management_validation_and_assignment(self):
        self.assertEqual(self.client.get('/hdc/purchase-v2/categories/hierarchy').status_code, 200)
        self.form('/hdc/purchase-v2/categories/hierarchy/subcategories', category_id=self.cat, name='Cable')
        with self.app.app_context():
            cable = MaterialSubcategory.query.filter_by(category_id=self.cat, name='Cable').one()
            cable_id = cable.id
        self.form(f'/hdc/purchase-v2/categories/hierarchy/assign/v2/{self.mat}', category_id=self.cat, subcategory_id=cable_id)
        with self.app.app_context():
            self.assertEqual(MaterialClassification.query.filter_by(material_kind='v2', material_id=self.mat).one().subcategory_id, cable_id)
        self.form(f'/hdc/purchase-v2/categories/hierarchy/assign/v2/{self.mat}', category_id=self.other, subcategory_id=cable_id)
        with self.app.app_context():
            assignment = MaterialClassification.query.filter_by(material_kind='v2', material_id=self.mat).one()
            self.assertEqual(assignment.subcategory_id, cable_id)
            self.assertEqual(db.session.get(MaterialV2, self.mat).category_id, self.cat)
