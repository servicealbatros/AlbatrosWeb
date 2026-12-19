"""Read-only evidence from supplier sessions; never create a quote or order."""
import json
from urllib.parse import urlsplit,parse_qs
from labour_vehicle import matching
from browser_resources import browser_operation


def load(path):
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


@browser_operation
async def inspect(request_row,parts_path,autototal_path,identity_file):
    from playwright.async_api import async_playwright
    ident=int(request_row['id']);vin=str(request_row.get('vin') or '').upper()
    parts=load(parts_path)
    auto=next((v for v in [load(identity_file),load(autototal_path)] if matching(v,ident,vin)),{})
    result=dict(request_id=ident,tecdoc_type_id=(auto.get('vehicle') or {}).get('autototal_type_id'),
                parts_identity_confirmed=matching(parts,ident,vin),intercars=[])
    async with async_playwright() as p:
        browser=await p.chromium.connect_over_cdp('http://127.0.0.1:9222',timeout=15000)
        for context in browser.contexts:
            for page in context.pages:
                if page.is_closed() or urlsplit(page.url).hostname!='ro.e-cat.intercars.eu':continue
                parsed=urlsplit(page.url)
                row=dict(path=parsed.path,vin_matches=parse_qs(parsed.query).get('vin',[''])[0].upper()==vin,
                         frames=[dict(host=urlsplit(f.url).hostname,path=urlsplit(f.url).path) for f in page.frames])
                row['links']=await page.locator('a,button,[role=button]').evaluate_all("""nodes=>nodes.map(e=>({text:(e.innerText||e.title||'').trim().slice(0,100),path:e.href?new URL(e.href,location.href).pathname:'',class:String(e.className)})).filter(e=>/haynes|timpi|repair|repara|tehnic|maintenance/i.test(e.text+' '+e.path+' '+e.class)).slice(0,40)""")
                row['time_rows']=await page.locator('body').evaluate(r"""b=>b.innerText.split('\n').map(s=>s.trim()).filter(s=>s.length<300&&/(?:\+\s*\d+[,.]\d+|\d+[,.]\d+\s*h\b)/i.test(s)).slice(0,30)""")
                result['intercars'].append(row)
    return result
