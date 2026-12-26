import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from autototal_traffic import Traffic, TrafficStopped, NetworkGuard, retry_after


class TrafficTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.now=10000.0
        self.traffic=Traffic(self.root,clock=lambda:self.now)

    def read(self,run='case',path='/car/getSubCategs',static=False):
        delay,ident=self.traffic.claim_request(run,path,static=static)
        self.assertEqual(delay,0);self.assertIsNotNone(ident)
        self.traffic.finish_request(ident,200)
        return ident

    def test_pacing_is_shared_across_process_instances_and_counts_failed_reads(self):
        _,ident=self.traffic.claim_request('first','/car/getSubCategs')
        self.traffic.finish_request(ident,None)
        other=Traffic(self.root,clock=lambda:self.now)
        delay,ident=other.claim_request('second','/car/getCategs')
        self.assertEqual(delay,6);self.assertIsNone(ident)
        self.now+=6;self.read('second')
        self.assertEqual(other.status()['requests_last_hour'],2)

    def test_one_in_flight_request_and_no_burst_reservations(self):
        _,ident=self.traffic.claim_request('first','/')
        self.now+=10
        delay,second=self.traffic.claim_request('second','/')
        self.assertGreater(delay,0);self.assertIsNone(second)
        self.traffic.finish_request(ident,200)
        self.read('second')

    def test_case_and_hour_budgets_stop_without_supplier_calls(self):
        with patch('autototal_traffic.MAX_PER_CASE',2),patch('autototal_traffic.MAX_PER_HOUR',3):
            self.read();self.now+=6;self.read();self.now+=6
            with self.assertRaisesRegex(TrafficStopped,'provider_case_budget_exhausted'):self.read()
            self.read('other');self.now+=6
            with self.assertRaisesRegex(TrafficStopped,'provider_request_budget_exhausted'):self.read('third')
            self.now+=3601
            self.read('third')

    def test_static_assets_have_separate_accounting_and_a_bounded_budget(self):
        self.read(static=True);self.now+=1
        self.read()
        self.assertEqual(self.traffic.status()['all_requests_last_hour'],2)
        self.assertEqual(self.traffic.status()['requests_last_hour'],1)
        with patch('autototal_traffic.MAX_STATIC_PER_CASE',1):
            with self.assertRaisesRegex(TrafficStopped,'provider_case_budget_exhausted'):self.read(static=True)

    def test_stop_survives_restart_and_requires_positive_recheck_without_newer_failure(self):
        self.traffic.trip('provider_access_blocked')
        other=Traffic(self.root,clock=lambda:self.now)
        with self.assertRaisesRegex(TrafficStopped,'provider_access_blocked'):other.assert_ready()
        self.assertFalse(other.recovered(self.now-1))
        self.now+=1;self.assertTrue(other.recovered(self.now));other.assert_ready()
        self.now+=1;other.trip('read_throttled',retry_at=self.now+3600)
        self.assertFalse(other.recovered(self.now+1))

    def test_deploy_imports_old_block_and_does_not_reimport_after_confirmed_recovery(self):
        folder=self.root/'quote_test_lab';folder.mkdir()
        (folder/'source_recovery.json').write_text(json.dumps({'status':'provider_access_blocked','checked_at':9999}))
        other=Traffic(self.root,clock=lambda:self.now)
        self.assertFalse(other.status()['allowed'])
        self.assertTrue(other.recovered(self.now))
        self.assertTrue(Traffic(self.root,clock=lambda:self.now).status()['allowed'])

    def test_case_lease_is_global_and_start_spacing_survives_restart(self):
        self.assertEqual(self.traffic.claim_case('a'),0)
        other=Traffic(self.root,clock=lambda:self.now)
        with self.assertRaisesRegex(TrafficStopped,'provider_test_busy'):other.claim_case('b')
        with self.traffic.db() as con:con.execute("DELETE FROM state WHERE key='case_lease'")
        self.assertEqual(other.claim_case('b'),120)
        self.now+=120;self.assertEqual(other.claim_case('b'),0)

    def test_audit_paths_do_not_store_vins_queries_or_request_bodies(self):
        self.read(path='/auto/vin/PRIVATE12345678901?token=SECRET')
        self.now+=6;self.read(path='/auto/vin/PRIVATEIDENTIFIER')
        with self.traffic.db() as con:
            text=str(con.execute('SELECT * FROM requests').fetchall())
        self.assertNotIn('PRIVATE',text);self.assertNotIn('SECRET',text)

    def test_retry_after_seconds_and_http_date_are_respected(self):
        self.assertEqual(retry_after('7200',100),7300)
        self.assertEqual(retry_after('Thu, 01 Jan 1970 01:00:00 GMT',100),3600)


class NetworkTests(IsolatedAsyncioTestCase):
    async def test_persisted_stop_prevents_cdp_recovery_and_legacy_evaluation(self):
        import robot_cdp_health
        import autototal_request_worker as auto
        with tempfile.TemporaryDirectory() as tmp,patch.dict('os.environ',{'ALBATROS_AUTOTOTAL_CONTROL_DIR':tmp}):
            Traffic(tmp).trip('provider_access_blocked')
            with patch.object(robot_cdp_health,'urlopen') as discovery:
                with self.assertRaises(TrafficStopped):await robot_cdp_health.ensure_autototal_responsive()
                discovery.assert_not_called()
            with patch.object(auto,'_cdp_call',new_callable=AsyncMock) as cdp:
                with self.assertRaises(TrafficStopped):await auto._evaluate(None,1,"fetch('/car/getCategs')",True)
                cdp.assert_not_awaited()

    async def test_session_keeper_does_not_retry_login_or_keepalive_during_stop(self):
        from provider_sessions import ProviderSessionKeeper
        from cryptography.fernet import Fernet
        with tempfile.TemporaryDirectory() as tmp,patch.dict('os.environ',{'ALBATROS_AUTOTOTAL_CONTROL_DIR':tmp}):
            Traffic(tmp).trip('provider_access_blocked')
            keeper=ProviderSessionKeeper(Path(tmp)/'profile',Fernet.generate_key().decode())
            context=SimpleNamespace(pages=[],new_page=AsyncMock())
            result=await keeper.check(context)
            self.assertEqual(result['AutoTotal']['status'],'provider_access_blocked')
            self.assertTrue(result['AutoTotal']['automatic_recovery_paused'])
            context.new_page.assert_not_awaited()

    async def test_native_response_is_reused_within_run_without_a_second_http_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            traffic=Traffic(tmp);guard=NetworkGuard(traffic,'run')
            response=SimpleNamespace(status=200,headers={'content-type':'application/json','set-cookie':'PRIVATE'},
                                     body=AsyncMock(return_value=b'{"result":[]}'),dispose=AsyncMock())
            def route():
                return SimpleNamespace(request=SimpleNamespace(method='POST',url='https://www3.eoriginal.ro/car/getSubCategs',
                                      post_data='{"typeID":"synthetic","categ":"1"}',resource_type='xhr'),
                                      fetch=AsyncMock(return_value=response),fulfill=AsyncMock(),abort=AsyncMock())
            first=route();await guard.forward(first)
            second=route();await guard.forward(second)
            first.fetch.assert_awaited_once();second.fetch.assert_not_awaited()
            self.assertEqual(guard.cache_hits,1)
            self.assertNotIn('set-cookie',second.fulfill.call_args.kwargs['headers'])
            other=NetworkGuard(traffic,'other-run')
            self.assertFalse(other.cache)

    async def test_real_request_403_trips_circuit_and_next_request_never_leaves(self):
        with tempfile.TemporaryDirectory() as tmp:
            traffic=Traffic(tmp)
            guard=NetworkGuard(traffic,'run')
            response=SimpleNamespace(status=403,headers={},dispose=AsyncMock())
            def route():
                return SimpleNamespace(request=SimpleNamespace(method='POST',url='https://www3.eoriginal.ro/car/getSubCategs',resource_type='xhr'),
                    fetch=AsyncMock(return_value=response),fulfill=AsyncMock(),abort=AsyncMock())
            first=route();await guard.forward(first)
            first.fetch.assert_awaited_once_with(max_redirects=0,max_retries=0,timeout=30000)
            second=route();await guard.forward(second)
            second.fetch.assert_not_awaited();second.abort.assert_awaited_once()
            self.assertEqual(guard.reason,'read_forbidden_or_throttled')
            response.dispose.assert_awaited_once()
            self.assertFalse(Traffic(tmp).status()['allowed'])

    async def test_network_failure_is_counted_and_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            traffic=Traffic(tmp);guard=NetworkGuard(traffic,'run')
            route=SimpleNamespace(request=SimpleNamespace(method='POST',url='https://www3.eoriginal.ro/car/getCategs',resource_type='xhr'),
                                  fetch=AsyncMock(side_effect=RuntimeError('PRIVATE')),abort=AsyncMock())
            await guard.forward(route)
            route.fetch.assert_awaited_once();self.assertEqual(traffic.status()['requests_last_hour'],1)
            self.assertNotIn('PRIVATE',json.dumps(guard.summary()))

    async def test_429_retains_long_retry_after_and_does_not_automatically_recover(self):
        with tempfile.TemporaryDirectory() as tmp:
            traffic=Traffic(tmp);guard=NetworkGuard(traffic,'run')
            response=SimpleNamespace(status=429,headers={'retry-after':'7200'},dispose=AsyncMock())
            route=SimpleNamespace(request=SimpleNamespace(method='POST',url='https://www3.eoriginal.ro/car/getCategs',resource_type='xhr'),
                                  fetch=AsyncMock(return_value=response),fulfill=AsyncMock(),abort=AsyncMock())
            await guard.forward(route)
            self.assertEqual(traffic.status()['reason'],'read_throttled')
            self.assertGreater(traffic.status()['stopped']['retry_at'],traffic.clock()+7100)
            self.assertFalse(traffic.recovered(traffic.clock()+1))
