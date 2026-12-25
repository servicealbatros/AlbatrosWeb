"""One private test run, no business database, outbound messages or supplier orders.

Reuses authenticated Render browser state in a temporary browser context. Never
exports authentication material and never changes the existing provider tabs.
"""
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import traceback
from urllib.parse import urlsplit

READ_POSTS=frozenset({'/search/searchVin','/search/doSearch','/car/get-lcar-categ',
    '/car/get-lcar-groups','/car/getArticles','/search/getArticles',
    '/getPrices','/getLinks',
    '/car/getCategs','/car/getSubCategs','/car/capacitati-umplere',
    '/car/repair/getRepair','/car/repair/getRepairTime','/car/repair/getProd'})


def allowed(method,url,resource_type=''):
    parsed=urlsplit(url)
    if parsed.scheme not in {'http','https'}:return False
    if parsed.hostname!='www3.eoriginal.ro':return False
    if method=='POST':return parsed.path in READ_POSTS
    if method not in {'GET','HEAD'}:return False
    if re.search(r'(?:^|/)(?:logout|cart|basket|checkout|order|orders|save|delete|send|reserve|add)(?:/|$)',parsed.path,re.I):return False
    return resource_type in {'script','stylesheet','image','font','document'} or parsed.path in READ_POSTS or parsed.path=='/'


def part_candidates(products):
    """Normalize the existing supplier contract without inventing quantities."""
    return [dict(part_code=p.get('part_code') or p.get('manufacturer_ref'),
                 brand=p.get('brand'),title=p.get('title') or p.get('description'),
                 name=p.get('name') or p.get('description'),requested_item=p.get('requested_item'),
                 quantity=p.get('quantity'),unit=p.get('unit'),
                 position=p.get('position'),side=p.get('side'),
                 requires_human_review=p.get('requires_human_review'),
                 pack_liters=p.get('pack_liters'),technical_liters=p.get('technical_liters'),
                 vin_exact_oe_cross_reference=p.get('vin_exact_oe_cross_reference'),
                 oe_code=p.get('oe_code')) for p in products]


def failure_category(message):
    value=str(message).casefold()
    if any(w in value for w in ('401','403','login','autentific')):return 'authentication_required'
    if 'mentenan' in value:return 'provider_maintenance'
    if any(w in value for w in ('err_failed','failed to fetch','networkerror')):return 'network_read_failed'
    if '35 secunde' in value:return 'browser_read_timeout'
    if 'nu a identificat vin' in value:return 'vin_not_identified'
    return 'unclassified_catalogue_error'


def response_schema(value,depth=0):
    """Contract diagnostics contain field names/types, never response values."""
    if depth>3:return type(value).__name__
    if isinstance(value,dict) and value and all(str(k).startswith('a_') for k in value):
        return {'map_count':len(value),'item':response_schema(next(iter(value.values())),depth)}
    if isinstance(value,dict):return {k:response_schema(v,depth+1) for k,v in list(value.items())[:35]
                                    if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,40}',str(k))}
    if isinstance(value,list):return {'count':len(value),'item':response_schema(value[0],depth+1) if value else None}
    return type(value).__name__


async def execute(root):
    from playwright.async_api import async_playwright
    import autototal_request_worker as auto
    from tecrmi_technical_catalogue import read_technical
    data=json.loads((root/'input.json').read_text(encoding='utf-8'))
    if data.get('history_reuse') is not False:raise ValueError('Independent intake required')
    output=root/'catalogue.json';identity_file=root/'identity.json';hints=root/'vehicle-hints.json'
    # A nonempty identity-only hint prevents legacy fallback to production jobs.
    label=str(data['vehicle']);make=label.split(' ',1)[0]
    hints.write_text(json.dumps({'vin':data['vin'],'vehicle':label,'make':make,'model':label[len(make):].strip()}),encoding='utf-8')
    result=dict(vin=data['vin'],status='needs_review',history_reuse=False,parts=None,
        technical_hours=None,scope_confirmed=False,part_candidates=[],operations=[],
        source_evidence=dict(provider='TecRMI via AutoTotal',captured_at=datetime.now(timezone.utc).isoformat(),
                             vehicle_identity_verified=False,parts_reference=None,hours_reference=None))
    def checkpoint(stage):
        result['stage']=stage
        (root/'result.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
    def blocked_diagnostics(blocked):
        result['blocked_read_count']=len(blocked)
        result['blocked_paths']=sorted({method+' '+(path if re.fullmatch(r'/(?:[A-Za-z-]{1,24}/){0,3}(?:get|read|list|search)[A-Za-z-]{1,45}',path)
                                                   else '[other_resource]') for method,path in blocked})
        checkpoint(result['stage'])
    checkpoint('browser_connect')
    async with async_playwright() as pw:
        browser=await pw.chromium.connect_over_cdp('http://127.0.0.1:9222',timeout=15000)
        original=next((p for c in browser.contexts for p in c.pages if urlsplit(p.url).hostname=='www3.eoriginal.ro'),None)
        if original is None:raise ValueError('AutoTotal tab unavailable')
        state=await original.context.storage_state()
        state['cookies']=[c for c in state['cookies'] if c['domain'].lstrip('.') in {'eoriginal.ro','www3.eoriginal.ro'}]
        state['origins']=[o for o in state['origins'] if urlsplit(o['origin']).hostname=='www3.eoriginal.ro']
        checkpoint('isolated_context')
        isolated=await browser.new_context(storage_state=state);state=None
        try:
            # Session storage remains inside this browser process/context.
            session=await original.evaluate('Object.fromEntries(Object.entries(sessionStorage))')
            await isolated.add_init_script('if(location.origin==="https://www3.eoriginal.ro"){for(const [k,v] of Object.entries('+json.dumps(session)+'))sessionStorage.setItem(k,v);}');session=None
            blocked=set()
            async def guard(route):
                req=route.request
                if not allowed(req.method,req.url,req.resource_type):
                    blocked.add((req.method,urlsplit(req.url).path));blocked_diagnostics(blocked);await route.abort()
                else:await route.continue_()
            await isolated.route('**/*',guard)
            checkpoint('catalogue_page')
            page=await isolated.new_page()
            async def catalogue_response(response):
                path=urlsplit(response.url).path
                if path not in {'/car/getArticles','/search/getArticles'}:return
                try:
                    payload=await response.json()
                    result.setdefault('article_schemas',{})[path]=dict(http_status=response.status,schema=response_schema(payload))
                    checkpoint(result['stage'])
                except Exception:pass
            page.on('response',catalogue_response)
            await page.goto('https://www3.eoriginal.ro/',wait_until='domcontentloaded',timeout=30000)
            result['catalogue_assets']=await page.evaluate("""()=>[...document.scripts].filter(s=>s.src).map(s=>new URL(s.src,location.href)).filter(u=>u.origin===location.origin&&/\\.js$/.test(u.pathname)).map(u=>u.pathname)""")
            dev=await isolated.new_cdp_session(page)
            target_id=(await dev.send('Target.getTargetInfo'))['targetInfo']['targetId']
            from urllib.request import urlopen
            targets=json.load(urlopen('http://127.0.0.1:9222/json',timeout=5))
            # HTTP discovery can omit incognito pages. The ID is obtained from
            # our own page's CDP session, never from another supplier tab.
            target=next((t for t in targets if t['id']==target_id),dict(
                id=target_id,url=page.url,
                webSocketDebuggerUrl='ws://127.0.0.1:9222/devtools/page/'+target_id))
            auto._autototal_target=lambda:target
            evaluate=auto._evaluate
            async def observed(ws,call_id,expression,await_promise=False):
                result['last_read']=next((p for p in READ_POSTS if p in expression),'page_script')
                checkpoint(result['stage'])
                return await evaluate(ws,call_id,expression,await_promise)
            auto._evaluate=observed
            async def responsive():return None
            auto.ensure_autototal_responsive=responsive
            # The imported worker sees only this private directory via env vars.
            checkpoint('vehicle_identification')
            await asyncio.wait_for(auto.run(1,data['vin'],data['query'],identity_file,hints_path=hints,identification_only=True),timeout=90)
            payload=json.loads(identity_file.read_text(encoding='utf-8'))
            result['identity_status']=payload.get('status')
            identity=(payload.get('vehicle') or {}).get('autototal_type_id')
            if payload.get('vin')!=data['vin'] or not identity:
                result.update(status='needs_review',reason='vehicle_identity_unconfirmed')
            else:
                result['source_evidence']['vehicle_identity_verified']=True
                checkpoint('technical_catalogue')
                try:
                    technical=await asyncio.wait_for(read_technical(1,identity_file,data['vin']),timeout=45)
                    result['operations']=technical.get('operations') or []
                    checkpoint('technical_detail')
                    from quote_test_planner import extract
                    proposal=await asyncio.wait_for(extract(read_technical,identity_file,data['vin'],data['query'],
                        result['operations'],data.get('operation_reference')),timeout=90)
                    result['source_evidence']['hours_reference']=proposal.pop('hours_reference')
                    result.update(proposal)
                except Exception as exc:
                    result['labour_status']='read_failed';result['technical_exception']=type(exc).__name__
                    result['technical_error_category']=failure_category(str(exc))
            # Parts cannot hold the already captured technical result hostage.
            checkpoint('parts_catalogue')
            try:await asyncio.wait_for(auto.run(1,data['vin'],data['query'],output,hints_path=hints),timeout=180)
            except asyncio.TimeoutError:result['parts_status']='read_timeout'
            if output.exists():
                payload=json.loads(output.read_text(encoding='utf-8'))
                if payload.get('vin')!=data['vin']:raise ValueError('Vehicle mismatch')
                result['catalogue_status']=payload.get('status')
                result.setdefault('parts_status',payload.get('status'))
                if payload.get('status')=='error':result['catalogue_error_category']=failure_category(payload.get('message'))
                result['part_candidates']=part_candidates(payload.get('products') or [])
                from quote_test_planner import propose_parts
                result['proposed_parts']=propose_parts(result['part_candidates'],data['query'])
                result['proposal_policy']='independent_test_proposal_not_validated_for_sending'
            result['blocked_read_count']=len(blocked)
            if blocked:result['read_limitations']='Unele citiri nu sunt încă validate pentru modul de test.'
            checkpoint('completed')
        finally:
            blocked_diagnostics(blocked if 'blocked' in locals() else set())
            await isolated.close()
    (root/'result.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')


def main():
    root=Path(sys.argv[1]).resolve()
    if os.getenv('ALBATROS_DATA_DIR')!=str(root):raise ValueError('Private run directory required')
    try:asyncio.run(execute(root))
    except Exception as exc:
        data=json.loads((root/'input.json').read_text(encoding='utf-8'))
        # Preserve independently captured parts if the technical reader fails.
        # Exception messages may contain identifiers/session data: expose only
        # the class and code locations, with no arguments, locals or source.
        result=json.loads((root/'result.json').read_text(encoding='utf-8')) if (root/'result.json').exists() else {}
        catalogue=root/'catalogue.json'
        if catalogue.exists():
            captured=json.loads(catalogue.read_text(encoding='utf-8'))
            if captured.get('vin')==data['vin']:
                result['catalogue_status']=captured.get('status')
                result['part_candidates']=part_candidates(captured.get('products') or [])
                result['catalogue_error_category']=failure_category(captured.get('message')) if captured.get('status')=='error' else None
        result.update(status='error',vin=data['vin'],history_reuse=False,
            error='catalogue_read_failed',exception_type=type(exc).__name__,
            locations=[dict(file=Path(f.filename).name,line=f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-5:]],
            message='Citirea catalogului nu s-a încheiat. Verifică sesiunea și reîncearcă.')
        (root/'result.json').write_text(json.dumps(result),encoding='utf-8')
        return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
