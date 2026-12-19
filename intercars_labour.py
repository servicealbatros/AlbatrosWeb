"""Haynes technical support inside the authenticated Inter Cars catalogue."""
from urllib.parse import urlsplit
import json
from pathlib import Path
from browser_resources import browser_operation

SOURCE='HaynesPro integrat în Inter Cars'


def catalogue_request_allowed(request):
    if request.method in {'GET','HEAD','OPTIONS'}:return True
    parsed=urlsplit(request.url)
    return (request.method=='POST' and parsed.scheme=='https' and not parsed.username and not parsed.password
            and parsed.hostname=='auth-proxy.intercars.eu' and parsed.path=='/oauth2/token')
ROWS_JS=r"""() => {
 const pattern=/(?:\b\d{1,2}:\d{2}\s*\/\s*\d{1,2}[,.]\d{2}\s*h\b|\+\s*\d{1,2}[,.]\d{2}\s*$)/gi;
 const candidates=[...document.querySelectorAll('body *')].filter(e=>{
   const s=(e.innerText||'').trim();
   return e.getBoundingClientRect().height>0 && s.length>=10 && s.length<=420 &&
     /[a-zăâîșț]{3}/i.test(s) && (s.match(pattern)||[]).length===1;
 });
 return [...new Set(candidates.filter(e=>!candidates.some(c=>c!==e&&e.contains(c)))
   .map(e=>(e.innerText||'').replace(/\s+/g,' ').trim()))];
}"""


async def copy_session_storage(browser,isolated):
    # storage_state covers cookies and localStorage; this supplier also uses sessionStorage.
    for context in browser.contexts:
        for page in context.pages:
            if not page.is_closed() and urlsplit(page.url).hostname=='ro.e-cat.intercars.eu':
                values=await page.evaluate('Object.fromEntries(Object.entries(sessionStorage))')
                await isolated.add_init_script("if(location.origin==='https://ro.e-cat.intercars.eu'){for(const [k,v] of Object.entries("+json.dumps(values)+"))sessionStorage.setItem(k,v);}")
                return


def bound_identity(request_id,vin,paths):
    from labour_vehicle import read_identity
    for path in paths:
        value=read_identity(path,request_id,vin)
        if str((value.get('vehicle') or {}).get('autototal_type_id') or '').isdigit():return value
    return {}


def resolve(operations,snapshot):
    from technician_request_worker_v6_time_parse_fix import extract_candidates_for_operation,choose_safe_candidate
    found=[];missing=[]
    for op in operations:
        chosen=choose_safe_candidate(extract_candidates_for_operation(snapshot,op),op['id'],op)
        if chosen:
            found.append(dict(op,haynes_operation=chosen['operation'],technical_hours=chosen['technical_hours'],
                              haynes_score=round(chosen['score'],3),selected_time_source=SOURCE))
        else:missing.append(op)
    return dict(resolved=found,unresolved=missing)


@browser_operation
async def read_times(request_id,vin,operations,offer_path,identity_file):
    from playwright.async_api import async_playwright
    from provider_sessions import provider_url
    identity=bound_identity(request_id,vin,[identity_file,Path(offer_path).with_name(f'request_{request_id}_autototal.json')])
    result=dict(source=SOURCE,status='needs_vehicle_data',resolved=[],unresolved=operations,
                message='Confirmă varianta vehiculului înainte de citirea timpilor Haynes din Inter Cars.')
    if not identity:return result
    type_id=str(identity['vehicle']['autototal_type_id'])
    async with async_playwright() as p:
        browser=await p.chromium.connect_over_cdp('http://127.0.0.1:9222',timeout=15000)
        context=await browser.new_context(storage_state=await browser.contexts[0].storage_state())
        try:
            await copy_session_storage(browser,context)
            async def readonly(route):
                # Technical reads cannot create supplier quotes, change carts or place orders.
                if not catalogue_request_allowed(route.request):await route.abort()
                else:await route.continue_()
            await context.route('**/*',readonly)
            page=await context.new_page()
            await page.goto(f'https://ro.e-cat.intercars.eu/ro/vehicle/CAR_{type_id}?vin={vin}&vinProvider=BTR5',wait_until='domcontentloaded',timeout=30000)
            await page.wait_for_timeout(1500)
            body=await page.locator('body').inner_text(timeout=8000)
            if urlsplit(page.url).path!=f'/ro/vehicle/CAR_{type_id}' or vin.upper() not in body.upper():return result
            trigger=page.locator('.tabs__tab--haynes:visible').first
            if not await trigger.count():return dict(result,status='unavailable',message='Suportul tehnic Haynes nu este disponibil pentru vehiculul identificat în Inter Cars.')
            await trigger.click()
            await page.wait_for_timeout(2500)
            if await page.locator('.haynesprobanner:visible').count():
                return dict(result,status='unavailable',access_required=True,
                            message='Inter Cars solicită activarea accesului complet HaynesPro pentru acest cont. Folosește timpii confirmați din TecRMI sau verifică accesul Haynes cu furnizorul.')
            snapshot=[]
            for candidate in context.pages:
                for frame in candidate.frames:
                    if urlsplit(frame.url).hostname=='ro.e-cat.intercars.eu' or provider_url('Haynes',frame.url):
                        snapshot+=await frame.evaluate(ROWS_JS)
            if not snapshot:
                return dict(result,status='unavailable',message='Haynes din Inter Cars nu a afișat rânduri cu timpi verificabili. Verifică accesul la suportul tehnic și varianta vehiculului.')
            resolved=resolve(operations,snapshot)
            return dict(result,**resolved,status='ready' if resolved['resolved'] and not resolved['unresolved'] else 'needs_verification',
                        type_id=type_id,message='Timpi citiți din Haynes în Inter Cars.' if not resolved['unresolved'] else 'Haynes din Inter Cars nu a confirmat toate operațiile solicitate.')
        finally:
            await context.close()
