"""Bounded native VIN/taxonomy/diagram diagnostics, never commercial history."""
import json,re,asyncio
from urllib.parse import urlsplit

def sanitize(value):
    if isinstance(value,dict):return {k:sanitize(v) for k,v in value.items() if not re.search(r'password|token|cookie|authorization|^ssd$|^vin$|session',str(k),re.I)}
    if isinstance(value,list):return [sanitize(v) for v in value]
    if isinstance(value,str):return re.sub(r'\b[A-HJ-NPR-Z0-9]{17}\b','[VIN protejat]',value)
    return value

async def probe(vin,query,vehicle_label):
    import autototal_request_worker as auto
    from quote_test_worker import provider_state,allowed
    from playwright.async_api import async_playwright
    out={}
    async with async_playwright() as pw:
        browser=await pw.chromium.connect_over_cdp('http://127.0.0.1:9222',timeout=15000)
        original=next((p for c in browser.contexts for p in c.pages if urlsplit(p.url).hostname=='www3.eoriginal.ro'),None)
        if original is None:raise ValueError('Provider tab unavailable')
        state=provider_state(await original.context.storage_state());isolated=await browser.new_context(storage_state=state)
        try:
            async def guard(route):
                req=route.request
                if allowed(req.method,req.url,req.resource_type):await route.continue_()
                else:await route.abort()
            await isolated.route('**/*',guard);page=await isolated.new_page()
            await page.goto('https://www3.eoriginal.ro/',wait_until='domcontentloaded',timeout=30000)
            cdp=await isolated.new_cdp_session(page)
            target=(await cdp.send('Target.getTargetInfo'))['targetInfo']['targetId']
            async with auto.websockets.connect('ws://127.0.0.1:9222/devtools/page/'+target,max_size=32_000_000) as ws:
                script="(async()=>{const post=%s;return JSON.stringify((await post('/search/searchVin',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(dict(vin=vin,return_car=1)))
                raw=await auto._evaluate(ws,10001,script,True);native=json.loads(raw) if isinstance(raw,str) else raw
                link=native.get('car_link') or '';parsed=urlsplit(link)
                if parsed.hostname!='www3.eoriginal.ro' or not parsed.path.startswith('/auto/vin/'):return {'status':'vin_not_identified'}
                td=native.get('td_catalog') or {};lx=native.get('lx_catalog') or {}
                out.update(status='captured',td_catalog=td,lx_catalog=[{k:v for k,v in r.items() if k not in {'ssd','vin'}} for r in lx.values() if isinstance(r,dict)])
                await page.goto(link,wait_until='domcontentloaded',timeout=30000);await asyncio.sleep(2)
                identification=dict(link=link,td_catalog=td,lx_catalog=lx)
                wanted=vehicle_label.split(' ',1)[1] if ' ' in vehicle_label else vehicle_label
                models=auto._rank_standard_models(td.get('models') or [],wanted)
                out['legacy_first_model']=models[0] if models else None
                types=td.get('types') or await auto._standard_vin_types(ws,identification,wanted,10010,expected_vin=vin)
                out['resolved_type_candidates']=types
                out['direct_model_type_reads']=[]
                for i,model in enumerate(models[:0]):
                    mid=model.get('rangeIdField') or model.get('MOD_ID')
                    if not mid:continue
                    expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/getTypes',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(dict(modelID=str(mid))))
                    value=await auto._evaluate(ws,10030+i,expr,True)
                    out['direct_model_type_reads'].append(dict(model=model,result=json.loads(value) if isinstance(value,str) else value))
                out['native_brand_options']=await page.evaluate("[...document.querySelectorAll('option')].filter(o=>/^(?:SEAT|BMW|VOLVO|LAND ROVER|VW|VOLKSWAGEN)$/i.test(o.textContent.trim())).map(o=>({id:o.value,name:o.textContent.trim()}))")
                out['native_client_reads']=await page.evaluate(r"""()=>{const s=[...document.scripts].filter(n=>!n.src).map(n=>n.textContent||'').join('\n');const out=[];for(const m of s.matchAll(/axios\.post\(\s*['\"](?:\/)?car\/(get-lcar-[A-Za-z-]+)['\"]/g)){if(out.some(x=>x.endpoint===m[1]))continue;out.push({endpoint:m[1],contract:s.slice(m.index,m.index+650)});}return out;}""")
                out['native_type_contracts']=await page.evaluate(r"""()=>{const s=[...document.scripts].filter(n=>!n.src).map(n=>n.textContent||'').join('\n');const out=[];for(const m of s.matchAll(/(?:axios\.(?:post|get)|fetch)\(\s*['\"]([^'\"]+)['\"]/g)){if(!/typ|model|range|manuf|tecdoc/i.test(m[1])||out.some(x=>x.endpoint===m[1]))continue;out.push({endpoint:m[1],contract:s.slice(Math.max(0,m.index-150),m.index+700)});}return out.slice(0,30);}""")
                out['diagrams']=[]
                first=next(iter(lx.values()),{})
                if first.get('catalog') and first.get('ssd'):
                    payload=dict(t_id='0',c_id=str(first['catalog']),s_id=str(first['ssd']),vin=vin)
                    for j,endpoint in enumerate(('get-lcar-groups','get-lcar-categories')):
                        expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/%s',%s)).data?.result||{});})()"%(auto._post_helper_js(),endpoint,json.dumps(payload))
                        value=await auto._evaluate(ws,10060+j,expr,True)
                        out[endpoint]=json.loads(value) if isinstance(value,str) else value
                    from quote_test_oe_catalogue import nodes
                    from tecrmi_technical_catalogue import text
                    q=text(query);patterns=[]
                    if re.search(r'distribut',q):patterns.append(r'distribut')
                    if re.search(r'bascul|brat',q):patterns.append(r'tren fata|brat suspens|suspensie fata')
                    if re.search(r'culbut|capac',q):patterns.append(r'capac culbut|capac supap')
                    full=[r for r in nodes((out.get('get-lcar-categories') or {}).get('categs')) if r.get('categoryid') and any(re.search(p,text(r.get('name'))) for p in patterns)]
                    out['full_category_reads']=[]
                    for j,row in enumerate(full[:3]):
                        payload=dict(t_id='0',c_id=str(first['catalog']),s_id=str(row.get('ssd') or first['ssd']),g_id=str(row['categoryid']),vin=vin)
                        expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/get-lcar-subcat',%s)).data?.result||[]);})()"%(auto._post_helper_js(),json.dumps(payload))
                        value=await auto._evaluate(ws,10200+j*2,expr,True);value=json.loads(value) if isinstance(value,str) else value
                        record=dict(category_id=row['categoryid'],name=row.get('name'),result=value)
                        unit=next((x for x in value if isinstance(x,dict) and x.get('unitid')),None) if isinstance(value,list) else None
                        if unit:
                            payload.update(s_id=unit.get('ssd') or payload['s_id'],u_id=unit['unitid'],repere=True)
                            expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/get-lcar-image',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(payload))
                            img=await auto._evaluate(ws,10201+j*2,expr,True);record['image_result']=json.loads(img) if isinstance(img,str) else img
                        out['full_category_reads'].append(record)
                    gids=list(dict.fromkeys(int(t['group_id']) for t in auto._oe_vin_targets(query)))[:7]
                    for i,gid in enumerate(gids):
                        payload=dict(t_id='0',c_id=str(first['catalog']),s_id=str(first['ssd']),g_id=gid,vin=vin)
                        expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/get-lcar-categ',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(payload))
                        raw=await auto._evaluate(ws,10100+i,expr,True);d=json.loads(raw) if isinstance(raw,str) else raw
                        out['diagrams'].append(dict(group_id=gid,result=d))
                if types and len(types)==1:out['standard_categories']=await auto._standard_categories(ws,str(types[0]['typeIdField']),10150)
                out['visible_vehicle_lines']=await page.evaluate("(document.body?.innerText||'').split('\\n').filter(s=>/^(?:VIN|Motor|Engine|Putere|Power|Transmis|Cutie|Trac|Drive|Model|An fabrica)/i.test(s.trim())).slice(0,30)")
        finally:await isolated.close()
    return sanitize(out)
