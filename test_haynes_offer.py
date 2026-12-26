"""Synthetic native read -> offer integration. No DSM or WhatsApp calls."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from fastapi import HTTPException
import haynes_offer as h
import haynes_local_bridge as b
from test_haynes_local_bridge import DOC, native, result

QUERY='Înlocuire plăcuțe frână față'


def defaults(source):
    value=source['technical_hours'];expected=round(value+.4,1)
    return dict(operation=source['resolved_operations'][0]['haynes_operation'],technical_hours=value,
                expected_hours=expected,booking_hours=round(expected+1,1),hourly_rate_ron=200)


class OfferTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.bridge=b.Store(Path(self.tmp.name)/'bridge.db')
        connection=self.bridge.pair(b.Pair(code=self.bridge.code()['code'],label='Synthetic laptop',document=DOC))
        self.auth='Bearer '+connection['token'];self.worker=connection['worker_id']
        self.row=dict(id=999,vin=DOC['vin'],symptom=QUERY)
        self.drafts={}
        self.core=SimpleNamespace(_request_by_id=lambda rid:self.row if rid==999 else None,
             _load_offer_drafts=lambda:self.drafts,_archive_ids=lambda:set(),_require_brake_axle=lambda row:None,
             _partial_tech_defaults=defaults)

    def start(self,query=QUERY):return h.start(self.core,999,h.Start(query=query),self.bridge)

    def complete(self,res=None):
        job=self.bridge.claim(self.auth)['job'];self.bridge.finish(self.auth,b.Completion(job_id=job['id'],lease_token=job['lease_token'],result=res or result()));return job

    def project(self):return h.project(999,self.drafts.get('999',{}),self.row,defaults,self.bridge)

    def test_native_time_automatically_completes_same_offer_with_its_rate_and_preserves_parts(self):
        raw=dict(hourly_rate_ron=300,parts_checklist=[{'code':'TEST','quantity':2}],notes='Advisor note',labour_vat_percent=21)
        self.drafts['999']=raw;self.start();job=self.complete()
        draft,status=self.project()
        self.assertEqual(status,'added_to_draft');self.assertEqual(draft['technical_hours'],.7)
        self.assertEqual(draft['expected_hours'],1.1);self.assertEqual(draft['hourly_rate_ron'],300)
        self.assertEqual(draft['labour_price_ron'],330);self.assertEqual(draft['labour_price_with_vat_ron'],399.3)
        self.assertEqual(len(draft['labour_operations']),1);self.assertFalse(draft['labour_reviewed'])
        self.assertEqual(draft['parts_checklist'],raw['parts_checklist']);self.assertEqual(draft['notes'],'Advisor note')
        self.assertNotIn('technical_hours',raw)
        self.assertEqual(self.project()[0],draft)
        self.assertEqual(h.project(999,raw,self.row,defaults,b.Store(self.bridge.path))[0],draft)
        view=h.view(self.core,999,self.bridge);self.assertEqual(view['application'],'added_to_draft')
        self.assertNotIn('parts_checklist',view['draft_patch']);self.assertNotIn('notes',view['draft_patch'])
        # Completion is persisted against the offer, not exposed to the source browser.
        self.assertNotIn('offer',job)

    def test_saving_parts_while_reading_does_not_invalidate_empty_labour(self):
        self.start();self.drafts['999']={**h.FIELDS,'parts_price_ron':200};self.complete()
        self.assertEqual(self.project()[1],'added_to_draft');self.assertEqual(self.project()[0]['parts_price_ron'],200)

    def test_existing_or_concurrently_edited_advisor_values_are_never_replaced(self):
        cases=[dict(technical_hours=2,labour_price_ron=600),dict(operation='Manual requested operation'),dict(labour_reviewed=True),dict(additional_hours=.5)]
        for raw in cases:
            self.drafts.clear();self.start();self.drafts['999']=copy.deepcopy(raw);self.complete()
            draft,status=self.project();self.assertEqual(status,'advisor_values_kept');self.assertEqual(draft,raw)
        self.drafts['999']=dict(technical_hours=4)
        self.start();self.complete();self.assertEqual(self.project()[0]['technical_hours'],4)

    def test_saved_native_rows_are_recognized_without_resetting_advisor_review(self):
        self.start();self.complete();draft,_=self.project();draft['labour_reviewed']=True
        self.drafts['999']=draft
        self.assertEqual(self.project()[1],'already_in_draft');self.assertTrue(self.project()[0]['labour_reviewed'])

    def test_wrong_vin_no_worker_ambiguous_worker_and_archived_request_cannot_start(self):
        self.row['vin']='WVWZZZ1KZAW000002'
        with self.assertRaises(HTTPException):self.start()
        self.row['vin']=DOC['vin'];self.core._archive_ids=lambda:{999}
        with self.assertRaises(HTTPException):self.start()
        self.core._archive_ids=lambda:set()
        self.bridge.pair(b.Pair(code=self.bridge.code()['code'],label='Other laptop',document=DOC))
        with self.assertRaises(HTTPException):self.start()
        self.assertTrue(h.start(self.core,999,h.Start(query=QUERY,worker_id=self.worker),self.bridge)['ok'])

    def test_job_deduplication_changed_scope_and_supersession_prevent_stale_assignment(self):
        first=self.start();again=self.start();self.assertEqual(first['id'],again['id']);self.assertTrue(again['duplicate'])
        self.complete();self.row['symptom']='Înlocuire discuri frână față'
        self.assertEqual(self.project()[1],'request_changed');self.assertEqual(self.project()[0],{})
        self.row['symptom']=QUERY;self.row['vin']='WVWZZZ1KZAW000002'
        self.assertEqual(self.project()[1],'request_changed')
        self.row['vin']=DOC['vin'];self.bridge.supersede_offer(999)
        self.assertIsNone(h.catalogue(999,self.row,self.bridge));self.assertEqual(self.project()[0],{})

    def test_compound_and_refused_reads_are_visible_but_never_auto_summed_into_quote(self):
        self.row['symptom']='Înlocuire plăcuțe frână față și spate'
        self.start(self.row['symptom']);self.complete(result(native(),native('11','Înlocuire plăcuţă de frână spate',.7)))
        self.assertEqual(self.project()[1],'needs_verification');self.assertEqual(self.project()[0],{})
        data=h.catalogue(999,self.row,self.bridge);self.assertEqual(data['resolved_operations'],[]);self.assertEqual(data['technical_hours'],0)
        self.assertEqual(len(h.view(self.core,999,self.bridge)['operations']),2)
        self.row['symptom']=QUERY;self.start();self.complete(b.LocalResult(status='read_forbidden'))
        self.assertEqual(self.project()[0],{});self.assertEqual(h.view(self.core,999,self.bridge)['status'],'read_forbidden')

    def test_zero_rate_and_absent_identity_do_not_generate_a_price(self):
        self.drafts['999']={'hourly_rate_ron':0};self.start();self.complete()
        self.assertEqual(self.project()[1],'needs_verification');self.assertNotIn('labour_price_ron',self.project()[0])
        self.row['vin']=''
        with self.assertRaises(HTTPException):self.start()

    def test_disconnected_laptop_and_later_archival_are_visible_without_auto_completion(self):
        self.start()
        with self.bridge.db() as db:db.execute('UPDATE workers SET last_seen=0')
        self.assertEqual(h.view(self.core,999,self.bridge)['status'],'worker_unavailable')
        self.bridge.heartbeat(self.auth,b.Identity(**DOC));self.complete()
        self.core._archive_ids=lambda:{999}
        self.assertEqual(h.view(self.core,999,self.bridge)['application'],'request_changed')

    def test_existing_archive_is_inspected_without_archiving_any_other_request(self):
        import sqlite3
        from contextlib import closing
        db=Path(self.tmp.name)/'requests.db'
        self.assertFalse(h.archived_request(db,999));self.assertFalse(db.exists())
        with closing(sqlite3.connect(db)) as conn,conn:
            conn.execute('CREATE TABLE request_archive(request_id INTEGER PRIMARY KEY)')
            conn.execute('INSERT INTO request_archive VALUES(998)')
        before=db.read_bytes()
        self.assertTrue(h.archived_request(db,998));self.assertFalse(h.archived_request(db,999))
        self.assertEqual(db.read_bytes(),before)

    def test_standard_labour_pipeline_prefers_paired_laptop_without_launching_other_providers(self):
        import app
        with patch.object(h,'store',return_value=self.bridge),patch.object(app.POLICY,'require_robot'),\
             patch.object(app,'_request_by_id',return_value=self.row),patch.object(app,'_archive_ids',return_value=set()),\
             patch.object(app,'_load_offer_drafts',return_value=self.drafts),patch.object(app,'_load_robot_jobs') as legacy:
            value=app.request_technician_start(999)
        self.assertEqual(value['pipeline'],'haynes_local_offer');legacy.assert_not_called()

    def test_actual_offer_functions_read_the_persisted_norm_without_sending_or_modifying_dsm(self):
        import app
        self.core._partial_tech_defaults=app._partial_tech_defaults
        self.start();self.complete()
        with patch.object(b,'store',return_value=self.bridge),patch.object(h,'store',return_value=self.bridge),\
             patch.object(app,'_request_by_id',return_value=self.row),patch.object(app,'_load_offer_drafts',return_value=self.drafts),\
             patch.object(app,'send_whatsapp_notification') as send:
            draft=app._draft_for_request(999);tech=app._load_technician_result(999)
            self.assertEqual(draft['technical_hours'],.7);self.assertEqual(tech['status'],'ready')
            self.assertEqual(draft['labour_price_ron'],220);self.assertFalse(draft['labour_reviewed']);send.assert_not_called()
            # Saving materializes the same rows via the established offer writer.
            saved={}
            with patch.object(app,'_save_draft_for_request',side_effect=lambda rid,value:saved.update(value)):
                app._persist_offer_draft(999,app.OfferDraftInput(**draft))
            self.assertEqual(saved['labour_operations'][0]['hours'],.7);self.assertEqual(saved['labour_price_with_vat_ron'],266.2)


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_quote_form_receives_norm_and_keeps_unsaved_parts_or_advisor_labour(self):
        import app
        from contextlib import ExitStack
        from playwright.async_api import async_playwright
        state=dict(ok=True,id='test-job',status='ready',application='added_to_draft',message='Timpi găsiți',
            operations=[dict(haynes_operation='Înlocuire plăcuţe de frână faţă',technical_hours=.7)],missing_operations=[],
            draft_patch=dict(operation='Înlocuire plăcuţe de frână faţă',technical_hours=.7,expected_hours=1.1,
                booking_hours=2.1,hourly_rate_ron=200,labour_price_ron=220,labour_reviewed=False,
                labour_operations=[dict(id='brake_pads_front',name='Înlocuire plăcuţe de frână faţă',hours=.7,source='Haynes local')]))
        with ExitStack() as stack:
            for key,value in dict(_request_by_id=dict(id=999,vin=DOC['vin'],symptom=QUERY),_load_request_offer_result={},
                _load_offer_selections={},_load_technician_result={},_draft_for_request={},_load_robot_jobs=[]).items():
                stack.enter_context(patch.object(app,key,return_value=value))
            html=app.request_unified_offer_page(999)
        async with async_playwright() as driver:
            if not Path(driver.chromium.executable_path).exists():self.skipTest('Playwright Chromium not installed')
            browser=await driver.chromium.launch(headless=True,args=['--no-sandbox'])
            try:
                for manual_labour in (False,True):
                    page=await browser.new_page();phase='not_started'
                    async def route(req):
                        nonlocal phase
                        path=req.request.url
                        if path.endswith('/static/haynes_offer.js') or path.endswith('/static/offer_search.js'):
                            await req.fulfill(body=Path('static',path.rsplit('/',1)[1]).read_text(encoding='utf-8'),content_type='application/javascript')
                        elif path.endswith('/haynes-local-start'):
                            phase='running';await req.fulfill(json={'ok':True})
                        elif path.endswith('/haynes-local'):
                            await req.fulfill(json=state if phase=='ready' else dict(ok=True,status=phase,message='În lucru',application='waiting'))
                        elif '/search-status?' in path:
                            from offer_search_status import build
                            await req.fulfill(json=build({},{}))
                        else:await req.fulfill(body='')
                    await page.route('**/*',route);await page.goto('https://fixture.invalid/');await page.set_content(html)
                    await page.wait_for_function('!!window.AlbatrosHaynesOffer')
                    await page.locator('#notes').fill('Notă editată nesalvată')
                    async with page.expect_response('**/haynes-local-start'):
                        await page.locator('#labour_only_btn').click()
                    if manual_labour:await page.locator('#technical_hours').fill('3')
                    phase='ready'
                    if manual_labour:
                        await page.wait_for_function("document.getElementById('haynes_offer_status').textContent.includes('modificate pe ecran')")
                        self.assertEqual(await page.locator('#technical_hours').input_value(),'3')
                    else:
                        await page.wait_for_function("document.getElementById('haynes_offer_status').textContent.includes('completate automat')")
                        self.assertEqual(float(await page.locator('#technical_hours').input_value()),.7)
                        self.assertEqual(float(await page.locator('#labour_price_ron').input_value()),220)
                        self.assertEqual(await page.locator('.labour-operation-row').count(),1)
                        self.assertFalse(await page.locator('#labour_reviewed').is_checked())
                        # Repeated polling never appends the same row a second time.
                        self.assertEqual(await page.locator('.labour-operation-hours').input_value(),'0.7')
                    self.assertEqual(await page.locator('#notes').input_value(),'Notă editată nesalvată')
                    await page.close()
            finally:await browser.close()


if __name__=='__main__':unittest.main()
