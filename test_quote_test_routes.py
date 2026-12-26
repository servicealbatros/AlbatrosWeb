import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import AsyncMock,patch
from fastapi import FastAPI,HTTPException
from starlette.testclient import TestClient
import quote_test_lab as lab
from quote_test_routes import install,completed_result
from test_quote_test_lab import fixture
from unittest import IsolatedAsyncioTestCase


class RouteTests(TestCase):
    def test_native_source_export_requires_master_and_an_exact_frozen_binding(self):
        batch=lab.create_batch(self.db);ident=lab.add_case(self.db,batch,fixture());run_id,payload=lab.begin_run(self.db,ident)
        folder=self.root/'quote_test_lab'/'runs'/run_id/'native-source-snapshots';folder.mkdir(parents=True)
        binding=lab.latest_run(self.db,ident)['input_hash']
        (folder/'one.json').write_text(json.dumps(dict(binding_sha256=binding,source_path='/car/getCategs',response={'categs':[]})))
        endpoint='/api/dashboard/master/quote-tests/cases/'+ident+'/native-source-snapshots'
        self.assertEqual(self.client.get(endpoint).status_code,403)
        response=self.client.get(endpoint,headers=self.auth);self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['binding_sha256'],binding)
        (folder/'one.json').write_text(json.dumps(dict(binding_sha256='OTHER',response={})))
        self.assertEqual(self.client.get(endpoint,headers=self.auth).status_code,409)

    def test_source_recheck_requires_explicit_operator_action_and_does_not_start_quotes(self):
        endpoint='/api/dashboard/master/quote-tests/source/recheck'
        self.assertEqual(self.client.post(endpoint,json={},headers=self.auth).status_code,403)
        with patch('quote_test_source_recovery.recheck',new_callable=AsyncMock,return_value={'status':'provider_access_blocked','catalogue_queries':0}) as check,\
             patch('quote_test_routes.run_worker',new_callable=AsyncMock) as worker:
            response=self.client.post(endpoint,json={},headers=self.mutate)
            self.assertEqual(response.status_code,200);check.assert_awaited_once();worker.assert_not_awaited()

    def test_rerun_does_not_erase_a_supplier_barrier(self):
        from quote_test_routes import SOURCE_BARRIERS
        from autototal_traffic import Traffic
        batch=lab.create_batch(self.db);ident=lab.add_case(self.db,batch,fixture())
        Traffic(self.root).trip('provider_access_blocked')
        with patch.dict(SOURCE_BARRIERS,{batch:'provider_access_blocked','OTHER':'provider_access_blocked'},clear=True),\
             patch('quote_test_routes.run_worker',new_callable=AsyncMock):
            response=self.client.post('/api/dashboard/master/quote-tests/cases/'+ident+'/run',json={},headers=self.mutate)
            self.assertEqual(response.status_code,409)
            self.assertIn(batch,SOURCE_BARRIERS);self.assertIn('OTHER',SOURCE_BARRIERS)

    def test_only_verified_session_recheck_releases_global_stop(self):
        from autototal_traffic import Traffic
        import time
        Traffic(self.root).trip('provider_access_blocked')
        with patch('quote_test_source_recovery.recheck',new_callable=AsyncMock,
                   return_value={'status':'connected','checked_at':time.time()+1}):
            response=self.client.post('/api/dashboard/master/quote-tests/source/recheck',json={},headers=self.mutate)
        self.assertEqual(response.status_code,200)
        self.assertTrue(Traffic(self.root).status()['allowed'])

    def test_another_batch_cannot_queue_while_one_is_active(self):
        a=lab.create_batch(self.db);ident=lab.add_case(self.db,a,fixture());lab.begin_run(self.db,ident)
        b=lab.create_batch(self.db);other=lab.add_case(self.db,b,fixture())
        with patch('quote_test_routes.run_worker',new_callable=AsyncMock) as worker:
            response=self.client.post('/api/dashboard/master/quote-tests/cases/'+other+'/run',json={},headers=self.mutate)
            self.assertEqual(response.status_code,409);worker.assert_not_awaited()

    def test_partial_checkpoint_cannot_be_a_successful_completed_run(self):
        partial=dict(status='needs_review',stage='parts_catalogue',part_candidates=[{'part_code':'SYNTHETIC'}])
        for return_code in (0,-15,1):
            result=completed_result(partial,return_code)
            self.assertEqual(result['status'],'error')
            self.assertEqual(result['error'],'test_interrupted')
            self.assertEqual(result['part_candidates'],partial['part_candidates'])
        complete=dict(status='needs_review',stage='completed')
        self.assertEqual(completed_result(complete,0),complete)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.db=self.root/'quote_test_lab'/'laboratory.sqlite3'
        app=FastAPI()
        def master(request):
            if request.headers.get('authorization')!='Bearer test-master':raise HTTPException(403)
        install(app,self.root,master);self.client=TestClient(app);self.addCleanup(self.client.close)
        self.auth={'Authorization':'Bearer test-master'}
        self.mutate=self.auth|{'X-Human-Action':'quote-test-lab'}

    def test_all_lab_data_require_master_and_mutations_require_explicit_action(self):
        self.assertEqual(self.client.get('/acuratete/teste').status_code,403)
        self.assertEqual(self.client.get('/api/dashboard/master/quote-tests').status_code,403)
        self.assertEqual(self.client.post('/api/dashboard/master/quote-tests/batches',json={},headers=self.auth).status_code,403)
        self.assertEqual(self.client.get('/acuratete/teste',headers=self.auth).status_code,200)
        self.assertEqual(self.client.get('/api/dashboard/master/quote-tests',headers=self.auth).json()['metrics']['cases'],0)

    def test_case_creation_masking_editing_and_csv_formula_protection(self):
        batch=self.client.post('/api/dashboard/master/quote-tests/batches',json={},headers=self.mutate).json()['id']
        case=fixture();case['registration']='=UNTRUSTED';case['customer_name']='PRIVATE NAME'
        response=self.client.post('/api/dashboard/master/quote-tests/batches/'+batch+'/cases',json={'data':case},headers=self.mutate)
        self.assertEqual(response.status_code,200);ident=response.json()['id']
        result=self.client.get('/api/dashboard/master/quote-tests/cases/'+ident,headers=self.auth)
        self.assertNotIn(case['vin'],result.text);self.assertNotIn('PRIVATE NAME',result.text)
        view=result.json();data=view['data'];data.pop('vin_masked')
        updated=self.client.post('/api/dashboard/master/quote-tests/cases/'+ident,json={'data':data,'revision':view['revision']},headers=self.mutate)
        self.assertEqual(updated.status_code,200)
        csv=self.client.get('/api/dashboard/master/quote-tests/export.csv',headers=self.auth)
        self.assertIn("'=UNTRUSTED",csv.text);self.assertNotIn(case['vin'],csv.text)

    def test_run_uses_only_blind_input_and_does_not_call_business_queues(self):
        batch=lab.create_batch(self.db);ident=lab.add_case(self.db,batch,fixture())
        with patch('quote_test_routes.run_worker',new_callable=AsyncMock) as worker:
            response=self.client.post('/api/dashboard/master/quote-tests/cases/'+ident+'/run',json={},headers=self.mutate)
            self.assertEqual(response.status_code,202);worker.assert_awaited_once()
            payload=worker.call_args.args[-1]
            self.assertNotIn('001-A',json.dumps(payload));self.assertNotIn('references',payload)
            self.assertFalse(payload['history_reuse'])

    def test_unknown_reference_document_and_revision_conflict_are_explicit(self):
        response=self.client.get('/api/dashboard/master/quote-tests/cases/missing',headers=self.auth)
        self.assertEqual(response.status_code,409)

    def test_progress_exposes_only_lab_stage_and_sanitized_error_category(self):
        batch=lab.create_batch(self.db);ident=lab.add_case(self.db,batch,fixture())
        run,_=lab.begin_run(self.db,ident);lab.activate_run(self.db,run)
        folder=self.root/'quote_test_lab'/'runs'/run;folder.mkdir(parents=True)
        (folder/'result.json').write_text(json.dumps(dict(stage='parts_catalogue',vin=fixture()['vin'],secret='PRIVATE',part_candidates=[dict(part_code='SYNTHETIC')])))
        (folder/'catalogue.json').write_text(json.dumps(dict(status='error',message='HTTP 401 PRIVATE TOKEN',vin=fixture()['vin'],products=[])))
        url='/api/dashboard/master/quote-tests/cases/'+ident+'/progress'
        self.assertEqual(self.client.get(url).status_code,403)
        response=self.client.get(url,headers=self.auth)
        self.assertNotIn('PRIVATE',response.text);self.assertNotIn(fixture()['vin'],response.text)
        self.assertEqual(response.json()['catalogue_error_category'],'authentication_required')
        self.assertEqual(response.json()['stage'],'parts_catalogue')
        self.assertEqual(response.json()['products_captured'],1)
        batch=lab.create_batch(self.db);ident=lab.add_case(self.db,batch,fixture())
        response=self.client.post('/api/dashboard/master/quote-tests/cases/'+ident,json={'data':fixture(),'revision':9},headers=self.mutate)
        self.assertEqual(response.status_code,409)


class ReferenceProbeTests(IsolatedAsyncioTestCase):
    async def test_only_exact_ids_and_known_read_namespaces_are_accepted(self):
        from quote_test_dsm import probe
        with patch('dsm_open_orders_readonly._evaluate',new_callable=AsyncMock,return_value=[]) as evaluate:
            await probe([dict(id='1',vin=fixture()['vin'],code='TEST-1',read_invoice=True)])
            expression=evaluate.call_args.args[0]
            self.assertIn('/special/transaction/get_transaction/',expression)
            self.assertIn('/fas/cashier/invoices/',expression)
            self.assertNotIn('contact_legal__cnp_or_cui',expression)
            with self.assertRaises(ValueError):await probe([dict(id='../1',vin=fixture()['vin'])])
