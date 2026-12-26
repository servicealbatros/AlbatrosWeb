"""Synthetic source contract and no-write tests; no supplier network calls."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import dsm_haynes as h

VIN = 'WVWZZZ1KZAW000001'
IDENTITY = dict(model_id='100', repair_type_id='200')


def native(name, value, ident='10', **extra):
    return dict(name=name,time_value=value,id=ident,id_model='100',id_repair_type='200',typeCategory='CAR',**extra)


def source(*rows):
    return dict(status=1,data={'repair_times_search':[{'name':'Category','nodes':[{'name':'Component','nodes':list(rows)}]}]})


def document():
    return dict(transaction=dict(transaction_head__id='9',car_body_series=VIN,car_haynes_model_id=100,
                                 car_haynes_submodel_id=200,car_brand__name='OPEL',car_model__name='VIVARO'),
                transaction_rows=[{'id':1,'qty':1}])


class ContractTests(unittest.TestCase):
    def test_manual_security_console_only_accepts_actual_challenge_frames(self):
        from provider_test_console import captcha_url
        self.assertTrue(captcha_url('https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/g/turnstile/a'))
        for url in ('https://challenges.cloudflare.com.attacker.test/cdn-cgi/challenge-platform/a',
                    'https://challenges.cloudflare.com/other','http://challenges.cloudflare.com/cdn-cgi/challenge-platform/a',
                    'https://user:pass@challenges.cloudflare.com/cdn-cgi/challenge-platform/a'):
            self.assertFalse(captcha_url(url))

    def test_exact_read_allowlist_excludes_dsm_writes_and_extra_parameters(self):
        self.assertTrue(h.allowed_read('GET','/special/transaction/get_transaction/9',None,'9'))
        self.assertTrue(h.allowed_read('POST',h.POST_ROOT+'haynes_repair_time_search/9',{'haynes_rt_search':'distrib'},'9'))
        self.assertTrue(h.allowed_read('POST',h.POST_ROOT+'haynes_repair_info/9',dict(node_id='10',id_repair_type='200',typecategory='CAR',filter_category='CAR'),'9'))
        for path in ('/special/transaction/update/9',h.POST_ROOT+'haynes_save_repair/9',h.POST_ROOT+'haynes_categories/9',
                     h.POST_ROOT+'haynes_models/9',h.POST_ROOT+'haynes_clear_haynes_info/9','/special/car/update_car_detail',
                     '/special/transaction/get_transaction/8','/special/transaction/get_transaction/9?save=1'):
            for method in ('GET','POST','PUT','DELETE'):
                self.assertFalse(h.allowed_read(method,path,{} if method=='POST' else None,'9'),(method,path))
        self.assertFalse(h.allowed_read('POST',h.POST_ROOT+'haynes_repair_time_search/9',{'haynes_rt_search':'distrib','save':1},'9'))

    def test_numbers_are_hours_only_never_prices_or_units_guessed(self):
        self.assertEqual(h.hours('0,7'),.7)
        for value in (True,False,None,'NaN','inf',0,-2,'40 min','EUR 1.3','1.000,00'):
            self.assertIsNone(h.hours(value),value)

    def test_source_rows_must_match_native_model_and_repair_type(self):
        rows=[native('Înlocuire lanţ de distribuţie',6.8)]
        rows += [dict(rows[0],id='11',id_model='101'),dict(rows[0],id='12',id_repair_type='201'),
                 dict(rows[0],id='13',typeCategory='TRUCK'),dict(rows[0],id='14',time_value='6.8 min')]
        self.assertEqual(len(h.catalogue_rows(source(*rows),IDENTITY)),1)

    def test_refused_schema_does_not_become_zero_hours(self):
        for payload in ({'status':0},{'status':1,'haynes_incomplete':1,'data':{}},{'status':1,'data':[]}):
            with self.assertRaises(h.ReadError):h.catalogue_rows(payload,IDENTITY)
        payload=source();payload.update(haynes_incomplete='0',transaction_finished='0')
        self.assertEqual(h.catalogue_rows(payload,IDENTITY),[])

    def test_scope_and_axle_matching_preserves_native_singular_label(self):
        from technician_request_worker_v6_time_parse_fix import detect_operations
        examples=[
            ('Schimb ulei motor','Înlocuire ulei şi filtru motor',.6),
            ('Înlocuire amortizoare față','Înlocuirea ambelor amortizoare faţă',1.8),
            ('Înlocuire plăcuțe frână față','Înlocuire plăcuţe de frână faţă',.7),
            ('Înlocuire plăcuțe frână spate','Înlocuire plăcuţă de frână spate',.7),
            ('Înlocuire discuri frână față','Înlocuire ambelor discuri de frână faţă',1),
            ('Înlocuire discuri frână spate','Înlocuire ambelor discuri de frână spate',1.3),
        ]
        for query,label,value in examples:
            with self.subTest(query=query):
                rows=h.catalogue_rows(source(native(label,value)),IDENTITY)
                resolved,missing=h.resolve(detect_operations(query),rows)
                self.assertEqual(missing,[])
                self.assertEqual(resolved[0]['haynes_operation'],label)
                self.assertEqual(resolved[0]['technical_hours'],value)

    def test_shock_bearing_and_clutch_disc_are_not_complete_requested_assemblies(self):
        from technician_request_worker_v6_time_parse_fix import detect_operations
        for query,label in [('Înlocuire amortizoare față','Înlocuirea ambelor flanşe de amortizor faţă'),
                            ('Înlocuire kit ambreiaj','Înlocuire disc de ambreiaj (transmisie manuală)'),
                            ('Înlocuire lanț distribuție','Înlocuire lanţ de distribuţie'),
                            ('Înlocuire distribuție','Înlocuire lanţ de distribuţie')]:
            found,missing=h.resolve(detect_operations(query),h.catalogue_rows(source(native(label,1.6)),IDENTITY),'manuala')
            self.assertFalse(found)
            self.assertTrue(missing)

    def test_conflicting_native_times_and_same_names_are_ambiguous(self):
        from technician_request_worker_v6_time_parse_fix import detect_operations
        rows=h.catalogue_rows(source(native('Înlocuire ambelor discuri de frână faţă',1,'10'),
                                    native('Înlocuire ambelor discuri de frână faţă',1,'11')),IDENTITY)
        resolved,missing=h.resolve(detect_operations('Înlocuire discuri frână față'),rows)
        self.assertFalse(resolved);self.assertTrue(missing)

    def test_unsupported_operation_never_matches_an_unrelated_unique_row(self):
        rows=h.catalogue_rows(source(native('Înlocuire plăcuţe de frână faţă',.7)),IDENTITY)
        resolved,missing=h.resolve([{'id':'unrecognized','canonical':'Other'}],rows)
        self.assertFalse(resolved);self.assertEqual(missing[0]['reason'],'operation_scope_not_supported')


class FakeRequest:
    def __init__(self, *, block=False, mismatch=False, changed=False):
        self.calls=[];self.block=block;self.mismatch=mismatch;self.changed=changed;self.documents=0

    async def fetch(self,url,**kwargs):
        self.calls.append((url,kwargs))
        if self.block:
            return SimpleNamespace(status=403,text=AsyncMock(return_value='Performing security verification'))
        if '/index/' in url:
            value='<meta name="csrf-token" content="synthetic-test">'
        elif '/get_transaction/' in url:
            self.documents+=1;data=document()
            if self.mismatch:data['transaction']['car_body_series']='WVWZZZ1KZAW000002'
            if self.changed and self.documents>1:data['transaction_rows'][0]['qty']=2
            value=json.dumps(data)
        elif 'haynes_repair_time_search' in url:
            value=json.dumps(source(native('Înlocuire ambelor discuri de frână faţă',1)))
        elif 'haynes_repair_info' in url:
            value=json.dumps(dict(status=1,data=dict(included_info=[{'description':'Wheel removal','value':.2}],to_follow_info=[])))
        else:raise AssertionError('Unexpected URL')
        return SimpleNamespace(status=200,text=AsyncMock(return_value=value))


class ReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_robot_extracts_native_time_and_details_without_any_dsm_write(self):
        from technician_request_worker_v6_time_parse_fix import detect_operations
        request=FakeRequest();result=await h.extract(h.Client(request,'9'),VIN,detect_operations('Înlocuire discuri frână față'))
        self.assertEqual(result['status'],'ready');self.assertEqual(result['technical_hours'],1)
        self.assertTrue(result['dsm_unchanged'])
        self.assertEqual(result['resolved_operations'][0]['included_operations'][0]['value'],.2)
        for url,kw in request.calls:
            self.assertTrue(h.allowed_read(kw['method'],url.removeprefix(h.BASE),kw.get('form'),'9'))
            self.assertEqual(kw['max_redirects'],0)
        self.assertEqual(request.documents,2)

    async def test_security_challenge_stops_without_retry_or_alternative_login(self):
        request=FakeRequest(block=True)
        with self.assertRaises(h.ReadError) as caught:await h.extract(h.Client(request,'9'),VIN,[])
        self.assertEqual(caught.exception.code,'human_verification_required')
        self.assertEqual(len(request.calls),1)

    async def test_write_refusal_happens_before_network_request(self):
        request=FakeRequest()
        with self.assertRaises(h.ReadError):
            await h.Client(request,'9').read('POST',h.POST_ROOT+'haynes_save_repair/9',{'rows':[]})
        self.assertFalse(request.calls)

    async def test_several_native_times_are_not_summed_without_overlap_proof(self):
        from technician_request_worker_v6_time_parse_fix import detect_operations
        class Multiple(FakeRequest):
            async def fetch(self,url,**kwargs):
                if 'haynes_repair_time_search' in url:
                    self.calls.append((url,kwargs))
                    value=source(native('Înlocuire plăcuţe de frână faţă',.7,'20'),native('Înlocuire plăcuţă de frână spate',.7,'21'))
                    return SimpleNamespace(status=200,text=AsyncMock(return_value=json.dumps(value)))
                return await super().fetch(url,**kwargs)
        result=await h.extract(h.Client(Multiple(),'9'),VIN,detect_operations('Înlocuire plăcuțe frână față și spate'))
        self.assertEqual(len(result['resolved_operations']),2)
        self.assertIsNone(result['technical_hours']);self.assertTrue(result['compound_calculation_pending'])

    async def test_wrong_vin_stops_before_catalogue_posts(self):
        request=FakeRequest(mismatch=True)
        with self.assertRaises(h.ReadError) as caught:await h.extract(h.Client(request,'9'),VIN,[])
        self.assertEqual(caught.exception.code,'vehicle_mismatch')
        self.assertFalse(any(c[1]['method']=='POST' for c in request.calls))

    async def test_concurrent_document_change_invalidates_extraction(self):
        from technician_request_worker_v6_time_parse_fix import detect_operations
        result=await h.extract(h.Client(FakeRequest(changed=True),'9'),VIN,detect_operations('Înlocuire discuri frână față'))
        self.assertEqual(result['status'],'needs_verification');self.assertFalse(result['dsm_unchanged'])
        self.assertFalse(result['resolved_operations'])

    async def test_missing_session_never_attaches_to_user_browser_or_runs_requests(self):
        with patch.dict('os.environ',{'ALBATROS_PROVIDER_STATE_KEY':'','ALBATROS_BROWSER_PROFILE_DIR':''}),\
             patch('playwright.async_api.async_playwright') as driver:
            result=await h.read_times('9',VIN,'Înlocuire discuri frână față')
        self.assertEqual(result['status'],'login_required');driver.assert_not_called()


class RoutesTests(unittest.TestCase):
    def test_master_authorization_and_strict_input_before_provider_reads(self):
        from fastapi import FastAPI,HTTPException
        from fastapi.testclient import TestClient
        from dsm_haynes_routes import register_routes
        def authorize(request):
            if request.headers.get('x-test-master')!='yes':raise HTTPException(403)
        app=FastAPI();register_routes(app,authorize);client=TestClient(app)
        with patch('dsm_haynes.read_times',AsyncMock(return_value={'status':'login_required'})) as read:
            target='/api/dashboard/master/dsm-mechanic-haynes/read'
            data={'transaction_id':9,'vin':VIN,'query':'Înlocuire discuri frână față'}
            self.assertEqual(client.post(target,json=data).status_code,403)
            self.assertEqual(client.post(target,json={**data,'save':True},headers={'x-test-master':'yes'}).status_code,422)
            read.assert_not_awaited()
            self.assertEqual(client.post(target,json=data,headers={'x-test-master':'yes'}).status_code,200)
            read.assert_awaited_once()


if __name__=='__main__':unittest.main()
