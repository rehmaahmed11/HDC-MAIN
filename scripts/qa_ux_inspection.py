import sys, os, tempfile, json, threading, logging
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
out=root/'qa/ux_inspection'; out.mkdir(parents=True,exist_ok=True)
tmp=tempfile.mkdtemp(prefix='hdc-ux-audit-')
os.environ.update(HDC_ENV='test',HDC_SECRET_KEY='ux-audit-only',HDC_BOOTSTRAP_ADMIN_PASSWORD='Responsive-Qa-Only-123',HDC_INSTANCE_DIR=tmp,HDC_DB_PATH=tmp+'/qa.db')
from werkzeug.serving import make_server
from hdc.app import create_app
from hdc.extensions import db
from hdc.models.projects import Project, Stage
from hdc.models.materials import MaterialCategory, MaterialSubcategory, MaterialClassification, MaterialV2
from hdc.models.tool_rental import ToolRental
from hdc.models.subcontract import Subcontractor
import importlib.util
spec=importlib.util.spec_from_file_location('qa_pages',root/'scripts/qa_responsive_pages.py'); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
app=create_app({'TESTING':True})
with app.test_client() as client: mod.seed_demo(client,app)
with app.app_context():
 project=Project.query.filter_by(project_code='QA-RWD').one(); pid=project.id
 stage=Stage.query.filter_by(project_id=pid).first(); sid=stage.id
 rental=ToolRental.query.first(); rid=rental.id if rental else None
 sub=Subcontractor.query.first(); subid=sub.id if sub else None
 material=MaterialV2.query.filter_by(is_void=False).first()
 if material:
  cat=MaterialCategory.query.filter_by(is_void=False).first(); material.category_id=cat.id
  subgroup=MaterialSubcategory(category_id=cat.id,name='QA Subcategory'); db.session.add(subgroup); db.session.flush()
  db.session.add(MaterialClassification(material_kind='v2',material_id=material.id,category_id=cat.id,subcategory_id=subgroup.id)); db.session.commit()
logging.getLogger('werkzeug').setLevel(logging.ERROR)
server=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=server.serve_forever,daemon=True).start();base=f'http://127.0.0.1:{server.server_port}'
from playwright.sync_api import sync_playwright
pages=[('dashboard','/hdc/'),('projects','/hdc/projects'),('project-detail',f'/hdc/projects/{pid}'),('project-cost-item',f'/hdc/projects/{pid}/costs?view=item'),('project-cost-stage',f'/hdc/projects/{pid}/costs?view=stage'),('project-cost-material',f'/hdc/projects/{pid}/costs?view=material'),('purchase-categories','/hdc/purchase-v2/categories'),('material-hierarchy','/hdc/purchase-v2/categories/hierarchy'),('materials','/hdc/purchase-v2/materials'),('purchase-orders','/hdc/purchase-v2/purchases'),('deliveries','/hdc/purchase-v2/delivered'),('usage','/hdc/purchase-v2/usage'),('stock','/hdc/purchase-v2/stock'),('accounts','/hdc/accounts'),('new-transaction','/hdc/accounts/new-transaction'),('cash-history','/hdc/accounts/cashflow/register'),('timekeeping','/hdc/timekeeping'),('payroll-generate','/hdc/payroll/generate'),('tool-new','/hdc/tool-rental/new'),('tool-inventory','/hdc/tool-rental/inventory'),('reports','/hdc/reports'),('glance','/hdc/reports/glance'),('settings','/hdc/settings')]
if rid: pages.append(('tool-detail',f'/hdc/tool-rental/{rid}'))
if subid: pages.append(('subcontractor-attendance',f'/hdc/subcontractor/{subid}/attendance'))
# Screenshots of selected pages only. They contain synthetic fixture data.
shots={'project-detail','project-cost-material','material-hierarchy','purchase-categories','accounts','new-transaction','tool-new','reports'}
result={'fixture':'Synthetic local data, no production connection','pages':[], 'interactions':[], 'notes':[]}
js="""() => {
 const show=e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect(); return s.visibility!=='hidden' && s.display!=='none' && r.width>0 && r.height>0 && !e.closest('[hidden],.modal:not(.show),.collapse:not(.show),details:not([open]) > :not(summary)');};
 let main=document.querySelector('main')||document.body;
 const txt=e=>(e.innerText||e.getAttribute('aria-label')||e.title||'').trim().replace(/\\s+/g,' ').slice(0,90);
 return {title:document.title, bodyHeight:document.documentElement.scrollHeight, viewportHeight:innerHeight, viewportWidth:innerWidth,
 headings:Array.from(main.querySelectorAll('h1,h2,h3,h4,h5,.card-header,.hdc-card-header')).filter(show).map(txt).filter(Boolean).slice(0,28),
 buttons:Array.from(main.querySelectorAll('button,a.btn')).filter(show).map(txt).filter(Boolean).slice(0,45),
 tables:Array.from(main.querySelectorAll('table')).filter(show).length,
 forms:Array.from(main.querySelectorAll('form')).filter(show).length,
 inputs:Array.from(main.querySelectorAll('input:not([type=hidden]),select,textarea')).filter(show).length,
 horizontalOverflow:Math.max(document.documentElement.scrollWidth,document.body.scrollWidth)-innerWidth};
}"""
with sync_playwright() as pw:
 browser=pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/tmp/chromium'),args=['--no-sandbox','--disable-dev-shm-usage'])
 for label,w,h in [('desktop',1440,900),('phone',390,844)]:
  context=browser.new_context(viewport={'width':w,'height':h});page=context.new_page(); page.set_default_timeout(3500)
  page.goto(base+'/hdc/login');page.fill('[name=username]','admin');page.fill('[name=password]','Responsive-Qa-Only-123');page.click('button[type=submit]');page.wait_for_load_state('domcontentloaded')
  for name,path in pages:
   errors=[]
   def onerror(e): errors.append(str(e)[:180])
   page.on('pageerror',onerror)
   try:
    response=page.goto(base+path,wait_until='domcontentloaded');page.wait_for_timeout(250)
    info=page.evaluate(js); info.update({'name':name,'path':path,'viewport':label,'http':response.status if response else None,'errors':errors})
    if name in shots: page.screenshot(path=str(out/f'{label}-{name}.jpg'),type='jpeg',quality=65,full_page=False)
    result['pages'].append(info)
   except Exception as exc: result['pages'].append({'name':name,'path':path,'viewport':label,'error':str(exc)[:300]})
   finally: page.remove_listener('pageerror',onerror)
  # Check non-mutating interactions; no forms are submitted.
  def test(name,fn):
   try: result['interactions'].append({'viewport':label,'name':name,'result':fn()})
   except Exception as e: result['interactions'].append({'viewport':label,'name':name,'error':str(e)[:650]})
  def stage_expand():
   page.goto(base+f'/hdc/projects/{pid}/costs?view=stage'); page.wait_for_timeout(200)
   button=page.locator('button[data-bs-target^="#pc-stage-"]').first
   if not button.count(): return 'no stage button in fixture'
   button.click(); page.wait_for_timeout(400)
   return {'aria_expanded':button.get_attribute('aria-expanded'),'panel_visible':page.locator('.pc-stage-panel.show').count()}
  test('Expand a project stage',stage_expand)
  def material_search():
   page.goto(base+'/hdc/purchase-v2/categories/hierarchy');page.wait_for_timeout(150)
   rows=page.locator('.hierarchy-material-row');before=rows.count();page.locator('#hierarchySearch').fill('not-a-real-material-xyz'); page.wait_for_timeout(100)
   after=page.locator('.hierarchy-material-row:visible').count();page.locator('#hierarchySearch').fill('');page.wait_for_timeout(100)
   return {'total':before,'visible_after_no_match':after,'restored':page.locator('.hierarchy-material-row:visible').count()}
  test('Filter material hierarchy without saving',material_search)
  def accounts_create_modal():
   page.goto(base+'/hdc/accounts',wait_until='domcontentloaded');page.wait_for_timeout(250)
   trigger=page.locator('[data-bs-toggle="modal"]:visible').first
   name=trigger.get_attribute('aria-label') or trigger.inner_text()
   try: trigger.click(timeout=2500)
   except Exception as exc:
    page.screenshot(path=str(out/f'{label}-accounts-intercept.jpg'),type='jpeg',quality=65,full_page=False)
    return {'trigger':name,'clicked':False,'message':str(exc)[:450]}
   page.wait_for_timeout(300);opened=page.locator('.modal.show').count();page.keyboard.press('Escape')
   return {'trigger':name,'clicked':True,'modal_open':opened}
  test('Open first Accounts create dialog',accounts_create_modal)
  def transaction_validation():
   page.goto(base+'/hdc/accounts/new-transaction');page.wait_for_timeout(200)
   return {'forms_visible':page.locator('form:visible').count(),'fields_visible':page.locator('input:visible,select:visible,textarea:visible').count(), 'submitted':False}
  test('Inspect new transaction initial state (no submission)',transaction_validation)
  context.close()
 browser.close()
server.shutdown()
(out/'render_evidence.json').write_text(json.dumps(result,indent=2,ensure_ascii=False))
print('pages',len(result['pages']),'interactions',len(result['interactions']))
for a in result['interactions']: print(a)
