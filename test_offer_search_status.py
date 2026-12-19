import json
from pathlib import Path
import unittest
from playwright.async_api import async_playwright
from offer_search_status import build


class StatusTests(unittest.TestCase):
    def test_quote_has_only_two_search_actions_and_conversation_link(self):
        from contextlib import ExitStack
        from unittest.mock import patch
        import app
        with ExitStack() as stack:
            for name,value in {'_request_by_id':{'id':999,'symptom':'Schimb termostat'},'_load_request_offer_result':{},
                               '_load_offer_selections':{},'_load_technician_result':{},'_draft_for_request':{},'_load_robot_jobs':[]}.items():
                stack.enter_context(patch.object(app,name,return_value=value))
            page=app.request_unified_offer_page(999)
        self.assertNotIn('crawler_search_btn',page);self.assertNotIn('loadSearchComparison()',page)
        self.assertIn('href="/conversatie/999"',page)
        self.assertIn('/static/offer_search.js',page)
        self.assertEqual(page.count('onclick="startAllSearches()"'),1)
        self.assertEqual(page.count('onclick="startLabourOnly()"'),1)

    def test_parts_ready_is_not_overall_success_if_labour_failed(self):
        value=build({'status':'ready'},{'status':'error','message':'Catalog indisponibil'})
        self.assertEqual(value['status'],'needs_verification');self.assertTrue(value['finished'])

    def test_labour_only_does_not_wait_for_parts(self):
        self.assertEqual(build({'status':'not_started'},{'status':'ready'},'labour_only')['status'],'ready')

    def test_running_partial_and_not_started_are_distinct(self):
        self.assertFalse(build({'status':'not_started'},{'status':'not_started'})['finished'])
        self.assertEqual(build({'status':'running'},{'status':'error'})['status'],'running')
        self.assertEqual(build({'status':'partial'},{'status':'ready'})['status'],'needs_verification')


class FeedbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.p=await async_playwright().start();self.browser=await self.p.chromium.launch()
        self.page=await self.browser.new_page()
        self.phase='not_started';self.failure=False
        async def route(req):
            if '/search-status?' in req.request.url:
                state=build({'status':'not_started'},{'status':self.phase},'labour_only')
                await req.fulfill(json=state)
            elif req.request.url.endswith('/labour-only-start'):
                if self.failure:await req.abort('failed')
                else:
                    self.phase='needs_vehicle_data';await req.fulfill(json={'ok':True,'labour':{'ok':True}})
            else:await req.fulfill(body='')
        await self.page.route('**/*',route)
        await self.page.goto('https://test.invalid/')
        await self.page.set_content('''<section id="offer-search" data-request-id="42"><input id="search_query" value="Schimb termostat"><input id="draft" value="nesalvat"><button id="all_search_btn" onclick="startAllSearches()">Piese și manoperă</button><button id="labour_only_btn" onclick="startLabourOnly()">Timpi</button><div id="all_search_status"></div></section>''')
        await self.page.add_script_tag(content=Path('static/offer_search.js').read_text(encoding='utf-8'))
        await self.page.wait_for_function("document.querySelector('#all_search_status').textContent.includes('Alege')")

    async def asyncTearDown(self):
        await self.browser.close();await self.p.stop()

    async def test_terminal_failure_is_visible_and_unsaved_form_is_preserved(self):
        await self.page.click('#labour_only_btn')
        await self.page.wait_for_selector('#all_search_status[data-tone=error]')
        self.assertIn('Date vehicul de confirmat',await self.page.inner_text('#all_search_status'))
        self.assertEqual(await self.page.input_value('#draft'),'nesalvat')
        self.assertFalse(await self.page.is_disabled('#labour_only_btn'))
        self.assertEqual(await self.page.locator('button',has_text='Afișează rezultatele').count(),1)

    async def test_network_failure_is_visible_and_button_can_be_retried(self):
        self.failure=True
        await self.page.click('#labour_only_btn')
        await self.page.wait_for_selector('#all_search_status[data-tone=error]')
        self.assertIn('nu a putut fi confirmată',await self.page.inner_text('#all_search_status'))
        self.assertFalse(await self.page.is_disabled('#labour_only_btn'))


if __name__=='__main__':unittest.main()
