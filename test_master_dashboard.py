"""Master presentation and controls, exercised without production services."""
import copy
from pathlib import Path
import unittest
from urllib.parse import urlparse
from playwright.async_api import async_playwright


class MasterDashboardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.driver=await async_playwright().start()
        self.browser=await self.driver.chromium.launch()
        self.page=await self.browser.new_page(viewport={'width':1366,'height':768})
        self.errors,self.posts=[],[]
        self.page.on('pageerror',lambda error:self.errors.append(str(error)))
        self.status=dict(robot_enabled=True,whatsapp_configured=True,cloud=True,device_approval=False,
            browser_memory={'memory':{'used_bytes':1024*1048576,'limit_bytes':2048*1048576,'percent':50}},
            dsm_import={'enabled':True,'interval_hours':1,'status':'success','last_success':'2026-12-26T09:20:00','next_due':'2026-12-26T10:20:00','result':{'errors':[]}},
            mechanic_send={'enabled':True,'weekdays':'duminică–joi','time':'19:00','next_send':'2026-12-27T19:00:00','schedule_date':'2026-12-28','recipients':[{'name':'Mecanic test','appointments':2}],'missing_phones':[],'last_run':{'run_date':'2026-12-25','status':'success'}},
            pre_arrival={'enabled':True,'start_date':'2026-12-28','registrations':['B114TST'],'counts':{'sent':1},'worker_health':{'state':'running'},'issues':[],'cases':[]})
        async def route(req):
            request=req.request;path=urlparse(request.url).path
            if request.method=='POST':
                payload=request.post_data_json;self.posts.append((path,payload))
                if path.endswith('/import-settings'):
                    self.status['dsm_import'].update(payload)
                elif path.endswith('/robot'):
                    self.status['robot_enabled']=payload['enabled']
                await req.fulfill(json={'ok':True,'url':'https://master.test/provider-auth#test-grant'})
            elif path=='/master':
                await req.fulfill(body=Path('static/master.html').read_text(encoding='utf-8'),content_type='text/html')
            elif path.endswith('/status'):
                await req.fulfill(json=self.status)
            elif path.endswith('/pre-reception'):
                await req.fulfill(json={'cases':[],'orders':[]})
            elif path=='/acuratete/teste':
                await req.fulfill(body='<h1>Laborator de ofertare</h1>',content_type='text/html')
            else:
                await req.fulfill(json={'ok':True})
        await self.page.route('**/*',route)
        await self.page.goto('https://master.test/master')
        await self.page.wait_for_function("document.querySelector('#robot').textContent==='Robot activ'")

    async def asyncTearDown(self):
        await self.browser.close();await self.driver.stop()
        self.assertEqual(self.errors,[])

    async def test_lab_is_visible_above_fold_and_loading_never_mutates_settings(self):
        link=self.page.locator('#open-accuracy-lab')
        box=await link.bounding_box()
        self.assertLess(box['y']+box['height'],768)
        self.assertEqual(await link.get_attribute('href'),'/acuratete/teste')
        self.assertTrue(await self.page.locator('a[href="/acuratete"]').first.is_visible())
        self.assertTrue(await self.page.locator('#start').is_disabled())
        self.assertFalse(await self.page.locator('#stop').is_disabled())
        self.assertEqual(self.posts,[])
        self.assertEqual(await self.page.locator('form[action="/receptie/logout"]').count(),1)

    async def test_background_refresh_keeps_unsaved_inputs(self):
        await self.page.fill('#hours','7')
        await self.page.uncheck('#enabled')
        await self.page.fill('#arrival-start','2026-12-30')
        await self.page.fill('#arrival-registrations','B115TST')
        await self.page.fill('#new-password','unsaved-test-password')
        await self.page.evaluate('load();loadPilot()')
        self.assertEqual(await self.page.input_value('#hours'),'7')
        self.assertFalse(await self.page.is_checked('#enabled'))
        self.assertEqual(await self.page.input_value('#arrival-start'),'2026-12-30')
        self.assertEqual(await self.page.input_value('#arrival-registrations'),'B115TST')
        self.assertEqual(await self.page.input_value('#new-password'),'unsaved-test-password')
        self.assertEqual(self.posts,[])

    async def test_interval_save_keeps_existing_api_contract_and_other_controls(self):
        original=copy.deepcopy(self.status)
        await self.page.fill('#hours','3')
        await self.page.get_by_role('button',name='Salvează intervalul').click()
        await self.page.wait_for_function("document.querySelector('#notice').textContent.includes('efectuată')")
        self.assertEqual(self.posts,[('/api/dashboard/master/import-settings',{'enabled':True,'interval_hours':3})])
        self.assertEqual(self.status['robot_enabled'],original['robot_enabled'])
        self.assertEqual(self.status['pre_arrival'],original['pre_arrival'])

    async def test_dismissing_stop_confirmation_does_not_stop_robot(self):
        async def dismiss(dialog):await dialog.dismiss()
        self.page.once('dialog',dismiss)
        await self.page.locator('#stop').click()
        self.assertEqual(self.posts,[])
        self.assertTrue(self.status['robot_enabled'])

    async def test_test_panel_and_lab_navigation_do_not_start_tests(self):
        await self.page.locator('#pre-reception-tests summary').click()
        self.assertTrue(await self.page.locator('#pilot-retest').is_visible())
        self.assertEqual(self.posts,[])
        await self.page.locator('#open-accuracy-lab').click()
        self.assertEqual(urlparse(self.page.url).path,'/acuratete/teste')
        self.assertEqual(self.posts,[])

    async def test_provider_login_remains_an_explicit_action(self):
        await self.page.locator('#provider-login').click()
        link=self.page.locator('#notice a')
        await link.wait_for()
        self.assertEqual(await link.get_attribute('href'),'https://master.test/provider-auth#test-grant')
        self.assertEqual(self.posts,[('/api/dashboard/master/provider-login',{})])
        self.assertEqual(len(self.browser.contexts[0].pages),1)

    async def test_mobile_layout_has_no_page_horizontal_overflow(self):
        await self.page.set_viewport_size({'width':390,'height':844})
        self.assertLessEqual(await self.page.evaluate('document.documentElement.scrollWidth'),390)
        box=await self.page.locator('#open-accuracy-lab').bounding_box()
        self.assertGreaterEqual(box['x'],0)
        self.assertLessEqual(box['x']+box['width'],390)
        self.assertEqual(self.posts,[])


if __name__=='__main__':unittest.main()
