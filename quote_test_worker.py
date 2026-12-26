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
import time
from urllib.parse import urlsplit,urljoin,unquote

READ_POSTS=frozenset({'/search/searchVin','/search/doSearch','/car/get-lcar-categ',
    '/car/get-lcar-groups','/car/getArticles','/search/getArticles',
    '/car/get-lcar-categories','/car/get-lcar-subcat','/car/get-lcar-image','/car/getModels','/car/getTypes',
    '/getPrices','/getEcoPrices','/getLinks','/uleiuri/getArticles',
    '/car/getCategs','/car/getSubCategs','/car/capacitati-umplere',
    '/car/repair/getRepair','/car/repair/getRepairTime','/car/repair/getProd',
    # Native Echo client authenticates the catalogue's price/stock read channel.
    '/broadcasting/auth'})
READ_GETS=frozenset({'/maintenance/getAuthenticationVrid'})


def allowed(method,url,resource_type=''):
    parsed=urlsplit(url)
    if parsed.scheme not in {'http','https'}:return False
    if parsed.hostname!='www3.eoriginal.ro':return False
    if method=='POST':return parsed.path in READ_POSTS
    if method not in {'GET','HEAD'}:return False
    path=unquote(unquote(parsed.path))
    if re.search(r'(?:^|/)(?:logout|cart|basket|checkout|orders?|devize(?:-ordered)?|clients|fleet|mess)(?:/|$)',path,re.I):return False
    if any(segment.casefold().startswith(('save','delete','remove','send','reserve','approve','confirm','mark-','update','add-'))
           for segment in path.split('/')):return False
    return resource_type in {'script','stylesheet','image','font','document'} or parsed.path in READ_POSTS|READ_GETS or parsed.path=='/'


def part_candidates(products):
    """Normalize the existing supplier contract without inventing quantities."""
    from quote_test_scope import clean_code
    return [dict(part_code=clean_code(p.get('part_code') or p.get('manufacturer_ref')),
                 brand=p.get('brand'),title=p.get('title') or p.get('description'),
                 name=p.get('name') or p.get('description'),requested_item=p.get('requested_item'),
                 quantity=p.get('quantity'),unit=p.get('unit'),
                 position=p.get('position'),side=p.get('side'),
                 requires_human_review=p.get('requires_human_review'),
                 pack_liters=p.get('pack_liters'),technical_liters=p.get('technical_liters'),
                 vin_exact_oe_cross_reference=p.get('vin_exact_oe_cross_reference'),
                 native_oe_reference=p.get('native_oe_reference'),native_applicability=p.get('native_applicability'),
                 native_filter_pending=p.get('native_filter_pending'),query_group_match=p.get('query_group_match'),
                 price_ron=p.get('price_ron'),quantity_source=p.get('quantity_source'),
                 source_quantity_raw=p.get('source_quantity_raw'),quantity_scope=p.get('quantity_scope'),
                 component_only=p.get('component_only'),
                 repair_quantity_verified=p.get('repair_quantity_verified') is True,
                 catalog_notes=p.get('catalog_notes'),
                 native_article=p.get('native_article'),structured_identity_status=p.get('structured_identity_status'),
                 generic_article_id=p.get('generic_article_id'),generic_article_label=p.get('generic_article_label'),
                 work_category_link_verified=p.get('work_category_link_verified') is True,
                 quantity_confirmed=p.get('quantity_confirmed') is True,unit_confirmed=p.get('unit_confirmed') is True,
                 oe_code=p.get('oe_code')) for p in products]


def failure_category(message):
    from quote_test_source_guard import page_barrier
    barrier=page_barrier(message)
    if barrier:return barrier
    value=str(message).casefold()
    status=re.search(r'(?:http|status(?:\s+code)?)[^0-9]{0,20}(401|403|429)\b',value)
    if status:
        return {'401':'authentication_required','403':'read_forbidden_or_throttled','429':'read_throttled'}[status.group(1)]
    if any(w in value for w in ('login','autentific')):return 'authentication_required'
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


def identity_response(value):
    """One-run source cache; no history, credentials or other vehicle input."""
    try:payload=json.loads(value) if isinstance(value,str) else value
    except (ValueError,TypeError):return None
    if not isinstance(payload,dict):return None
    link=urlsplit(urljoin('https://www3.eoriginal.ro/',str(payload.get('link') or '')))
    if link.scheme!='https' or link.hostname!='www3.eoriginal.ro' or not link.path.startswith('/auto/vin/'):return None
    if not isinstance(payload.get('td_catalog'),dict) or not isinstance(payload.get('lx_catalog'),dict):return None
    return {**{k:payload[k] for k in ('td_catalog','lx_catalog')},'link':link.geturl()}


def provider_state(state):
    """Keep provider cookies, never cached commercial local/session storage."""
    return dict(cookies=[c for c in state.get('cookies') or []
        if (str(c.get('domain') or '').lstrip('.')=='eoriginal.ro' or str(c.get('domain') or '').endswith('.eoriginal.ro'))
        and not re.search(r'cart|basket|ofert|quote|history',str(c.get('name') or ''),re.I)],origins=[])


async def execute(root):
    from playwright.async_api import async_playwright
    import autototal_request_worker as auto
    from tecrmi_technical_catalogue import read_technical
    data=json.loads((root/'input.json').read_text(encoding='utf-8'))
    from quote_test_native_cache import NativeReads
    native_reads=NativeReads(root/'native-source-snapshots',data)
    from autototal_traffic import Traffic, NetworkGuard
    traffic=Traffic()
    traffic.assert_ready()
    network_guard=NetworkGuard(traffic,os.getenv('ALBATROS_QUOTE_TEST_RUN_ID') or root.name)
    if data.get('history_reuse') is not False:raise ValueError('Independent intake required')
    parts_policy=data.get('parts_policy','mixed')
    if parts_policy not in {'mixed','oe_only'}:raise ValueError('Unknown parts policy')
    output=root/'catalogue.json';identity_file=root/'identity.json';hints=root/'vehicle-hints.json'
    # A nonempty identity-only hint prevents legacy fallback to production jobs.
    label=str(data['vehicle']);make=label.split(' ',1)[0]
    from quote_test_identity import hints as identity_hints
    hints.write_text(json.dumps(identity_hints(data)),encoding='utf-8')
    result=dict(vin=data['vin'],status='needs_review',history_reuse=False,parts=None,parts_policy=parts_policy,
        worker_revision=os.getenv('RENDER_GIT_COMMIT','unknown'),
        technical_hours=None,scope_confirmed=False,part_candidates=[],operations=[],
        source_evidence=dict(provider='TecRMI via AutoTotal',captured_at=datetime.now(timezone.utc).isoformat(),
                             vehicle_identity_verified=False,parts_reference=None,hours_reference=None))
    def checkpoint(stage):
        result['stage']=stage
        (root/'result.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
    def blocked_diagnostics(blocked):
        result['blocked_read_count']=len(blocked)
        result['blocked_paths']=sorted({method+' '+(path if re.fullmatch(r'/(?:[A-Za-z_-]{1,40}/){0,4}[A-Za-z_-]{1,50}',path)
                                                   else '[other_resource]') for method,path in blocked})
        checkpoint(result['stage'])
    async def technical_from(identity):
        checkpoint('technical_catalogue')
        try:
            technical=await asyncio.wait_for(read_technical(1,identity,data['vin']),timeout=90)
            result['operations']=technical.get('operations') or []
            checkpoint('technical_detail')
            from quote_test_planner import extract
            proposal=await asyncio.wait_for(extract(read_technical,identity,data['vin'],data['query'],
                result['operations'],data.get('operation_reference')),timeout=240)
            result['source_evidence']['hours_reference']=proposal.pop('hours_reference')
            result.update(proposal)
            from quote_test_demand import manifest as demand_manifest
            from labour_vehicle import read_identity
            native_vehicle=(read_identity(identity,1,data['vin']).get('vehicle') or {})
            result['operation_component_manifest']=demand_manifest(result.get('operation_plan') or [],result.get('operation_details') or [],vehicle=native_vehicle)
        except Exception as exc:
            result['labour_status']='read_failed';result['technical_exception']=type(exc).__name__
            result['technical_error_category']=failure_category(str(exc))
    checkpoint('browser_connect')
    async with async_playwright() as pw:
        browser=await pw.chromium.connect_over_cdp('http://127.0.0.1:9222',timeout=15000)
        from quote_test_source_guard import source_page,page_state
        original,source_error=await source_page([p for c in browser.contexts for p in c.pages if urlsplit(p.url).hostname=='www3.eoriginal.ro'])
        if source_error:
            result.update(status='error',error=source_error,reason=source_error,parts_status='source_unavailable')
            checkpoint('source_unavailable');return
        state=await original.context.storage_state()
        state['cookies']=[c for c in state['cookies'] if c['domain'].lstrip('.') in {'eoriginal.ro','www3.eoriginal.ro'}]
        state=provider_state(state)
        checkpoint('isolated_context')
        isolated=await browser.new_context(storage_state=state,service_workers='block');state=None
        try:
            result['browser_isolation_policy']='Provider cookies only; no local/session storage, IndexedDB, commercial history or reference documents copied.'
            blocked=set()
            async def guard(route):
                req=route.request
                if req.resource_type in {'image','font','media'}:
                    await route.abort()
                elif not allowed(req.method,req.url,req.resource_type):
                    blocked.add((req.method,urlsplit(req.url).path));blocked_diagnostics(blocked);await route.abort()
                else:await network_guard.forward(route)
            await isolated.route('**/*',guard)
            checkpoint('catalogue_page')
            page=await isolated.new_page()
            native_articles=[]
            async def catalogue_response(response):
                path=urlsplit(response.url).path
                if path not in {'/car/getArticles','/search/getArticles'}:return
                try:
                    payload=await response.json()
                    from quote_test_articles import articles
                    native_articles.extend(articles(payload,path,response.request.post_data_json))
                    result.setdefault('article_schemas',{})[path]=dict(http_status=response.status,schema=response_schema(payload))
                    checkpoint(result['stage'])
                except Exception:pass
            page.on('response',catalogue_response)
            await page.goto('https://www3.eoriginal.ro/',wait_until='domcontentloaded',timeout=90000)
            source_error=await page_state(page)
            if source_error:
                result.update(status='error',error=source_error,reason=source_error,parts_status='source_unavailable')
                checkpoint('source_unavailable');return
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
            vin_context=None;vin_read_at=0.0
            async def observed(ws,call_id,expression,await_promise=False):
                nonlocal vin_context,vin_read_at
                result['last_read']=next((p for p in READ_POSTS if p in expression),'page_script')
                checkpoint(result['stage'])
                if '/search/searchVin' in expression and result['stage']=='parts_catalogue' and vin_context and time.monotonic()-vin_read_at<300:
                    # The exact VIN was already decoded in this same private
                    # run. Reuse that response, including its source page URL,
                    # rather than making a redundant decode that can be 403'd.
                    result['source_evidence']['vin_decode_reused_within_run']=True
                    await evaluate(ws,call_id,'location.href='+json.dumps(vin_context['link'])+';true')
                    return json.dumps(vin_context)
                cache_hit,value=native_reads.get(expression)
                if not cache_hit:
                    value=await evaluate(ws,call_id,expression,await_promise)
                    native_reads.remember(expression,value)
                result['native_source_snapshots']=native_reads.summary()
                if 'article-card' in expression:
                    try:
                        cards=json.loads(value) if isinstance(value,str) else value
                        if isinstance(cards,list):
                            result['card_diagnostics']=dict(cards=len(cards),
                                with_price_label=sum(bool(re.search(r'pre[tț]',str(c.get('text') or ''),re.I)) for c in cards),
                                with_expected_sale_price=sum(bool(re.search(r'Pret vanzare \(cu TVA\)\s*[0-9]',str(c.get('text') or ''),re.I)) for c in cards))
                    except (ValueError,TypeError,AttributeError):pass
                if '/search/searchVin' in expression:
                    captured=identity_response(value)
                    if captured:native_reads.remember_identity(captured,expression)
                    if captured:vin_context=captured;vin_read_at=time.monotonic()
                result['native_source_snapshots']=native_reads.summary()
                return value
            auto._evaluate=observed
            captured_products={}
            def observe_products(fn):
                async def tracked(*args,**kwargs):
                    products=await fn(*args,**kwargs)
                    for part in part_candidates(products or []):
                        ident=tuple(str(part.get(k) or '') for k in ('requested_item','part_code','brand','position','side'))
                        captured_products[ident]=part
                    if captured_products:
                        result['part_candidates']=list(captured_products.values())
                        from quote_test_planner import propose_parts
                        result['proposed_parts']=propose_parts(result['part_candidates'],data['query'],parts_policy=parts_policy)
                        checkpoint(result['stage'])
                    return products
                return tracked
            for name in ('_search_oe_code_options','_discover_standard_product','_discover_engine_oil','_discover_known_preferred_engine_oil'):
                setattr(auto,name,observe_products(getattr(auto,name)))
            async def responsive():return None
            auto.ensure_autototal_responsive=responsive
            # The imported worker sees only this private directory via env vars.
            checkpoint('vehicle_identification')
            try:await asyncio.wait_for(auto.run(1,data['vin'],data['query'],identity_file,hints_path=hints,identification_only=True),timeout=150)
            except asyncio.TimeoutError:result['identity_status']='read_timeout'
            payload=json.loads(identity_file.read_text(encoding='utf-8')) if identity_file.exists() else {'vin':data['vin']}
            result['identity_status']=payload.get('status')
            from quote_test_identity import diagnostics
            result['identity_diagnostics']=diagnostics(payload)
            identity=(payload.get('vehicle') or {}).get('autototal_type_id')
            if payload.get('vin')!=data['vin'] or not identity:
                result.update(status='needs_review',reason='vehicle_identity_unconfirmed')
            else:
                result['source_evidence']['vehicle_identity_verified']=True
                await technical_from(identity_file)
            traffic.assert_ready()
            # Parts cannot hold the already captured technical result hostage.
            checkpoint('parts_catalogue')
            from quote_test_parts import read_parts
            from quote_test_planner import propose_parts,timing_family
            from quote_test_scope import coverage,scoped_plan
            async def parts_checkpoint(products):
                result['part_candidates']=part_candidates(products)
                result['proposed_parts']=propose_parts(result['part_candidates'],data['query'],parts_policy=parts_policy)
                checkpoint('parts_catalogue')
            def parts_diagnostic(phase):
                result['parts_phase']=phase
                checkpoint('parts_catalogue')
            private_identity=dict(payload,_vin_context=vin_context,_native_articles=native_articles,_component_manifest=result.get('operation_component_manifest') or [],
                                  _timing_family=timing_family(result.get('operation_plan') or []))
            try:
                parts=await asyncio.wait_for(read_parts(auto,private_identity,data['vin'],data['query'],parts_checkpoint,parts_diagnostic,parts_policy=parts_policy),timeout=720)
                result.update(parts_status=parts['status'],catalogue_status=parts['status'],
                    scope_coverage=parts['scope'],parts_read_failures=parts.get('read_failures') or [],
                    identified_oe_candidates=parts.get('identified_oe_candidates') or [])
                result['fluid_compartments']=parts.get('fluid_compartments') or []
                result['parts_lookup_diagnostics']=parts.get('lookup_diagnostics') or []
            except asyncio.TimeoutError:
                result['parts_status']='read_timeout';result['candidate_policy_unfinished']=True
            if 'scope_coverage' not in result:
                result['scope_coverage']=coverage(data['query'],scoped_plan(data['query'],auto._independent_plan(data['query'])),result['part_candidates'])
            result['proposal_policy']='independent_test_proposal_not_validated_for_sending'
            from quote_test_quantities import confirmed_parts
            selection=confirmed_parts(result['part_candidates'],vehicle_verified=result['source_evidence']['vehicle_identity_verified'])
            result['parts_selection']=selection
            if selection['parts']:
                result['parts']=selection['parts']
                result['source_evidence']['parts_reference']='Native VIN/OE applicability + explicit diagram amount/UOM'
            result['blocked_read_count']=len(blocked)
            if blocked:result['read_limitations']='Unele citiri nu sunt încă validate pentru modul de test.'
            checkpoint('completed')
        finally:
            result['provider_traffic']=network_guard.summary()
            if network_guard.reason:
                result.update(status='error',error=network_guard.reason,reason=network_guard.reason,
                              stage='source_unavailable',candidate_policy_unfinished=True)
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
        from autototal_traffic import TrafficStopped
        reason=exc.reason if isinstance(exc,TrafficStopped) else (result.get('provider_traffic') or {}).get('stopped_reason') or 'catalogue_read_failed'
        result.update(status='error',vin=data['vin'],history_reuse=False,
            error=reason,exception_type=type(exc).__name__,
            locations=[dict(file=Path(f.filename).name,line=f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-5:]],
            message='Citirea catalogului s-a oprit. Verifică starea sursei și limitele înaintea reluării manuale.')
        (root/'result.json').write_text(json.dumps(result),encoding='utf-8')
        return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
