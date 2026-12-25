import unittest,tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock,patch
from quote_test_source_guard import page_barrier,source_page
from quote_test_worker import failure_category
import quote_test_routes as routes

def page(body,password=False):
    def locator(selector):return SimpleNamespace(inner_text=AsyncMock(return_value=body),count=AsyncMock(return_value=int(password)))
    return SimpleNamespace(locator=locator)

class Barriers(unittest.TestCase):
    def test_explicit_ip_block_is_categorical_and_never_exports_an_address(self):
        value=page_barrier('Accesul IP 203.0.113.7 a fost blocat.')
        self.assertEqual(value,'provider_access_blocked')
        self.assertEqual(failure_category('Your IP address has been blocked'),'provider_access_blocked')
        self.assertNotIn('203.0.113.7',value)
    def test_normal_catalogue_text_does_not_count_as_ip_block(self):
        self.assertIsNone(page_barrier('Catalogue VIN, tip motor. Cutie blocata.'))
    def test_upstream_error_is_distinct_from_a_missing_part(self):
        self.assertEqual(page_barrier('503 Service Unavailable'),'provider_unavailable')

class PassiveChecks(unittest.IsolatedAsyncioTestCase):
    async def test_source_block_is_detected_without_navigation_or_http_requests(self):
        original=page('IP address 203.0.113.7 blocked')
        chosen,reason=await source_page([original])
        self.assertIsNone(chosen);self.assertEqual(reason,'provider_access_blocked')
    async def test_explicit_login_page_is_not_selected_for_cookie_copy(self):
        login=page('Sign in',password=True);candidate=page('VIN catalogue')
        chosen,reason=await source_page([login,candidate])
        self.assertIs(chosen,candidate);self.assertIsNone(reason)
    async def test_queued_case_after_barrier_does_not_start_a_worker(self):
        payload=dict(case_id='CASE',vin='SYNTHETIC',history_reuse=False,parts_policy='oe_only')
        with tempfile.TemporaryDirectory() as tmp,patch.dict(routes.SOURCE_BARRIERS,{'BATCH':'provider_access_blocked'},clear=True),\
             patch.object(routes.lab,'activate_run',return_value=True),patch.object(routes.lab,'read_case',return_value={'batch_id':'BATCH'}),\
             patch.object(routes.lab,'finish_run') as finish,patch.object(routes.asyncio,'create_subprocess_exec',new_callable=AsyncMock) as spawn:
            await routes.run_worker(Path(tmp)/'lab.sqlite',Path(tmp),'RUN',payload)
        spawn.assert_not_awaited()
        result=finish.call_args.args[2]
        self.assertEqual(result['error'],'provider_access_blocked');self.assertTrue(result['skipped_provider_reads'])
        self.assertFalse(result['history_reuse'])
