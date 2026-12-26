"""Synthetic browser checks for aligned document lists and diagnostic detail."""
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlparse
from playwright.async_api import async_playwright
import quote_test_lab as lab
from test_quote_test_lab import fixture,robot


class ComparisonUITests(unittest.IsolatedAsyncioTestCase):
    async def test_source_block_preserves_previous_diagnostic_without_false_zero(self):
        run,_=lab.begin_run(self.db,self.ident);lab.activate_run(self.db,run)
        lab.finish_run(self.db,run,dict(robot(),status='error',error='provider_access_blocked',stage='source_unavailable'))
        self.state=lab.dashboard(self.db);await self.page.evaluate('load()')
        row=self.page.locator('#cases tr[data-case-id="'+self.ident+'"]')
        text=await row.inner_text()
        self.assertIn('Acces catalog blocat',text)
        self.assertIn('Ultima rulare încheiată: 1/2 coduri (50%)',text)
        self.assertIn('Comparație indisponibilă',text)
        await row.click();await self.page.wait_for_selector('.comparison-detail')
        self.assertIn('AutoTotal a blocat accesul',await self.page.locator('.comparison-detail').inner_text())

    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.db=Path(self.temp.name)/'lab.sqlite3'
        self.batch=lab.create_batch(self.db,'Lot sintetic · comparații')
        d=fixture();d['work_order_code']='TEST-100';d['references']['advisor']['parts'].append(dict(code='B',manufacturer='BRAND',name='Reper lipsă sintetic',quantity='1',unit='buc'))
        self.ident=lab.add_case(self.db,self.batch,d);run,_=lab.begin_run(self.db,self.ident);lab.activate_run(self.db,run)
        r=robot();r['stage']='completed';r['parts']=None;r['proposed_parts']=[dict(code='001-A',manufacturer='BRAND',name='Piesă sintetică',quantity=None,unit=None)]
        lab.finish_run(self.db,run,r)
        d=fixture();d['work_order_code']='TEST-101';d['work_order_id']='101';lab.add_case(self.db,self.batch,d)
        self.state=lab.dashboard(self.db);self.posts=[];self.errors=[]
        self.driver=await async_playwright().start();self.browser=await self.driver.chromium.launch()
        self.page=await self.browser.new_page(viewport={'width':1366,'height':768})
        self.page.on('pageerror',lambda e:self.errors.append(str(e)))
        async def route(req):
            path=urlparse(req.request.url).path
            if req.request.method!='GET':self.posts.append(path);await req.fulfill(status=409,json={'detail':'No mutations in preview'});return
            if path=='/acuratete/teste':await req.fulfill(body=Path('static/quote_test_lab.html').read_text(encoding='utf-8'),content_type='text/html')
            elif path=='/static/quote_test_comparison.js':await req.fulfill(body=Path('static/quote_test_comparison.js').read_text(encoding='utf-8'),content_type='application/javascript')
            elif '/cases/' in path:await req.fulfill(json=lab.public_case(self.db,path.rsplit('/',1)[1]))
            else:await req.fulfill(json=self.state)
        await self.page.route('**/*',route);await self.page.goto('https://lab.test/acuratete/teste')
        await self.page.wait_for_function("document.querySelector('#cases').children.length===2")

    async def asyncTearDown(self):
        await self.browser.close();await self.driver.stop();self.temp.cleanup()
        self.assertEqual(self.errors,[]);self.assertEqual(self.posts,[])

    async def test_parallel_rows_show_same_document_and_match_vertical_positions(self):
        left=await self.page.locator('#cases tr').evaluate_all('(rows)=>rows.map(r=>({id:r.dataset.caseId,y:r.getBoundingClientRect().y,height:r.offsetHeight}))')
        right=await self.page.locator('#advisorCases tr').evaluate_all('(rows)=>rows.map(r=>({id:r.dataset.caseId,y:r.getBoundingClientRect().y,height:r.offsetHeight}))')
        self.assertEqual(left,right)
        self.assertIn('50%',await self.page.locator('#cases').inner_text())
        self.assertIn('0% confirmate integral',await self.page.locator('#cases').inner_text())
        await self.page.locator('#coverageBasis').select_option('invoice')
        self.assertIn('100%',await self.page.locator('#cases').inner_text())
        self.assertIn('Factura / deviz final',await self.page.locator('#referenceHeading').inner_text())

    async def test_open_either_side_and_see_missing_parts_and_scope_guards(self):
        await self.page.locator('#advisorCases tr[data-case-id="'+self.ident+'"]').click()
        await self.page.locator('#modal').wait_for(state='visible')
        await self.page.wait_for_selector('.comparison-detail')
        text=await self.page.locator('.comparison-detail').inner_text()
        self.assertIn('50% coduri găsite',text);self.assertIn('Reper lipsă sintetic',text)
        self.assertIn('Negăsite: B',text);self.assertIn('0 confirmate integral',text)
        self.assertFalse(await self.page.locator('.technical-evidence').evaluate('(e)=>e.open'))
        await self.page.get_by_label('Document de referință',exact=True).select_option('invoice')
        self.assertIn('100% coduri găsite',await self.page.locator('.comparison-detail').inner_text())

    async def test_mobile_has_no_page_overflow_and_detail_remains_accessible(self):
        await self.page.set_viewport_size({'width':390,'height':844})
        self.assertLessEqual(await self.page.evaluate('document.documentElement.scrollWidth'),390)
        await self.page.locator('#cases tr[data-case-id="'+self.ident+'"]').click()
        await self.page.wait_for_selector('.comparison-detail')
        self.assertLessEqual(await self.page.locator('#modal').evaluate('(e)=>e.getBoundingClientRect().right'),390)
