"""One operator-requested check of the existing supplier session.

No alternate IP, proxy, identity changes, catalogue searches or credential export.
An explicit provider restriction is preserved and requires provider action.
"""
import asyncio,json,re,time
from pathlib import Path
from urllib.parse import urlsplit,urljoin
from quote_test_source_guard import page_barrier

HOME='https://www3.eoriginal.ro/'
LOGIN=HOME+'login'
RECHECK_INTERVAL=1800


def trusted_home(url):
    p=urlsplit(url)
    return (p.scheme=='https' and p.hostname=='www3.eoriginal.ro' and p.port in (None,443)
        and not p.username and not p.password and not p.query and p.fragment in ('','/') and p.path in ('/','/login'))


def result_status(status,checked_at,**fields):
    return dict(provider='AutoTotal',status=status,checked_at=checked_at,
        next_recheck_at=checked_at+RECHECK_INTERVAL,catalogue_queries=0,**fields)


async def check_page(page,*,refresh_if_available=True,owned_blank=False):
    """One canonical HTTP read, disposing the response even on failure."""
    from provider_sessions import authenticated,active_verification
    stamp=time.time();response=None
    result=result_status('provider_unavailable',stamp,status_requests=0,page_refreshed=False)
    try:
        result['status_requests']=1
        response=await page.request.get(HOME,timeout=15000,max_redirects=0)
        result['http_status']=response.status
        redirect=response.headers.get('location')
        if response.status in {301,302,303,307,308}:
            target=urljoin(HOME,redirect or '')
            if not trusted_home(target):return dict(result,status='unverified_redirect')
            status='provider_authentication_required'
        else:
            if not trusted_home(response.url):return dict(result,status='unverified_redirect')
            html=await response.text()
            # Parsing is confined to this page. Return only a classification;
            # page text, account details and tokens are never persisted.
            visible=await page.evaluate("""html=>{const d=new DOMParser().parseFromString(html,'text/html');
                d.querySelectorAll('script,style,noscript').forEach(n=>n.remove());return d.body?.textContent||'';}""",html)
            barrier=page_barrier(visible)
            if barrier:return dict(result,status=barrier)
            if response.status in {401,403}:return dict(result,status='provider_authentication_required')
            if not response.ok:return result
            status='unverified'
        # Refresh only the already-owned home/login tab after the response no
        # longer contains a restriction. Preserve supplier document tabs.
        if refresh_if_available and (trusted_home(page.url) or owned_blank and page.url=='about:blank'):
            result['page_refreshed']=True
            await page.goto(LOGIN if status=='provider_authentication_required' else HOME,
                wait_until='domcontentloaded',timeout=20000)
            barrier=page_barrier(await page.locator('body').inner_text(timeout=3000))
            if barrier:return dict(result,status=barrier)
            if await active_verification(page):return dict(result,status='human_verification_required')
            if await authenticated(page,'AutoTotal'):status='connected'
            elif await page.locator('input[type=password]:visible').count():status='provider_authentication_required'
        return dict(result,status=status)
    except Exception as exc:
        return dict(result,error_type=type(exc).__name__)
    finally:
        if response is not None:await response.dispose()


async def recheck(root,*,refresh_if_available=True):
    from playwright.async_api import async_playwright
    path=Path(root)/'source_recovery.json';stamp=time.time()
    try:previous=json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:previous={}
    except (OSError,ValueError):return dict(provider='AutoTotal',status='recovery_state_unreadable',catalogue_queries=0,status_requests=0)
    if previous.get('next_recheck_at',0)>stamp:
        return dict(previous,status='recheck_cooldown',previous_status=previous.get('status'),
            retry_after_seconds=int(previous['next_recheck_at']-stamp)+1,status_requests=0,page_refreshed=False)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(result_status('recheck_in_progress',stamp,status_requests=0)),encoding='utf-8')
    try:
        async with async_playwright() as pw:
            browser=await pw.chromium.connect_over_cdp('http://127.0.0.1:9222',timeout=10000)
            page=next((p for c in browser.contexts for p in c.pages if not p.is_closed() and trusted_home(p.url)),None)
            owned_blank=False
            if page is None and browser.contexts:
                # Startup keeps a banned provider offline. Only this explicit
                # operator recheck may prepare a replacement tab. The first
                # provider read is still canonical HOME, never a VIN search.
                page=await browser.contexts[0].new_page();owned_blank=True
            try:
                result=await check_page(page,refresh_if_available=refresh_if_available,owned_blank=owned_blank) if page else result_status('provider_home_tab_missing',stamp,status_requests=0)
            finally:
                if owned_blank and page.url=='about:blank':await page.close()
    except Exception as exc:result=result_status('provider_unavailable',stamp,status_requests=0,error_type=type(exc).__name__)
    path.write_text(json.dumps(result),encoding='utf-8')
    return result
