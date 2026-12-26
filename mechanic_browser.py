"""Separate DSM/Haynes mechanic cookies, never the operational DSM account."""
import asyncio
import json
import os
import re
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from cryptography.fernet import Fernet

PROVIDER='DSM mecanic'
MARKER='about:blank#albatros-dsm-mechanic'
DOMAINS=('dsmpro.ro','servicemanager.q-service.ro','workshopdata.com')
_tasks=set()
_playwright=_browser=_context=None


def trusted(url):
    p=urlsplit(str(url or ''));host=p.hostname or ''
    return p.scheme=='https' and not p.username and not p.password and p.port in (None,443) and any(host==d or host.endswith('.'+d) for d in DOMAINS)


def scoped_state(state):
    def cookie_ok(c):
        host=str(c.get('domain') or '').lstrip('.')
        return any(host==d or host.endswith('.'+d) for d in DOMAINS)
    return dict(cookies=[c for c in state.get('cookies',[]) if cookie_ok(c)],
        origins=[o for o in state.get('origins',[]) if trusted(o.get('origin'))])


class SessionVault:
    def __init__(self,profile,key):
        self.path=Path(profile).parent/'dsm_mechanic'/'session.enc'
        self.cipher=Fernet(key.encode())

    def save(self,state,landing):
        if not trusted(landing):raise ValueError('Untrusted mechanic landing')
        state=scoped_state(state)
        if not state['cookies']:return False
        self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        raw=self.cipher.encrypt(json.dumps(dict(state=state,landing=landing)).encode())
        with tempfile.NamedTemporaryFile(dir=self.path.parent,delete=False) as handle:
            path=Path(handle.name);os.chmod(path,0o600);handle.write(raw)
        try:path.replace(self.path)
        finally:path.unlink(missing_ok=True)
        return True

    def load(self):
        if not self.path.exists():return None
        saved=json.loads(self.cipher.decrypt(self.path.read_bytes()))
        if not trusted(saved.get('landing')):raise ValueError('Untrusted mechanic landing')
        return dict(state=scoped_state(saved['state']),landing=saved['landing'])


def vault():
    return SessionVault(os.environ['ALBATROS_BROWSER_PROFILE_DIR'],os.environ['ALBATROS_PROVIDER_STATE_KEY'])


def is_context(context):
    return any(not p.is_closed() and p.url==MARKER for p in context.pages)


def find_context(browser):
    return next((c for c in browser.contexts if is_context(c)),None)


async def get_context(browser=None,create=False):
    # Never attach the mechanic's account to the operational CDP browser.
    # Other CDP clients can otherwise misclassify foreign incognito pages as
    # belonging to their default context. Use an owned browser process.
    global _playwright,_browser,_context
    found=find_context(_browser) if _browser is not None and _browser.is_connected() else None
    if found is not None or not create:return found
    saved=vault().load()
    if _browser is None or not _browser.is_connected():
        from playwright.async_api import async_playwright
        _playwright=await async_playwright().start()
        _browser=await _playwright.chromium.launch(headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
    ctx=await _browser.new_context(**({'storage_state':saved['state']} if saved else {}))
    _context=ctx
    marker=await ctx.new_page();await marker.goto(MARKER)
    if saved:
        page=await ctx.new_page()
        try:await page.goto(saved['landing'],wait_until='domcontentloaded',timeout=30000)
        except Exception:pass
    task=asyncio.create_task(keep_session(ctx));_tasks.add(task);task.add_done_callback(_tasks.discard)
    return ctx


async def close_browser():
    global _playwright,_browser,_context
    if _browser is not None:await _browser.close()
    if _playwright is not None:await _playwright.stop()
    _playwright=_browser=_context=None


async def persist(context):
    if not is_context(context):return False
    for page in context.pages:
        if page.is_closed() or not trusted(page.url):continue
        if await page.locator('input[type=password]:visible').count():continue
        logout = await page.locator('a[href*="logout"],a[href*="logoff"],form[action*="logout"]').count()
        # Current DSM renders logout as a button in its navigation menu.
        logout = logout or await page.get_by_role('button',name=re.compile(r'^(?:Delogare|Deconectare|Logout|Log out)$',re.I),include_hidden=True).count()
        if logout:
            return vault().save(await context.storage_state(),page.url)
    return False


async def keep_session(context):
    # Keep the owning connection alive. Other robot connections restore this
    # scoped encrypted snapshot into their own isolated context when needed.
    closed=asyncio.Event();context.on('close',lambda *_:closed.set())
    while not closed.is_set() and context.pages:
        try:await persist(context)
        except Exception:break
        try:await asyncio.wait_for(closed.wait(),timeout=15)
        except asyncio.TimeoutError:pass
