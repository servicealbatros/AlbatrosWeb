"""Run in a separate process: uses a new empty database and dummy secrets."""
import gc
import hashlib
import hmac
import os
from pathlib import Path
import tempfile
import unittest

_test_data = tempfile.TemporaryDirectory()
os.environ.update({
    "ALBATROS_DATA_DIR": _test_data.name,
    "ALBATROS_OFFERING_DIR": str(Path(_test_data.name) / "offering"),
    "OPENAI_API_KEY": "test-placeholder",
    "ADMIN_API_TOKEN": "test-administrator-secret",
    "RECEPTION_DASHBOARD_USER": "test-user",
    "RECEPTION_DASHBOARD_PASSWORD": "test-password",
    "DASHBOARD_SESSION_SECRET": "test-signed-session-secret",
    "ROBOT_ENABLED": "false",
    "BETA_MODE": "true",
    "WHATSAPP_APP_SECRET": "test-meta-secret",
    "WHATSAPP_VERIFY_TOKEN": "test-verification",
    "WHATSAPP_ACCESS_TOKEN": "",
    "ALLOWED_RECEPTION_IPS": "",
})

from starlette.testclient import TestClient
from cloud_app import app
from security import POLICY


class CloudAccessTests(unittest.TestCase):
    def test_haynes_offer_queue_requires_advisor_action_and_has_no_dsm_or_message_side_effects(self):
        import app as core
        import haynes_offer as offer
        import haynes_local_bridge as bridge
        from unittest.mock import patch,AsyncMock
        from test_haynes_local_bridge import DOC
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'RECEPTION_BRIDGE_URL':''}):
            store=bridge.Store(Path(root)/'bridge.db')
            store.pair(bridge.Pair(code=store.code()['code'],label='Test',document=DOC))
            row={'id':999,'vin':DOC['vin'],'symptom':'Înlocuire plăcuțe frână față'}
            with patch.object(bridge,'store',return_value=store),patch.object(offer,'store',return_value=store),\
                 patch.object(core,'_request_by_id',return_value=row),patch.object(core,'_archive_ids',return_value=set()),\
                 patch.object(core,'_load_offer_drafts',return_value={}),patch.object(core.POLICY,'require_robot'),\
                 patch.object(core,'send_whatsapp_notification',AsyncMock()) as send,\
                 TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.94',50000)) as client:
                path='/api/requests/999/haynes-local';master={'Authorization':'Bearer test-administrator-secret'}
                self.assertEqual(client.get(path).status_code,401)
                self.assertEqual(client.post(path+'-start',json={}).status_code,401)
                self.assertEqual(client.post(path+'-start',json={},headers=master).status_code,403)
                headers={**master,'X-Human-Action':'extract-haynes-offer'}
                self.assertEqual(client.post(path+'-start',json={'save_in_dsm':True},headers=headers).status_code,422)
                self.assertEqual(client.post(path+'-start',json={},headers=headers).status_code,200)
                listing=client.get(path,headers=master).json();self.assertEqual(listing['status'],'queued')
                self.assertIsNone(listing['draft_patch']);send.assert_not_awaited()

    def test_local_haynes_worker_has_no_dashboard_role_or_arbitrary_public_paths(self):
        import haynes_local_bridge as bridge
        from unittest.mock import patch
        doc=dict(transaction_id='9',vin='WVWZZZ1KZAW000001',model_id='100',repair_type_id='200',vehicle='Test')
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,{'RECEPTION_BRIDGE_URL':''}):
            store=bridge.Store(Path(root)/'bridge.db')
            with patch.object(bridge,'store',return_value=store),TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.93',50000)) as client:
                master={'Authorization':'Bearer test-administrator-secret'}
                base='/api/dashboard/master/haynes-local'
                self.assertEqual(client.get(base).status_code,401)
                self.assertEqual(client.get('/acuratete/haynes-local').status_code,401)
                self.assertEqual(client.post('/api/haynes-local/claim').status_code,401)
                code=client.post(base+'/pairing',headers=master).json()['code']
                pair=client.post('/api/haynes-local/pair',json=dict(code=code,label='Test',document=doc))
                self.assertEqual(pair.status_code,200)
                key={'Authorization':'Bearer '+pair.json()['token']}
                self.assertEqual(client.post('/api/haynes-local/claim',headers=key).json(),{'job':None})
                for path in (base,'/api/requests','/api/haynes-local/anything','/api/haynes-local/claim','/acuratete/haynes-local'):
                    self.assertEqual(client.get(path,headers=key).status_code,401,path)
                self.assertEqual(client.post(base+'/jobs',headers=key,json={}).status_code,401)
                self.assertEqual(client.get(base,headers=master).status_code,200)
                self.assertEqual(client.get('/acuratete/haynes-local',headers=master).status_code,200)

    def test_quote_laboratory_is_separate_and_requires_master(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {'RECEPTION_BRIDGE_URL':''}):
            with TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.85',50000)) as client:
                path='/api/dashboard/master/quote-tests'
                self.assertEqual(client.get(path).status_code,401)
                self.assertEqual(client.get('/acuratete/teste').status_code,401)
                headers={'Authorization':'Bearer test-administrator-secret'}
                self.assertEqual(client.get(path,headers=headers).status_code,200)
                self.assertEqual(client.get('/acuratete/teste',headers=headers).status_code,200)
                self.assertEqual(client.post(path+'/batches',json={},headers=headers).status_code,403)

    def test_warranty_register_and_staff_permissions_require_dashboard_and_master(self):
        import app as core
        from unittest.mock import patch
        from scheduler import init_scheduler_db
        with tempfile.TemporaryDirectory() as root:
            db = Path(root)/'warranty.db'
            init_scheduler_db(db)
            with patch.object(core, 'DB_PATH', db), patch.dict(os.environ, {'RECEPTION_BRIDGE_URL': ''}):
                client = TestClient(app, base_url='https://app.servicealbatros.ro', client=('192.0.2.85', 50000))
                path = '/api/dashboard/master/workshop-staff/bogdan'
                data = {'phone': '0700100011', 'active': True}
                headers = {'Authorization': 'Bearer test-administrator-secret'}
                self.assertEqual(client.get('/api/dashboard/warranties').status_code, 401)
                self.assertEqual(client.get('/cereri/garantii').status_code, 401)
                self.assertEqual(client.post(path, json=data).status_code, 401)
                self.assertEqual(client.post(path, json=data, headers=headers).status_code, 403)
                saved = client.post(path, json=data, headers={**headers, 'X-Human-Action': 'register-workshop-staff'})
                self.assertEqual(saved.status_code, 200)
                self.assertNotIn('40700100011', saved.text)
                self.assertEqual(client.get('/api/dashboard/workshop-staff', headers=headers).status_code, 200)
                self.assertEqual(client.get('/cereri/garantii', headers=headers).status_code, 200)
                warranty = {'registration': 'B700TST', 'author_id': 'bogdan', 'description': 'Zgomot revenit'}
                self.assertEqual(client.post('/api/dashboard/warranties', json=warranty, headers=headers).status_code, 403)
                created = client.post('/api/dashboard/warranties', json=warranty, headers={**headers, 'X-Human-Action': 'manage-warranty'})
                self.assertEqual(created.status_code, 200)
                self.assertEqual(client.get('/api/dashboard/warranties/count', headers=headers).json()['pending'], 1)
                ident = created.json()['id']
                path = f'/api/dashboard/warranties/{ident}/messages'
                entry = {'request_key':'cloud-entry-001','author_id':'bogdan','message':'Remediat', 'hours':'1,5','parts':'garnitură x1'}
                self.assertEqual(client.post(path, json=entry, headers=headers).status_code, 403)
                saved = client.post(path, json=entry, headers={**headers, 'X-Human-Action':'manage-warranty'})
                self.assertEqual(saved.status_code, 200)
                self.assertEqual(client.post(path, json=entry, headers={**headers, 'X-Human-Action':'manage-warranty'}).json()['id'], saved.json()['id'])
                listing = client.get('/api/dashboard/warranties', headers=headers).json()
                self.assertEqual(listing['monthly']['worked_minutes'], 90)
                void_path = path+'/'+str(saved.json()['id'])+'/void'
                self.assertEqual(client.post(void_path, json={'reason':'Wrong time'}, headers=headers).status_code, 403)
                self.assertEqual(client.post(void_path, json={'reason':'Wrong time'}, headers={**headers,'X-Human-Action':'correct-warranty-entry'}).status_code, 200)
                self.assertEqual(client.get('/api/dashboard/warranties', headers=headers).json()['monthly']['worked_minutes'], 0)
                self.assertEqual(client.get('/api/dashboard/warranties?month=2026-13', headers=headers).status_code, 422)
                client.close()
            gc.collect()

    def test_offer_queue_requires_master_and_exact_preview_before_apply(self):
        from unittest.mock import AsyncMock,patch
        path='/api/dashboard/master/dsm-offer-queue';headers={'Authorization':'Bearer test-administrator-secret'}
        with patch.dict(os.environ,{'RECEPTION_BRIDGE_URL':''}),patch('dsm_offer_queue.reconcile',AsyncMock(return_value={'ok':True})) as reconcile:
            client=TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.91',50000))
            self.assertEqual(client.post(path,json={'apply':False}).status_code,401);reconcile.assert_not_awaited()
            self.assertEqual(client.post(path,json={'apply':False},headers=headers).status_code,200)
            self.assertEqual(client.post(path,json={'apply':True},headers=headers).status_code,403)
            self.assertEqual(client.post(path,json={'apply':True,'expected_plan_hash':'hash'},headers={**headers,'X-Human-Action':'reconcile-dsm-offer-queue'}).status_code,200)

    def test_native_lifecycle_cleanup_requires_master_and_preview_confirmation(self):
        from unittest.mock import AsyncMock,patch
        path='/api/dashboard/master/dsm-request-lifecycle'
        headers={'Authorization':'Bearer test-administrator-secret'}
        with patch.dict(os.environ,{'RECEPTION_BRIDGE_URL':''}), \
             patch('dsm_request_lifecycle.reconcile',AsyncMock(return_value={'ok':True})) as reconcile:
            client=TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.90',50000))
            self.assertEqual(client.post(path,json={'apply':False}).status_code,401);reconcile.assert_not_awaited()
            self.assertEqual(client.post(path,json={'apply':False},headers=headers).status_code,200)
            self.assertEqual(client.post(path,json={'apply':True},headers=headers).status_code,403)
            self.assertEqual(client.post(path,json={'apply':True,'expected_plan_hash':'hash'},headers={**headers,'X-Human-Action':'reconcile-dsm-request-lifecycle'}).status_code,200)

    def test_recheck_slot_repair_is_master_only_and_apply_requires_human_action(self):
        from unittest.mock import AsyncMock,patch
        path='/api/dashboard/master/vehicle-rechecks/17/fit-free-slot'
        data={'date':'2026-12-21','apply':False}
        headers={'Authorization':'Bearer test-administrator-secret'}
        with patch.dict(os.environ,{'RECEPTION_BRIDGE_URL':''}), \
             patch('dsm_schedule_sync.read_dsm_schedule',AsyncMock(return_value=[])) as read, \
             patch('recheck_slot_repair.fit',return_value={'ok':True}) as fit, \
             patch('app.send_whatsapp_notification',AsyncMock()) as send:
            client=TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.89',50000))
            self.assertEqual(client.post(path,json=data).status_code,401);read.assert_not_awaited()
            self.assertEqual(client.post(path,json=data,headers=headers).status_code,200)
            fit.assert_called_once()
            self.assertEqual(client.post(path,json={**data,'apply':True},headers=headers).status_code,403)
            self.assertEqual(client.post(path,json={**data,'apply':True},headers={**headers,'X-Human-Action':'fit-recheck-free-slot'}).status_code,200)
            send.assert_not_awaited()

    def test_return_audit_is_read_only_master_only(self):
        from unittest.mock import patch
        path='/api/dashboard/master/vehicle-rechecks?appointment_id=17'
        with patch.dict(os.environ, {'RECEPTION_BRIDGE_URL':''}),patch('vehicle_recheck.audit',return_value=[]) as read:
            client=TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.79',50000))
            self.assertEqual(client.get(path).status_code,401);read.assert_not_called()
            response=client.get(path,headers={'Authorization':'Bearer test-administrator-secret'})
            self.assertEqual(response.status_code,200);self.assertEqual(response.json(),{'rows':[]})
            self.assertEqual(client.post(path,headers={'Authorization':'Bearer test-administrator-secret'},json={}).status_code,405)
    def test_engineer_return_requires_authenticated_human_action(self):
        from unittest.mock import AsyncMock, patch
        path='/api/dashboard/vehicle-ready/17/return-to-work'
        headers={'Origin':'https://app.servicealbatros.ro','X-Human-Action':'return-ready-to-work'}
        with patch.dict(os.environ, {'DASHBOARD_DEVICE_APPROVAL':'false','RECEPTION_BRIDGE_URL':''}), \
             patch('vehicle_recheck.return_to_work',AsyncMock(return_value={'ok':True})) as action:
            client=TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.78',50000))
            self.assertEqual(client.post(path,json={},headers=headers).status_code,401)
            action.assert_not_awaited()
            client.post('/receptie/login',data={'username':'test-user','password':'test-password'},follow_redirects=False)
            self.assertEqual(client.post(path,json={}).status_code,403)
            action.assert_not_awaited()
            self.assertEqual(client.post(path,json={},headers=headers).status_code,200)
            action.assert_awaited_once()

    def test_ready_vehicle_pending_count_is_authenticated_and_preserves_exact_selection(self):
        from unittest.mock import patch
        import app as core
        rows = [dict(id=17,notification_status=None,delivery_status=None),
                dict(id=18,notification_status='sent',delivery_status='accepted_by_meta'),
                dict(id=19,notification_status='sent',delivery_status='failed'),
                dict(id=20,notification_status='cancelled',delivery_status=None)]
        with patch.dict(os.environ, {'DASHBOARD_DEVICE_APPROVAL':'false','RECEPTION_BRIDGE_URL':''}), \
             patch('vehicle_ready.listing',return_value=rows) as read:
            # Keep this fixture's login separate from the shared tests' rate limit.
            client = TestClient(app,base_url='https://app.servicealbatros.ro',client=('192.0.2.77',50000))
            self.assertEqual(client.get('/api/dashboard/vehicle-ready').status_code,401)
            read.assert_not_called()
            client.post('/receptie/login',data={'username':'test-user','password':'test-password'},follow_redirects=False)
            response = client.get('/api/dashboard/vehicle-ready')
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()['pending_count'],2)
            self.assertEqual(len(response.json()['rows']),4)
            self.assertEqual(response.headers['cache-control'],'no-store')
            read.assert_called_with(core.DB_PATH,None)
            self.assertEqual(client.get('/api/dashboard/vehicle-ready?appointment_id=17').status_code,200)
            read.assert_called_with(core.DB_PATH,17)
            self.assertEqual(client.get('/api/dashboard/vehicle-ready?appointment_id=-1').status_code,422)
            path = '/api/dashboard/vehicle-ready/17/cancel-notification'
            headers = {'Origin':'https://app.servicealbatros.ro',
                       'X-Human-Action':'cancel-vehicle-ready-notification'}
            data = {'client_present':True,'updated_at':'fixture-version'}
            with patch('vehicle_ready.cancel_notification',return_value={'ok':True}) as cancel:
                self.assertEqual(client.post(path,json=data,headers={'Origin':headers['Origin']}).status_code,403)
                self.assertEqual(client.post(path,json=data,headers={**headers,'Origin':'https://other.invalid'}).status_code,403)
                self.assertEqual(client.post(path,json=[],headers=headers).status_code,422)
                cancel.assert_not_called()
                self.assertEqual(client.post(path,json=data,headers=headers).status_code,200)
                cancel.assert_called_once_with(core.DB_PATH,17,data,'test-user')
                cancel.side_effect = ValueError('Starea s-a schimbat.')
                self.assertEqual(client.post(path,json=data,headers=headers).status_code,409)

    def test_reception_review_is_available_to_advisors_with_existing_login_and_origin_rules(self):
        from unittest.mock import patch
        fixture = {'checked_at': None, 'rows': [], 'counts': None, 'refreshing': True}
        with patch.dict(os.environ, {'DASHBOARD_DEVICE_APPROVAL': 'false', 'RECEPTION_BRIDGE_URL': ''}), patch('dsm_reception_review.start', return_value=fixture):
            client = TestClient(app, base_url='https://app.servicealbatros.ro')
            self.assertEqual(client.get('/api/dashboard/dsm-reception-review').status_code, 401)
            self.assertEqual(client.get('/cereri/comenzi-incomplete-dsm').status_code, 401)
            client.post('/receptie/login', data={'username': 'test-user', 'password': 'test-password'}, follow_redirects=False)
            self.assertEqual(client.get('/api/dashboard/dsm-reception-review').status_code, 200)
            self.assertEqual(client.get('/cereri/comenzi-incomplete-dsm').status_code, 200)
            self.assertIn('dsm-reception-card', client.get('/cereri').text)
            self.assertEqual(client.post('/api/dashboard/dsm-reception-review/refresh', headers={'Origin': 'https://other.invalid'}).status_code, 403)
            self.assertEqual(client.post('/api/dashboard/dsm-reception-review/refresh', headers={'Origin': 'https://app.servicealbatros.ro'}).status_code, 200)

    def test_evening_tick_sends_tomorrow_once_and_skips_friday_and_saturday(self):
        import asyncio
        import app as core
        from datetime import datetime
        from tempfile import TemporaryDirectory
        from unittest.mock import AsyncMock, PropertyMock, patch
        async def run():
            with TemporaryDirectory() as root, patch.object(core, 'DB_PATH', Path(root) / 'scheduler.db'), patch.object(
                    type(POLICY), 'robot_enabled', new_callable=PropertyMock, return_value=True), patch.dict(os.environ, {
                    'MECHANIC_SCHEDULE_SEND_TIME':'19:00', 'MECHANIC_SCHEDULE_AUTOMATIC_ENABLED':'true'}), patch.object(
                    core, '_send_all_technician_schedules_for_date', AsyncMock(return_value={'ok':True})) as send:
                await core._mechanic_schedule_tick(datetime(2026,10,16,19))
                await core._mechanic_schedule_tick(datetime(2026,10,17,19))
                await core._mechanic_schedule_tick(datetime(2026,10,15,8))
                send.assert_not_awaited()
                await core._mechanic_schedule_tick(datetime(2026,10,15,18,59))
                send.assert_not_awaited()
                await core._mechanic_schedule_tick(datetime(2026,10,15,19))
                await core._mechanic_schedule_tick(datetime(2026,10,15,19,1))
                self.assertEqual(send.await_count, 1)
                self.assertEqual(send.call_args.args[0],datetime(2026,10,16))
                self.assertTrue(send.call_args.kwargs['automatic'])
                await core._mechanic_schedule_tick(datetime(2026,10,18,19))
                await core._mechanic_schedule_tick(datetime(2026,10,18,19,1))
                self.assertEqual(send.await_count,2)
                self.assertEqual(send.call_args.args[0],datetime(2026,10,19))
        asyncio.run(run())

    def test_evening_readiness_counts_next_days_appointments(self):
        from datetime import datetime
        from unittest.mock import patch
        from mechanic_schedule_clock import ROMANIA
        import app as core
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026,12,16,18,tzinfo=ROMANIA)
        with patch.object(core,'datetime',Clock), patch.dict(os.environ,{'MECHANIC_SCHEDULE_SEND_TIME':'19:00'}), \
             patch.object(core,'scheduler_list_appointments',return_value=[{'id':1,'technician_id':7,'status':'programat'}]) as jobs, \
             patch.object(core,'scheduler_list_technicians',return_value=[{'id':7,'name':'Fixture mechanic','phone':'0700100003'}]), \
             patch.object(core,'_last_mechanic_send_run',return_value=None):
            result=core._mechanic_send_readiness()
        self.assertEqual(result['next_send'],'2026-12-16T19:00:00+02:00')
        self.assertEqual(result['schedule_date'],'2026-12-17')
        self.assertEqual(result['weekdays'],'duminică–joi')
        self.assertTrue(result['for_next_day'])
        self.assertEqual(result['recipients'][0]['appointments'],1)
        jobs.assert_called_once_with(core.DB_PATH,'2026-12-17T00:00:00','2026-12-18T00:00:00')

    def test_automatic_batch_skips_already_accepted_employee_after_retry(self):
        import asyncio
        import app as core
        from datetime import datetime
        from tempfile import TemporaryDirectory
        from unittest.mock import AsyncMock, patch
        from dsm_schedule_sync import ensure_automation_tables
        async def run():
            with TemporaryDirectory() as root:
                db = Path(root) / 'scheduler.db'
                ensure_automation_tables(db)
                employee = {'id':1,'name':'Fixture employee','phone':'0700100003'}
                jobs = [{'id':1,'technician_id':1,'start_at':'2026-10-15T08:30:00','end_at':'2026-10-15T10:30:00','operations':'Revizie','registration':'TEST','vehicle':'Fixture'}]
                with patch.object(core,'DB_PATH',db), patch.object(core,'scheduler_list_technicians',return_value=[employee]), patch.object(
                        core,'scheduler_list_appointments',return_value=jobs), patch.object(core,'send_whatsapp_notification',AsyncMock(return_value={'messages':[{'id':'fixture-message'}]})) as send, patch.object(
                        core.asyncio,'sleep',AsyncMock()), patch.dict(core.WHATSAPP_DELIVERY_STATUS,{},clear=True), patch(
                        'dsm_schedule_vehicles.enrich_appointments', AsyncMock()) as vehicles:
                    first = await core._send_all_technician_schedules_for_date(datetime(2026,10,15),automatic=True)
                    second = await core._send_all_technician_schedules_for_date(datetime(2026,10,15),automatic=True)
                    self.assertEqual(send.await_count,1)
                    self.assertEqual(len(first['sent']),1)
                    self.assertEqual(second['skipped'][0]['reason'],'deja trimis astăzi')
                    vehicles.assert_awaited_once_with(db, jobs, refresh=True)
        asyncio.run(run())

    def test_password_login_without_device_approval_and_separate_master_access(self):
        from unittest.mock import patch
        import app as core
        core.init_scheduler_db(core.DB_PATH)
        core.ensure_automation_tables(core.DB_PATH)
        with patch.dict(os.environ, {'DASHBOARD_DEVICE_APPROVAL': 'false', 'MASTER_DASHBOARD_USER': 'master',
                'MASTER_DASHBOARD_PASSWORD': 'distinct-master-password', 'RECEPTION_BRIDGE_URL': '', 'ALBATROS_PROVIDER_TEST_CONSOLE':'true'}):
            client = TestClient(app, base_url='https://app.servicealbatros.ro')
            with patch.object(core, '_load_conversation_for_request') as history:
                self.assertIn(client.get('/conversatie/42', follow_redirects=False).status_code, (303, 401))
                history.assert_not_called()
            self.assertEqual(client.post('/receptie/login', data={'username': 'test-user', 'password': 'wrong'}).status_code, 401)
            result = client.post('/receptie/login', data={'username': 'test-user', 'password': 'test-password'}, follow_redirects=False)
            self.assertEqual(result.status_code, 303)
            self.assertNotIn('albatros_device', client.cookies)
            self.assertEqual(client.get('/api/dashboard/master/status').status_code, 403)
            self.assertEqual(client.post('/api/dashboard/master/provider-login',json={},headers={'Origin':'https://app.servicealbatros.ro'}).status_code,403)
            dashboard = client.get('/cereri')
            self.assertIn('action="/receptie/logout"', dashboard.text)
            self.assertEqual(dashboard.text.count('id="albatros-navigation-style"'), 1)
            self.assertNotIn('--albatros-nav-icon', dashboard.text)
            self.assertIn('window.AlbatrosReadyAlerts = {refresh}', dashboard.text)
            self.assertNotIn('<script src="/static/vehicle_ready_advisor_alerts.js">', dashboard.text)
            self.assertIn('data-summary="oferte_acceptate"', dashboard.text)
            self.assertIn('id="dsm-reception-card"', dashboard.text)
            self.assertIn('id="menuConversationLink"', dashboard.text)
            with patch.object(core, '_request_by_id', return_value={'id':42,'registration':'B101TST'}), patch.object(
                    core, '_load_conversation_for_request', return_value=([{'direction':'client','text':'Fixture history'}], True)):
                conversation = client.get('/conversatie/42')
                self.assertEqual(conversation.status_code, 200)
                self.assertIn('Fixture history', conversation.text)
            scheduler = client.get('/programator')
            self.assertIn('window.AlbatrosReadyAlerts = {refresh}', scheduler.text)
            self.assertIn('data-ready-advisor-alert', scheduler.text)
            self.assertEqual(scheduler.text.count('id="albatros-navigation-style"'), 1)
            self.assertNotIn('id="dsm-reception-card"', scheduler.text)
            self.assertNotIn('src="/static/dsm_reception_card.js', scheduler.text)
            result = client.post('/receptie/logout', headers={'Origin':'https://app.servicealbatros.ro'}, follow_redirects=False)
            self.assertEqual(result.headers['location'], '/receptie/login')
            self.assertNotIn('albatros_reception', client.cookies)
            self.assertEqual(client.get('/api/dashboard/master/status').status_code, 401)
            result = client.post('/receptie/login', data={'username': 'master', 'password': 'distinct-master-password'}, follow_redirects=False)
            self.assertEqual(result.headers['location'], '/master')
            self.assertEqual(client.get('/api/dashboard/master/status').status_code, 200)
            grant = client.post('/api/dashboard/master/provider-login',json={},headers={'Origin':'https://app.servicealbatros.ro'})
            self.assertEqual(grant.status_code,200)
            self.assertIn('/provider-auth#',grant.json()['url'])
            self.assertEqual(client.post('/api/dashboard/master/robot', json={'enabled': False}, headers={'Origin':'https://attacker.example'}).status_code, 403)
            token = client.cookies.get('albatros_reception')
            self.assertTrue(POLICY.is_master_session(token))
            with patch.dict(os.environ, {'MASTER_DASHBOARD_PASSWORD': 'changed-password'}):
                self.assertIsNone(POLICY.verify_dashboard_session(token))

    def test_password_change_is_hashed_persistent_and_revokes_previous_session(self):
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as root, patch.object(POLICY, 'data_dir', Path(root)), patch.dict(os.environ, {'DASHBOARD_DEVICE_APPROVAL':'false'}):
            token = POLICY.create_dashboard_session('test-user', 'test-password')
            self.assertTrue(POLICY.verify_dashboard_session(token))
            POLICY.change_dashboard_password(False, 'a-new-test-password')
            saved = (Path(root) / 'dashboard_passwords.json').read_text()
            self.assertNotIn('a-new-test-password', saved)
            self.assertIn('pbkdf2$', saved)
            self.assertIsNone(POLICY.verify_dashboard_session(token))
            self.assertFalse(POLICY.dashboard_credentials_valid('test-user', 'test-password'))
            self.assertTrue(POLICY.dashboard_credentials_valid('test-user', 'a-new-test-password'))

    def test_remote_gateway_signature_can_reach_internal_worker_only_when_valid(self):
        import time
        from unittest.mock import AsyncMock, patch
        from starlette.responses import JSONResponse
        from reception_bridge import signature
        stamp, nonce, actor = str(int(time.time())), 'cloud-worker-valid-fixture', 'consilier'
        path = '/api/requests'
        secret = 'test-bridge-secret-' * 3
        headers = {'x-albatros-time': stamp, 'x-albatros-nonce': nonce,
                   'x-albatros-actor': actor,
                   'x-albatros-signature': signature(secret, stamp, nonce, actor, 'GET', path, b'')}
        with patch.dict(os.environ, {'ALBATROS_INTERNAL_BRIDGE': 'true', 'RECEPTION_BRIDGE_SECRET': secret}), patch(
                'cloud_app.forward', new_callable=AsyncMock, return_value=JSONResponse({'worker': True})) as proxy:
            client = TestClient(app, base_url='https://worker.example.com')
            result = client.get(path, headers=headers)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(proxy.call_count, 1)
            self.assertEqual(client.get(path, headers=headers).status_code, 403)  # replay
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(proxy.call_count, 1)

    def test_private_worker_listener_never_opens_public_gateway(self):
        from unittest.mock import patch
        from cloud_app import backend
        with patch.dict(os.environ, {'ALBATROS_INTERNAL_WORKER_API': 'true'}):
            private = TestClient(backend, base_url='http://127.0.0.1:8010')
            public = TestClient(backend, base_url='http://127.0.0.1:10000')
            gateway = TestClient(app, base_url='https://app.servicealbatros.ro:8010')
            self.assertEqual(private.get('/api/robot/health').status_code, 200)
            self.assertEqual(public.get('/api/robot/health').status_code, 403)
            self.assertEqual(private.get('/api/robot/health', headers={'X-Forwarded-For': '203.0.113.9'}).status_code, 403)
            self.assertEqual(gateway.get('/api/robot/health').status_code, 401)

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, base_url="https://app.servicealbatros.ro")

    def setUp(self):
        self.client.cookies.clear()

    def test_advisor_parts_packages_require_login_and_support_existing_session(self):
        from unittest.mock import patch
        for path in ('/baza-dsm/pachete', '/api/dashboard/parts-packages/vehicles?query=B271', '/api/dashboard/parts-packages/lookup?registration=B109TST'):
            self.assertEqual(self.client.get(path, follow_redirects=False).status_code, 401)
        device, _ = POLICY.devices.register(None, 'Fixture advisor', 'testclient')
        POLICY.devices.change(device, True)
        self.client.cookies.set('albatros_device', device)
        login = self.client.post('/receptie/login', data={'username':'test-user','password':'test-password'}, follow_redirects=False)
        self.assertEqual(login.status_code, 303)
        with patch.dict(os.environ, {'RECEPTION_BRIDGE_URL':''}):
            redirect = self.client.get('/baza-dsm/pachete', follow_redirects=False)
            self.assertEqual(redirect.status_code, 303)
            self.assertEqual(redirect.headers['location'], '/baza-dsm')
            self.assertEqual(self.client.get('/baza-dsm').status_code, 200)
            with patch('dsm_automatic_codes.vehicles', return_value={'vehicles':[], 'has_more':False}):
                result = self.client.get('/api/dashboard/parts-packages/vehicles?query=B271')
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers['cache-control'], 'no-store')
            with patch('dsm_automatic_codes.lookup', return_value={'status':'ready','packages':[]}):
                self.assertEqual(self.client.get('/api/dashboard/parts-packages/lookup?vin=WBA00000000000004&work=drums').status_code, 200)
        POLICY.devices.change(device, False)
        self.assertEqual(self.client.get('/api/dashboard/parts-packages/lookup?registration=B109TST').status_code, 401)

    def test_anonymous_cannot_read_application_even_from_local_address(self):
        for path in ("/cereri", "/programator", "/oferta/27", "/api/requests/27/offer-products",
                     "/api/scheduler/technicians", "/static/chat.html", "/api/chat",
                     "/albatros-a", "/docs", "/openapi.json", "/api/admin/metrics"):
            with self.subTest(path=path):
                response = self.client.get(path, follow_redirects=False)
                self.assertEqual(response.status_code, 401)

    def test_html_visitors_are_redirected_and_health_is_minimal(self):
        response = self.client.get("/cereri", headers={"accept":"text/html"}, follow_redirects=False)
        self.assertEqual(response.status_code,303)
        self.assertEqual(self.client.get("/health").json(), {"ok":True})
        login = self.client.get("/receptie/login")
        self.assertEqual(login.status_code,200)
        self.assertNotIn("Robotul", login.text)
        self.assertNotIn("DSM", login.text)

    def test_only_valid_meta_verification_is_public(self):
        self.assertEqual(self.client.get("/webhook/whatsapp").status_code,403)
        response = self.client.get("/webhook/whatsapp", params={"hub.mode":"subscribe",
                   "hub.verify_token":"test-verification","hub.challenge":"12345"})
        self.assertEqual(response.text,"12345")

    def test_meta_messages_require_valid_signature(self):
        previous = POLICY._robot_override
        POLICY._robot_override = True
        try:
            body = b'{"entry": []}'
            self.assertEqual(self.client.post('/webhook/whatsapp',content=body).status_code,401)
            signature = 'sha256=' + hmac.new(b'test-meta-secret',body,hashlib.sha256).hexdigest()
            response = self.client.post('/webhook/whatsapp',content=body,
                       headers={'X-Hub-Signature-256':signature,'Content-Type':'application/json'})
            self.assertEqual(response.status_code,200)
        finally:
            POLICY._robot_override = previous

    def test_wrong_password_and_unapproved_device_do_not_grant_access(self):
        wrong = self.client.post("/receptie/login", data={"username":"test-user","password":"wrong"})
        self.assertEqual(wrong.status_code,401)
        pending = self.client.post("/receptie/login", data={"username":"test-user","password":"test-password"})
        self.assertEqual(pending.status_code,403)
        self.assertEqual(self.client.get("/cereri").status_code,401)

    def test_backups_require_admin_and_reject_corrupt_archives(self):
        import hashlib
        body = b'not-an-archive'
        self.assertEqual(self.client.post('/api/admin/worker-backup', content=body).status_code,403)
        response = self.client.post('/api/admin/worker-backup', content=body, headers={
            'Authorization': 'Bearer test-administrator-secret',
            'X-Backup-SHA256': hashlib.sha256(body).hexdigest()})
        self.assertEqual(response.status_code,400)

    def test_approved_login_works_and_revocation_blocks_existing_session(self):
        device,_ = POLICY.devices.register(None,"Test authorized device","testclient")
        POLICY.devices.change(device,True)
        self.client.cookies.set("albatros_device",device)
        response = self.client.post("/receptie/login", data={"username":"test-user","password":"test-password"},follow_redirects=False)
        self.assertEqual(response.status_code,303)
        self.assertEqual(self.client.get("/api/dashboard/access-check").status_code,200)
        self.assertEqual(self.client.post("/api/requests/27/offer-start").status_code,503)
        POLICY.devices.change(device,False)
        self.assertEqual(self.client.get("/api/dashboard/access-check").status_code,401)


if __name__ == "__main__":
    try:
        unittest.main(exit=False)
    finally:
        gc.collect()
        _test_data.cleanup()
