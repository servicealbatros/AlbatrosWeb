"""Read-only evidence from supplier sessions; never create a quote or order."""
import json
import re
from urllib.parse import urlsplit,parse_qs
from labour_vehicle import matching
from browser_resources import browser_operation


def load(path):
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


@browser_operation
async def inspect(request_row,parts_path,autototal_path,identity_file,inspect_vehicle=False):
    from playwright.async_api import async_playwright
    ident=int(request_row['id']);vin=str(request_row.get('vin') or '').upper()
    parts=load(parts_path)
    auto=next((v for v in [load(identity_file),load(autototal_path)] if matching(v,ident,vin)),{})
    result=dict(request_id=ident,tecdoc_type_id=(auto.get('vehicle') or {}).get('autototal_type_id'),
                parts_identity_confirmed=matching(parts,ident,vin),intercars=[])
    async with async_playwright() as p:
        browser=await p.chromium.connect_over_cdp('http://127.0.0.1:9222',timeout=15000)
        contexts=list(browser.contexts);isolated=None
        if inspect_vehicle and str(result.get('tecdoc_type_id') or '').isdigit():
            isolated=await browser.new_context(storage_state=await browser.contexts[0].storage_state())
            try:
                from intercars_labour import copy_session_storage
                await copy_session_storage(browser,isolated)
                page=await isolated.new_page()
                async def readonly(route):
                    path=urlsplit(route.request.url).path.lower()
                    from intercars_labour import catalogue_request_allowed
                    if not catalogue_request_allowed(route.request):
                        entry=dict(method=route.request.method,host=urlsplit(route.request.url).hostname,path=path)
                        if path=='/api':
                            try:
                                payload=route.request.post_data_json
                                if isinstance(payload,dict):
                                    entry['keys']=list(payload)[:15]
                                    entry['operation']=str(payload.get('operationName') or '')[:100]
                                    if isinstance(payload.get('method'),str):entry['method_name']=payload['method'][:100]
                            except (ValueError,TypeError):pass
                        if entry not in result.setdefault('blocked_non_read_requests',[]):result['blocked_non_read_requests'].append(entry)
                        await route.abort();return
                    await route.continue_()
                await page.route('**/*',readonly)
                await page.goto('https://ro.e-cat.intercars.eu/ro/vehicle/CAR_'+str(result['tecdoc_type_id'])+'?vin='+vin+'&vinProvider=BTR5',wait_until='domcontentloaded',timeout=30000)
                await page.wait_for_timeout(2000)
                technical=page.locator('.tabs__tab--haynes:visible').first
                if await technical.count():
                    result['technical_trigger']=await technical.evaluate("""el=>Object.fromEntries([...el.attributes].filter(a=>/^(?:href|data-(?:url|target|tab|content))$/.test(a.name)).map(a=>[a.name,a.value.startsWith('http')?new URL(a.value).pathname:a.value.split('?')[0]]))""")
                    await technical.click()
                    await page.wait_for_timeout(2500)
            except BaseException:
                await isolated.close()
                raise
            contexts=[isolated]
        try:
          for context in contexts:
            for page in list(context.pages):
                if page.is_closed() or urlsplit(page.url).hostname!='ro.e-cat.intercars.eu':continue
                parsed=urlsplit(page.url)
                row=dict(path=parsed.path,vin_matches=parse_qs(parsed.query).get('vin',[''])[0].upper()==vin,
                         frames=[dict(host=urlsplit(f.url).hostname,path=urlsplit(f.url).path) for f in page.frames])
                row['links']=await page.locator('a,button,[role=button]').evaluate_all("""nodes=>nodes.map(e=>({text:(e.innerText||e.title||'').trim().slice(0,100),path:e.href?new URL(e.href,location.href).pathname:'',class:String(e.className)})).filter(e=>/haynes|timpi|repair|repara|tehnic|maintenance/i.test(e.text+' '+e.path+' '+e.class)).slice(0,40)""")
                row['time_rows']=await page.locator('body').evaluate(r"""b=>b.innerText.split('\n').map(s=>s.trim()).filter(s=>s.length<300&&/(?:\+\s*\d+[,.]\d+|\d+[,.]\d+\s*h\b)/i.test(s)).slice(0,30)""")
                row['technical_panels']=[]
                for frame in page.frames:
                    panels=frame.locator('.haynes, [class*=haynes], .repair-times, .js-maintenance-service-popup')
                    row['technical_panels']+=await panels.evaluate_all("""nodes=>nodes.filter(n=>n.getBoundingClientRect().height>0).map(n=>({tag:n.tagName,class:String(n.className),text:(n.innerText||'').trim().slice(0,2500)})).slice(0,8)""")
                for panel in row['technical_panels']:
                    panel['text']=re.sub(r'\b[A-HJ-NPR-Z0-9]{17}\b','[VIN]',panel['text'].replace(vin,'[VIN]'),flags=re.I)
                row['frames']=[dict(host=urlsplit(f.url).hostname,path=urlsplit(f.url).path) for f in page.frames]
                result['intercars'].append(row)
        finally:
            if isolated:await isolated.close()
    return result
