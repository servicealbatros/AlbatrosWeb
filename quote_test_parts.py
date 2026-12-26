"""Bounded independent laboratory parts reads, with per-operation checkpoints.

Uses authenticated native catalogue reads in the lab-owned page only. No history
fallback, supplier cart, orders or business offer persistence.
"""
import asyncio,json
from collections import defaultdict
from urllib.parse import urlsplit
from quote_test_scope import scoped_plan,coverage,intents,clean_code,allowed_part

def oe_identification(row):
    """Keep scoped native references; search-group hits never prove fitment."""
    from quote_test_oe_evidence import is_reference,application_verified
    code=clean_code(row.get('manufacturer_ref'))
    native=is_reference(row)
    legacy=row.get('vin_exact') is True and row.get('match')==1 and not row.get('source_catalogue_reference')
    if not code or not (native or legacy):return None
    return dict(row,manufacturer_ref=code,brand='OE',price_ron=None,price=None,
        price_status='not_returned',vin_exact_oe_cross_reference=application_verified(row),native_oe_reference=True,
        requires_human_review=True,quantity_confirmed=False,unit_confirmed=False,
        identification_only=True,source='AutoTotal OE catalogue reference; applicability requires independent evidence')

def oe_only_product(row):
    """Native positive VIN/OE evidence; no aftermarket article or guessed qty."""
    value=oe_identification(row)
    if value is None:return None
    value.pop('allowed_brands',None)
    value.update(quantity=None,unit=None,identification_kind='vin_oe_diagram')
    if row.get('component_only'):
        value['catalog_notes']=list(value.get('catalog_notes') or [])+['Component from a source assembly diagram; a complete repair kit/BOM is not established.']
    return value


async def read_parts(auto,identity,vin,query,on_products,diagnostic,*,parts_policy='mixed'):
    if parts_policy not in {'mixed','oe_only'}:raise ValueError('Unknown parts policy')
    oe_only=parts_policy=='oe_only'
    vehicle=identity.get('vehicle') or {};type_id=vehicle.get('autototal_type_id')
    context=identity.get('_vin_context') or {};link=context.get('link') or vehicle.get('url') or ''
    if urlsplit(link).hostname!='www3.eoriginal.ro':return dict(status='identity_unconfirmed',products=[],scope=coverage(query,[],[]))
    plan=scoped_plan(query,auto._independent_plan(query));requested={i['id'] for i in intents(query) if i.get('mode')=='requested'}
    # Resolve a previously unspecified timing family only when the VIN-selected
    # technical catalogue exposes one family, never from adviser/invoice codes.
    timing=identity.get('_timing_family')
    part_query=query
    if 'timing_unknown' in requested and timing in {'chain','belt'}:
        part_query=query+'; distribuție pe '+('lanț' if timing=='chain' else 'curea')
        plan=scoped_plan(part_query,auto._independent_plan(part_query),resolved_timing_family=timing)
    from quote_test_scope import family
    for item in plan:
        item['identification_only']=True
        item['native_articles']=identity.get('_native_articles',[])
        ident=family(item['requested_item'])
        matched=[m for m in identity.get('_component_manifest') or [] if m['intent']==ident and m['variant_confirmed']]
        source_ids=sorted({c['generic_article_id'] for m in matched for c in m['categories']})
        if source_ids:item['source_generic_ids']=source_ids
    products=[];failures=[];seen={};fluid_evidence=[];native_navigation={};demand_diagnostics={};diagram_reads=[]
    async def keep(rows):
        for row in rows or []:
            row=dict(row);row['manufacturer_ref']=clean_code(row.get('manufacturer_ref'))
            from quote_test_articles import enrich
            row=enrich(row,identity.get('_native_articles') or [])
            ident=tuple(str(row.get(k) or '') for k in ('requested_item','manufacturer_ref','brand','position','side'))
            if not row['manufacturer_ref']:continue
            if ident in seen:
                previous=products[seen[ident]]
                if previous.get('price_ron') is None and row.get('price_ron') is not None:
                    products[seen[ident]]=row
                continue
            seen[ident]=len(products);products.append(row)
        await on_products(products)
    async def bounded(label,fn,seconds,default):
        diagnostic(label)
        try:return await asyncio.wait_for(fn(),timeout=seconds)
        except Exception as exc:
            from quote_test_worker import failure_category
            failures.append(dict(phase=label,exception=type(exc).__name__,category=failure_category(str(exc))))
            return default
    target=auto._autototal_target()
    async with auto.websockets.connect(target['webSocketDebuggerUrl'],max_size=32_000_000) as ws:
        base=link.split('#',1)[0]
        async def standard_page(call_id):
            await auto._evaluate(ws,call_id,'location.href='+json.dumps(base+'#/standard?ti='+str(type_id))+';true')
            # Returning from the oil page is a full navigation. Do not issue
            # authenticated reads until the native page/axios context exists.
            await asyncio.sleep(2)
            for attempt in range(20):
                try:
                    if await auto._evaluate(ws,call_id+attempt+1,"document.readyState==='complete' && typeof section!=='undefined'"):return
                except RuntimeError as exc:
                    if not any(w in str(exc).casefold() for w in ('context','navigat','target')):raise
                await asyncio.sleep(.5)
            raise RuntimeError('Catalogue navigation did not finish')
        catalog={}
        from quote_test_fluids import FLUID_IDS,compartments
        if type_id and (not oe_only or requested&FLUID_IDS):
            await standard_page(10)
            if requested&FLUID_IDS:
                expression="(async()=>{const post=%s;return JSON.stringify((await post('/car/capacitati-umplere',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(dict(typeID=str(type_id))))
                raw=await bounded('compartment_capacities',lambda:auto._evaluate(ws,90,expression,True),20,'{}')
                try:raw=json.loads(raw) if isinstance(raw,str) else raw
                except ValueError:raw={}
                fluid_evidence=compartments(raw or {},requested)
        if type_id and not oe_only:
            if 'engine_oil' in requested:
                req=await bounded('oil_specification',lambda:auto._engine_oil_requirements(ws,str(type_id),100,None,vin),20,{})
                req.update(oe_brand=vehicle.get('make') or '',oe_only=True)
                diagnostic('oil_requirements_available' if req.get('engine_oil_options') else 'oil_requirements_missing')
                if req.get('engine_oil_options'):
                    await keep(await bounded('engine_oil',lambda:auto._discover_engine_oil(ws,req,200),45,[]))
            await standard_page(40)
            catalog=await bounded('standard_categories',lambda:auto._standard_categories(ws,str(type_id),300),20,{})
        if type_id and oe_only and any(m.get('variant_confirmed') for m in identity.get('_component_manifest') or []):
            from quote_test_oe_demand import resolve_labels,associated_plan
            await standard_page(100)
            labels,demand_diagnostics=await bounded('native_work_component_labels',
                lambda:resolve_labels(auto,ws,type_id,identity.get('_component_manifest')),60,({},dict(status='read_failed')))
            for read in demand_diagnostics.get('reads') or []:
                if read.get('error'):
                    failures.append(dict(phase='native_work_component_labels',category_id=read.get('category_id'),
                        category=read.get('failure_category') or 'native_metadata_read_failed',
                        exception=read.get('exception_type') or 'UnknownSourceError'))
            if any(f['category'] in {'authentication_required','read_forbidden_or_throttled','read_throttled',
                    'provider_access_blocked','provider_maintenance'} for f in failures):
                return dict(status='no_parts_returned',products=products,parts_policy=parts_policy,
                    identified_oe_candidates=[],read_failures=failures,scope=coverage(query,plan,products),
                    lookup_diagnostics=[dict(component_demand=demand_diagnostics)],fluid_compartments=fluid_evidence,
                    history_reuse=False)
            associated,unresolved=associated_plan(identity.get('_component_manifest'),labels,plan)
            plan.extend(associated)
            demand_diagnostics.update(associated_components=[dict(name=p['requested_item'],source=p['source_component_demand']) for p in associated],
                unresolved_criteria=unresolved)
        # OEM diagrams identify applications. Price availability is a separate
        # read and cannot erase a successfully identified OEM reference.
        oe_targets=None
        timing_probe=oe_only and 'timing_unknown' in requested and timing not in {'belt','chain'}
        if oe_only:
            from quote_test_oe_catalogue import targets
            lookup_plan=plan
            if timing_probe:
                # An unresolved TecDoc power variant must not block reading
                # the independent VIN/OE timing family. Probe both narrowly;
                # only one positively matched native family may resolve it.
                lookup_plan=plan+[dict(requested_item='kit distribuție pe curea'),dict(requested_item='kit distribuție pe lanț')]
            oe_targets,native_navigation=await bounded('vin_oe_linked_taxonomy',lambda:targets(auto,ws,context,vin,part_query,lookup_plan),25,(None,{}))
            if oe_targets is None and any(f['phase']=='vin_oe_linked_taxonomy' for f in failures):
                oe_targets,native_navigation=await bounded('vin_oe_linked_taxonomy_retry',lambda:targets(auto,ws,context,vin,part_query,lookup_plan,call_id=280),25,(None,{}))
                if oe_targets is not None:
                    for failure in failures:
                        if failure['phase']=='vin_oe_linked_taxonomy':failure['recovered']=True
                    native_navigation['taxonomy_retry_recovered']=True
        captured={}
        async def checkpoint_oe(rows):
            for row in rows:
                captured[(row['requested_item'],row['manufacturer_ref'])]=row
            # Probe families remain unselected until one native family resolves.
            if timing_probe:return
            valid=[p for row in rows if allowed_part(row['requested_item'],part_query,plan)
                and (p:=oe_only_product(row)) is not None]
            await keep(valid)
        reader_options=dict(on_candidates=checkpoint_oe,read_diagnostics=diagram_reads,reference_only=True) if oe_only else {}
        candidates=await bounded('vin_oe_diagrams',lambda:auto._discover_oe_vin_candidates(ws,context,vin,part_query,400,
            **reader_options,**({'targets':oe_targets} if oe_targets is not None else {})),140,[])
        if oe_only:
            for row in candidates:captured[(row['requested_item'],row['manufacturer_ref'])]=row
            candidates=list(captured.values())
        if timing_probe:
            from quote_test_oe_catalogue import positive_timing_family
            resolved=positive_timing_family(candidates)
            native_navigation['timing_family_from_oe']=resolved or 'unconfirmed'
            if resolved:
                part_query=query+'; distribuție pe '+('lanț' if resolved=='chain' else 'curea')
                associated=[p for p in plan if p.get('source_component_demand')]
                plan=scoped_plan(part_query,auto._independent_plan(part_query),resolved_timing_family=resolved)+associated
                candidates=[p for p in candidates if not (family(p['requested_item']) or '').startswith('timing_') or family(p['requested_item'])=='timing_'+resolved]
            else:
                # Preserve both source families for review, without selecting
                # a belt/chain repair from a search-group membership flag.
                for p in candidates:
                    if (family(p['requested_item']) or '').startswith('timing_'):
                        p['requires_human_review']=True;p['timing_family_unconfirmed']=True
        source_barriers={'authentication_required','read_forbidden_or_throttled','read_throttled','provider_access_blocked','provider_unavailable'}
        diagram_barrier=any(read.get('category') in source_barriers or any(f.get('category') in source_barriers
            for f in (read.get('unit_scan') or {}).get('failed_units') or []) for read in diagram_reads)
        if oe_only and oe_targets is not None and not diagram_barrier:
            from quote_test_oe_catalogue import full_targets
            present={family(p['requested_item']) for p in candidates if oe_only_product(p) is not None}
            missing=({family(p['requested_item']) for p in plan}-present)|{family(p['requested_item']) for p in plan if (family(p['requested_item']) or '').startswith('timing_')}
            fallback=await bounded('vin_oe_original_categories',lambda:full_targets(auto,ws,context,vin,plan,missing),25,[])
            if fallback:
                native_navigation['full_category_fallbacks']=[{k:v for k,v in t.items() if k in {'requested_item','full_category_id','native_category_path'}} for t in fallback]
                extra=await bounded('vin_oe_original_diagrams',lambda:auto._discover_oe_vin_candidates(ws,context,vin,part_query,700,targets=fallback,**reader_options),100,[])
                if oe_only:extra=list(captured.values())+extra
                merged={(r['requested_item'],r['manufacturer_ref']):r for r in candidates}
                for row in extra:
                    key=(row['requested_item'],row['manufacturer_ref'])
                    if key not in merged or int(row.get('match') or 0)>int(merged[key].get('match') or 0):merged[key]=row
                candidates=list(merged.values())
        groups=defaultdict(list);scoped_oe_candidates=[]
        for row in candidates:groups[(row['requested_item'],row.get('position'),row.get('side'))].append(row)
        # Strict scope also applies to the legacy OE target expansion.
        wanted={p['requested_item'] for p in plan}
        allowed_filters={p['requested_item'] for p in plan if 'filtru' in p['requested_item']}
        for i,(group,rows) in enumerate(groups.items()):
            name=group[0]
            if not oe_only and auto._plain(name).startswith('ulei '):continue
            if not allowed_part(name,part_query,plan):continue
            if 'filtru' in name and name not in allowed_filters:continue
            if 'buson' in auto._plain(name) and name not in wanted:continue
            scoped_oe_candidates.extend(rows)
            native=[p for row in rows if (p:=(oe_only_product(row) if oe_only else oe_identification(row))) is not None]
            if native:await keep(native)
            if oe_only:continue
            # Keep source variants separate; cap per-family price reads while
            # retaining every identified OEM option for human review.
            for j,row in enumerate(rows[:2]):
                if row.get('vin_exact') and row.get('match')==0:continue
                options=await bounded('oe_price:'+name,lambda row=row:auto._search_oe_code_options(ws,row,800+i*100+j*20),22,[])
                if len(rows)>1:
                    options=[dict(p,requires_human_review=True) for p in options]
                await keep(options)
        found={p['requested_item'] for p in products if p.get('price_ron') is not None}
        if type_id and not oe_only:
            for i,item in enumerate(plan):
                if item['requested_item'] in found:continue
                # Generic text/viscosity searches do not establish gearbox or
                # differential specifications, refill quantity or application.
                if auto._plain(item['requested_item']).startswith('ulei '):continue
                options=await bounded('standard_part:'+item['requested_item'],lambda item=item,i=i:auto._discover_standard_product(ws,item,str(type_id),catalog,base,4000+i*50),30,[])
                # Standard type filtering is not VIN/OE applicability proof.
                await keep([dict(p,requires_human_review=True) for p in options])
    scope=coverage(query,plan,products)
    scope['operation_components_require_validation']=any(not m.get('complete_repair_bom') for m in identity.get('_component_manifest') or [])
    incomplete={}
    for read in diagram_reads:
        unit_scan=read.get('unit_scan') or {};category_scan=read.get('category_scan') or {}
        if read.get('status')=='read_failed' or unit_scan.get('truncated') or unit_scan.get('failed_units') or category_scan.get('truncated'):
            incomplete[(read['kind'],read['group_id'])]=read
    scope['native_catalogue_read_incomplete']=bool(incomplete)
    for read in incomplete.values():
        failures.append(dict(phase='vin_oe_diagram',group_id=read['group_id'],category='native_diagram_read_incomplete'))
        if read.get('category'):failures.append(dict(phase='vin_oe_diagram',group_id=read['group_id'],category=read['category']))
        failures.extend(dict(phase='vin_oe_diagram',group_id=read['group_id'],category=f['category'],exception=f.get('exception'))
            for f in (read.get('unit_scan') or {}).get('failed_units') or [] if f.get('category'))
    if oe_only:
        candidates=[{k:v for k,v in row.items() if k!='allowed_brands'} for row in scoped_oe_candidates]
    return dict(status='partial' if products else 'no_parts_returned',products=products,
        parts_policy=parts_policy,identified_oe_candidates=candidates,read_failures=failures,scope=scope,
        lookup_diagnostics=[p['_lookup_diagnostic'] for p in plan if p.get('_lookup_diagnostic')]+([native_navigation] if native_navigation else [])+
            ([dict(component_demand=demand_diagnostics)] if demand_diagnostics else [])+([dict(diagram_reads=diagram_reads)] if diagram_reads else []),
        fluid_compartments=fluid_evidence,
        quantity_policy='Only explicit source quantities; defaults remain unconfirmed.',
        history_reuse=False)
