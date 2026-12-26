"""Synthetic account isolation and encrypted session restoration."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch,AsyncMock
from cryptography.fernet import Fernet
from playwright.async_api import async_playwright
import mechanic_browser as mechanic


class VaultTests(unittest.TestCase):
    def test_snapshot_is_encrypted_scoped_and_separate_from_admin(self):
        with tempfile.TemporaryDirectory() as folder:
            profile=Path(folder)/'browser';key=Fernet.generate_key().decode()
            admin=Path(folder)/'private_sessions'/'dsm.enc';admin.parent.mkdir();admin.write_bytes(b'admin-sentinel')
            vault=mechanic.SessionVault(profile,key)
            state={'cookies':[{'name':'sid','value':'mechanic-cookie','domain':'.dsmpro.ro'},
                              {'name':'other','value':'private','domain':'.example.com'}],
                   'origins':[{'origin':'https://apps.dsmpro.ro','localStorage':[{'name':'example','value':'session-only'}]},
                              {'origin':'https://www.workshopdata.com','localStorage':[]},
                              {'origin':'https://login.microsoftonline.com','localStorage':[]}]}
            self.assertTrue(vault.save(state,'https://apps.dsmpro.ro/special/home/index'))
            self.assertNotIn(b'mechanic-cookie',vault.path.read_bytes())
            saved=vault.load();self.assertEqual(len(saved['state']['cookies']),1)
            self.assertEqual(len(saved['state']['origins']),2)
            self.assertEqual(admin.read_bytes(),b'admin-sentinel')
            for url in ('https://apps.dsmpro.ro.attacker.example/','http://apps.dsmpro.ro/','https://user:pass@apps.dsmpro.ro/'):
                with self.assertRaises(ValueError):vault.save(state,url)


class MechanicIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_console_opens_mechanic_profile_and_does_not_offer_password_storage(self):
        ui=await self.admin.new_page();posts=[]
        state=dict(page_open=True,page_id='fixture',host='apps.dsmpro.ro',profile_isolated=True,
            login_form_present=True,image='',forms=[dict(index=0,fields=[dict(index=0,type='text',label='Utilizator'),dict(index=1,type='password',label='Parolă')],buttons=[dict(index=0,text='Login')])])
        async def route(req):
            path=req.request.url.split('?')[0]
            if '/api/' not in path:
                await req.fulfill(content_type='text/html',body=Path('static/provider_test_console.html').read_text(encoding='utf-8'));return
            if req.request.method=='POST':posts.append(req.request.post_data_json)
            await req.fulfill(json={'providers':{}} if path.endswith('reconnection-status') else state)
        await ui.route('https://console.test/**',route)
        await ui.goto('https://console.test/provider-auth?provider=DSM%20mecanic')
        await ui.wait_for_function("document.querySelector('#forms input[type=password]')!==null")
        self.assertIn({'provider':'DSM mecanic'},posts)
        self.assertEqual(await ui.locator('#forms input[type=checkbox]').count(),0)
        self.assertIn('Parola nu se salvează',await ui.locator('#status').inner_text())
        await ui.close()

    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.profile=str(Path(self.temp.name)/'browser')
        self.env=patch.dict(os.environ,{'ALBATROS_BROWSER_PROFILE_DIR':self.profile,
            'ALBATROS_PROVIDER_STATE_KEY':Fernet.generate_key().decode(),'ALBATROS_PROVIDER_TEST_CONSOLE':'true'})
        self.env.start();self.driver=await async_playwright().start();self.browser=await self.driver.chromium.launch()
        self.admin=await self.browser.new_context()
        await self.admin.add_cookies([{'name':'sid','value':'admin-session','url':'https://apps.dsmpro.ro/'}])
        self.ctx=await mechanic.get_context(self.browser,create=True)
        async def route(req):await req.fulfill(content_type='text/html',body='<a href="/logout">Logout</a><p>Fixture mechanic account</p>')
        await self.ctx.route('**/*',route)
        self.page=await self.ctx.new_page();await self.page.goto('https://apps.dsmpro.ro/special/home/index')

    async def asyncTearDown(self):
        await mechanic.close_browser();await self.browser.close();await self.driver.stop();self.env.stop();self.temp.cleanup()

    async def test_mechanic_cookies_never_replace_admin_and_are_restored(self):
        self.assertNotEqual(self.ctx,self.admin)
        self.assertIsNot(self.ctx.browser,self.browser)
        self.assertFalse(any(p.url==mechanic.MARKER for c in self.browser.contexts for p in c.pages))
        self.assertEqual(await self.ctx.cookies(),[])
        await self.ctx.add_cookies([{'name':'sid','value':'mechanic-session','url':'https://apps.dsmpro.ro/'}])
        self.assertTrue(await mechanic.persist(self.ctx))
        self.assertEqual((await self.admin.cookies())[0]['value'],'admin-session')
        await self.ctx.close()
        original_new=self.ctx.browser.new_context
        async def local_context(**kwargs):
            ctx=await original_new(**kwargs)
            async def local_route(req):await req.fulfill(content_type='text/html',body='<a href="/logout">Logout</a>')
            await ctx.route('**/*',local_route);return ctx
        with patch.object(self.ctx.browser,'new_context',local_context):
            restored=await mechanic.get_context(self.browser,create=True)
        self.assertNotEqual(restored,self.admin)
        self.assertEqual((await restored.cookies())[0]['value'],'mechanic-session')
        self.assertEqual((await self.admin.cookies())[0]['value'],'admin-session')
        await restored.close()

    async def test_login_console_cannot_store_mechanic_password_as_admin(self):
        from fastapi import FastAPI
        import httpx
        import provider_test_console as console
        await self.page.set_content('<form onsubmit="event.preventDefault()"><input name="username"><input type="password"><button>Login</button></form>')
        forms=[dict(index=0,fields=[dict(index=0,type='text'),dict(index=1,type='password')],buttons=[dict(index=0,text='Login')])]
        app=FastAPI();app.include_router(console.router)
        with patch.object(console,'_page',self.page),patch.object(console,'_page_id','mechanic-test'),\
             patch.dict(console.SESSIONS,{'fixture-session':time.time()+60}),\
             patch.object(console,'snapshot',AsyncMock(return_value={'forms':forms,'dsm_session_saved':True,'profile_isolated':True})),\
             patch.object(console.asyncio,'sleep',AsyncMock()),\
             patch('dsm_session_vault.DsmLoginVault.save') as admin_save,patch('provider_sessions.ProviderLoginVault.save') as supplier_save:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='https://test.example',
                headers={'Origin':'https://test.example'},cookies={'albatros_provider_test':'fixture-session'}) as client:
                r=await client.post('/api/provider-auth/submit',json={'page_id':'mechanic-test','form':0,'button':0,
                    'fields':{'0':'fixture-user','1':'fixture-password'},'remember_provider':True,'remember_dsm':True})
                self.assertEqual(r.status_code,200)
            admin_save.assert_not_called();supplier_save.assert_not_called()
