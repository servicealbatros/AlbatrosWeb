import json,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from quote_test_source_recovery import HOME,check_page,recheck,trusted_home

def native_page(body,status=200,headers=None,url=HOME):
    response=SimpleNamespace(status=status,ok=200<=status<300,url=url,headers=headers or {},
        text=AsyncMock(return_value=body),dispose=AsyncMock())
    page=SimpleNamespace(url=HOME,request=SimpleNamespace(get=AsyncMock(return_value=response)),
        evaluate=AsyncMock(return_value=body),goto=AsyncMock(),
        locator=lambda selector:SimpleNamespace(inner_text=AsyncMock(return_value=body),count=AsyncMock(return_value=0)))
    return page,response

class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_check_preserves_explicit_provider_restriction(self):
        page,response=native_page('Acces restrictionat. Acest IP 203.0.113.8 a fost blocat pentru comportament anormal.')
        result=await check_page(page)
        self.assertEqual(result['status'],'provider_access_blocked')
        page.request.get.assert_awaited_once_with(HOME,timeout=15000,max_redirects=0)
        page.goto.assert_not_awaited();response.dispose.assert_awaited_once()
        self.assertNotIn('203.0.113.8',json.dumps(result));self.assertEqual(result['catalogue_queries'],0)

    async def test_explicit_recheck_after_restart_keeps_blank_tab_offline_when_still_banned(self):
        page,response=native_page('IP blocked',403);page.url='about:blank'
        result=await check_page(page,owned_blank=True)
        self.assertEqual(result['status'],'provider_access_blocked')
        page.goto.assert_not_awaited();page.request.get.assert_awaited_once()

    async def test_untrusted_redirect_is_not_followed(self):
        page,response=native_page('',302,{'location':'https://other.invalid/login'})
        result=await check_page(page)
        self.assertEqual(result['status'],'unverified_redirect')
        page.goto.assert_not_awaited();response.dispose.assert_awaited_once()

    async def test_authentication_redirect_is_not_claimed_connected(self):
        page,response=native_page('',302,{'location':'/login'})
        result=await check_page(page,refresh_if_available=False)
        self.assertEqual(result['status'],'provider_authentication_required')
        page.goto.assert_not_awaited()

    async def test_available_source_can_refresh_only_the_owned_home(self):
        page,response=native_page('Catalog VIN')
        with patch('provider_sessions.authenticated',new_callable=AsyncMock,return_value=True),\
             patch('provider_sessions.active_verification',new_callable=AsyncMock,return_value=False):
            result=await check_page(page)
        self.assertEqual(result['status'],'connected')
        page.goto.assert_awaited_once_with(HOME,wait_until='domcontentloaded',timeout=20000)
        self.assertEqual(result['catalogue_queries'],0)

    async def test_document_page_is_preserved(self):
        page,response=native_page('Catalog VIN');page.url=HOME+'auto/vin/SYNTHETIC'
        result=await check_page(page)
        self.assertEqual(result['status'],'unverified');page.goto.assert_not_awaited()

    async def test_failed_network_read_is_not_retried(self):
        page,response=native_page('');page.request.get.side_effect=RuntimeError('synthetic')
        result=await check_page(page)
        self.assertEqual(result['status'],'provider_unavailable')
        page.request.get.assert_awaited_once();page.goto.assert_not_awaited()

    async def test_cooldown_does_not_connect_a_browser_or_supplier(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp,'source_recovery.json').write_text(json.dumps(dict(status='provider_access_blocked',next_recheck_at=time.time()+1800)))
            result=await recheck(tmp)
        self.assertEqual(result['status'],'recheck_cooldown');self.assertEqual(result['status_requests'],0)

    def test_only_canonical_provider_home_and_login_are_refreshable(self):
        self.assertTrue(trusted_home(HOME));self.assertTrue(trusted_home(HOME+'login'))
        for value in [HOME+'#/standard?ti=1',HOME+'cart',HOME+'?token=SECRET','https://other.invalid/','https://user:password@www3.eoriginal.ro/']:
            self.assertFalse(trusted_home(value))
