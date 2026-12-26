"""Request-scoped OE navigation using the provider's linked native taxonomy.

No reference invoice, supplier article ranking or guessed assembly quantities.
Menu nodes without a link are never queried as if they were part diagrams.
"""
import asyncio,json,re,time
from quote_test_scope import family
from tecrmi_technical_catalogue import text

def nodes(value,path=()):
    for row in value if isinstance(value,list) else []:
        if not isinstance(row,dict):continue
        current=path+(str(row.get('name') or ''),)
        yield dict(row,_path=' / '.join(current))
        yield from nodes(row.get('childs') or [],current)

# Native labels in the quick taxonomy, native part descriptions in diagrams.
# Match physical components, never a generic "engine" or full vehicle BOM.
RULES={
 'thermostat':(r'termostat',r'racir',('thermostat','termostat'),('seal','gasket','garnitura','sensor','senzor','bolt','surub')),
 'brake_pads_front':(r'placut.*fran|set.*placut',r'fran',('brake pads','brake pad set','disc brake pad','placute frana','set placute'),('sensor','senzor','wear indicator','disc brake rotor')),
 'brake_pads_rear':(r'placut.*fran|set.*placut',r'fran',('brake pads','brake pad set','disc brake pad','placute frana','set placute'),('sensor','senzor','wear indicator','disc brake rotor')),
 'oil_filter':(r'filtru (?:de )?ulei',r'motor|filtre',('oil filter','oil-filter','filtru ulei','filtru de ulei','cartus filtru+garnit'),('transmission','gearbox','cutie')),
 'air_filter':(r'filtru (?:de )?aer',r'filtre|admisie',('air filter','air-filter','filtru de aer','filtru aer','cartus filtru de aer'),('housing','carcasa','gasket','garnitura')),
 'fuel_filter':(r'filtru (?:de )?combustibil',None,('fuel filter','fuel-filter','filtru de combustibil','filtru combustibil','filtru motorina','filtru benzina','filtru carburant','cartus filtru+garnit'),('pump','pompa','sender','senzor')),
 'cabin_filter':(r'filtru.*(?:habitaclu|polen|interior)',None,('microfilter','cabin filter','interior filter','filtru habitaclu','filtru polen','filtru cabina','filtru de praf','filtru miros','cartus filtrant cu filtrare miros'),('housing','carcasa')),
 'timing_belt':(r'^(?:set )?curea (?:de )?distributie(?: set)?$',None,('timing belt','toothed belt','curea dintata','curea de distributie','curea distributie','tensioning roller','tensioner pulley','guide pulley'),('cover','capac','bolt','surub')),
 'timing_chain':(r'lant de distributie|ghidaj lant|intinzator lant',None,('timing chain','lant distributie','lant de distributie','chain tensioner','chain guide','guide rail','tensioning rail'),('cover','capac')),
 'engine_oil':(r'^uleiuri$',r'motor.*ungere',('engine oil','motor oil','ulei motor'),('gear oil','gearbox','transmission','atf')),
 'coolant':(r'^antigel$',r'racire',('anti-freeze','antifreeze','antigel','coolant'),('sensor','senzor','hose','furtun','pump','pompa','washer','windshield','glass','parbriz')),
 'transmission_oil_unknown':(r'^uleiuri$',r'cutie.*viteze',('transmission oil','transmission fluid','gear oil','gearbox oil','automatic gearbox','ulei cutie','atf'),('engine oil','motor oil')),
 'automatic_transmission_oil':(r'^uleiuri$',r'cutie.*automata',('transmission oil','transmission fluid','automatic gearbox','ulei cutie','atf'),('engine oil','motor oil')),
 'haldex_oil':(r'^uleiuri$',r'antrenare punte',('haldex','coupling oil','ulei cuplaj'),('engine oil',)),
 'transfer_case_oil':(r'^uleiuri$',r'antrenare punte',('transfer case oil','transfer box oil','ulei cutie transfer'),()),
 'differential_oil_front':(r'^uleiuri$',r'antrenare punte',('hypoid axle oil','differential oil','ulei diferential'),()),
 'differential_oil_rear':(r'^uleiuri$',r'antrenare punte',('hypoid axle oil','differential oil','ulei diferential'),()),
 'valve_cover':(r'garnitura /?capac supape|capac culbutori|capacul? chiulas',None,('cylinder head cover','valve cover','rocker cover','capac supape','capac culbutori','capac chiulasa'),('gasket','garnitura','seal','bolt','surub','nut,')),
 'coolant_flange':(r'termostat|flansa.*racir|furtun.*racir',r'racir',('coolant flange','coolant pipe','coolant connection','water flange','water outlet','racord apa','flansa apa','stut lichid racire','flansa lichid de racire'),('seal','gasket','garnitura','bolt')),
 'gearbox_mount':(r'suport.*(?:cutie|transmis)|suspensie.*cutie|montare.*cutie|suspendare',r'cutie',('transmission mounting','gearbox mounting','gearbox support','cutie de viteze, suport','suport cutie','tampon cutie','suspensie cutie'),('bolt','surub','nut,')),
 'transmission_filter':(r'filtru|baie ulei',r'cutie.*viteze',('oil strainer','oil filter','transmission filter','filter kit','filtru ulei','filtru cutie','oil pan with'),('engine oil filter',)),
 'egr_valve':(r'recirculare.*(?:egr|rge|gaz)|supapa.*recircul',None,('egr valve','egr module','exhaust gas recirculation valve','supapa egr','supapa recirculare','ventil recirculare'),('gasket','garnitura','vacuum','hose','furtun')),
 'charge_air_hose':(r'furtun|conduct',r'supraaliment|admis',('charge air hose','pressure hose','intercooler hose','furtun supraalimentare','furtun aer'),('oil pipe','coolant')),
}

def positive_timing_family(candidates):
    from quote_test_oe_evidence import application_verified
    found={family(p.get('requested_item')) for p in candidates if application_verified(p)
           and family(p.get('requested_item')) in {'timing_belt','timing_chain'}}
    return next(iter(found)).split('_',1)[1] if len(found)==1 else None

FULL_RULES={
 'brake_pads_front':(r'front.*brake|fran.*fata',RULES['brake_pads_front'][2],RULES['brake_pads_front'][3]),
 'brake_pads_rear':(r'rear.*brake|fran.*spate',RULES['brake_pads_rear'][2],RULES['brake_pads_rear'][3]),
 'thermostat':(r'termostat|circuit racire|racire motor',RULES['thermostat'][2],RULES['thermostat'][3]),
 'lower_arm_front':(r'tren fata|suspensie fata|brat suspens',('wishbone','control arm','brat suspensie','brat inf','brat sup','bascula'),('bolt','surub','bucsa','bushing')),
 'stabilizer_link_front':(r'tren fata|bara stabiliz|antiruliu',('stabilizer link','stabiliser link','anti-roll bar link','bieleta antiruliu','bieleta stabiliz'),('bushing','bucsa','bolt','surub')),
 'valve_cover':(r'capac culbut|capac supap|capac chiulas|cylinder head|valve cover|rocker.*cover',RULES['valve_cover'][2],RULES['valve_cover'][3]),
 'coolant_flange':(r'termostat|circuit racire|racire motor|engine cooling|cooling system coolant hoses',RULES['coolant_flange'][2],RULES['coolant_flange'][3]),
 'gearbox_mount':(r'suport.*cuti|suspendare.*cuti|gearbox suspension|transmission.*(?:suspension|mounting)',RULES['gearbox_mount'][2],RULES['gearbox_mount'][3]),
 'egr_valve':(r'recircul|antipoluare|depoluare',RULES['egr_valve'][2],RULES['egr_valve'][3]),
 'timing_belt':(r'distribut|valve train|timing belt',RULES['timing_belt'][2],RULES['timing_belt'][3]),
 'timing_chain':(r'distribut|valve train|timing chain',RULES['timing_chain'][2],RULES['timing_chain'][3]),
}

# These factory sections exist independently of the quick component taxonomy.
# In particular, BMW's service/fluids pages are absent from its quick oil group.
# Match the full path so an engine filter cannot come from gearbox lubrication.
FULL_PATH_RULES={
 'engine_oil':r'engine oil maintenance service|auxiliary materials fluids|ulei.*motor|fluide.*exploatare',
 'coolant':r'auxiliary materials fluids|antigel|fluide.*exploatare',
 'transmission_oil_unknown':r'auxiliary materials fluids|(?:cutie|transmission).*(?:ulei|oil)',
 'automatic_transmission_oil':r'auxiliary materials fluids|(?:cutie.*automat|automatic transmission).*(?:ulei|oil)',
 'haldex_oil':r'auxiliary materials fluids|haldex',
 'transfer_case_oil':r'auxiliary materials fluids|transfer.*(?:oil|ulei)',
 'differential_oil_front':r'auxiliary materials fluids|diferential.*ulei',
 'differential_oil_rear':r'auxiliary materials fluids|diferential.*ulei',
 'oil_filter':r'engine oil maintenance service|^engine lubrication system|^motor .*ungere|filtr.*ulei.*motor',
 'air_filter':r'intake muffler|air filter|filtr.*aer',
 'fuel_filter':r'fuel supply fuel feed|fuel filter|filtr.*(?:combustibil|motorin|benzin)',
 'cabin_filter':r'microfilter|cabin filter|filtr.*(?:habitaclu|polen)',
 'transmission_filter':r'(?:automatic transmission|cutie.*automat).*(?:oil|filter|ulei|filtr)',
}
FULL_RULES.update({ident:(pattern,RULES[ident][2],RULES[ident][3]) for ident,pattern in FULL_PATH_RULES.items()})


def original_catalogue_families(plan,candidates):
    """One quick fluid/kit variant is not the whole original service section."""
    from quote_test_parts import oe_only_product
    from quote_test_fluids import FLUID_IDS
    wanted={family(p['requested_item']) for p in plan}
    present={family(p['requested_item']) for p in candidates if oe_only_product(p) is not None}
    return (wanted-present)|(wanted&FLUID_IDS)|{i for i in wanted if i and i.startswith('timing_')}

async def full_targets(auto,ws,context,vin,plan,missing,call_id=600):
    relevant=[p for p in plan if family(p['requested_item']) in missing and family(p['requested_item']) in FULL_RULES]
    lx=next(iter((context.get('lx_catalog') or {}).values()),{})
    if not relevant or not lx.get('catalog') or not lx.get('ssd'):return []
    payload=dict(t_id='0',c_id=str(lx['catalog']),s_id=str(lx['ssd']),vin=vin)
    expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/get-lcar-categories',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(payload))
    raw=await auto._evaluate(ws,call_id,expr,True);tree=json.loads(raw) if isinstance(raw,str) else raw
    output=[]
    for item in relevant:
        ident=family(item['requested_item']);pattern,terms,exclude=FULL_RULES[ident]
        from quote_test_fluids import FLUID_IDS
        candidates=[r for r in nodes((tree or {}).get('categs')) if str(r.get('categoryid') or '').isdigit()
            and re.search(pattern,text(r['_path'] if ident in FULL_PATH_RULES and ident not in FLUID_IDS else r['name']))]
        ordered=sorted(candidates,key=lambda r:(len(r['_path']),str(r['categoryid'])))
        limit=3 if ident in FULL_PATH_RULES else 8
        for row in ordered[:limit]:
            output.append(dict(requested_item=item['requested_item'],group_id=int(row['categoryid']),full_category_id=str(row['categoryid']),
                full_category_ssd=row.get('ssd'),native_category_path=row['_path'],terms=terms,exclude=exclude,
                component_only=ident.startswith('timing_'),front=ident.endswith('_front'),rear=ident.endswith('_rear'),
                require_position_context=ident.endswith(('_front','_rear')),
                category_scan=dict(available=len(ordered),selected=min(limit,len(ordered)),truncated=len(ordered)>limit)))
    return output


UNIT_PATTERNS={
 'engine_oil':r'\b(?:engine|motor) oils?\b|ulei.*motor',
 'coolant':r'anti freeze|antifreeze|antigel|coolant|engine oil maintenance service',
 'transmission_oil_unknown':r'(?:transmission|gearbox).*(?:oil|fluid)|(?:oil|fluid).*(?:transmission|gearbox)|ulei.*cutie|cutie.*ulei',
 'automatic_transmission_oil':r'(?:transmission|gearbox).*(?:oil|fluid)|(?:oil|fluid).*(?:transmission|gearbox)|ulei.*cutie|cutie.*ulei',
 'haldex_oil':r'haldex|coupling.*oil|ulei.*cuplaj',
 'transfer_case_oil':r'transfer.*(?:oil|fluid)|ulei.*transfer',
 'differential_oil_front':r'(?:diff|axle).*(?:oil|fluid)|ulei.*(?:difer|punte)',
 'differential_oil_rear':r'(?:diff|axle).*(?:oil|fluid)|ulei.*(?:difer|punte)',
 'oil_filter':r'oil filter|filtru.*ulei|engine oil maintenance service',
 'air_filter':r'air filter|intake muffler|intake silencer|filtru.*aer',
 'fuel_filter':r'fuel filter|filtru.*(?:motorin|combustibil|benzin)',
 'cabin_filter':r'microfilter|cabin filter|filtru.*(?:polen|habitaclu)',
 'transmission_filter':r'(?:transmission|gearbox).*(?:oil|filter)|(?:oil|filter).*(?:transmission|gearbox)|filtru.*cutie|cutie.*(?:baie|ulei)',
}


def unit_scope_key(target):
    return UNIT_PATTERNS.get(family(target.get('requested_item')))


def scoped_units(units,target):
    pattern=unit_scope_key(target)
    if not pattern:return units,dict(status='category_scope',excluded_units=0)
    selected=[];market_pending=0
    for row in units:
        label=text(row.get('name'))
        if not re.search(pattern,label):continue
        # A country-specific factory page is not evidence that the VIN belongs
        # to that market. Prefer neutral component pages without guessing it.
        if re.search(r'\bchina|japan|indonesia|thailand|south korea|usmca|rest of world|\bus\b',label):
            market_pending+=1;continue
        selected.append(row)
    return selected,dict(status='native_unit_names' if selected else 'no_matching_units',
        excluded_units=len(units)-len(selected),unconfirmed_market_units=market_pending)

async def full_group(auto,ws,payload,target,call_id):
    """Adapt only the verified native subcat -> image -> repere contract."""
    p=dict(payload,s_id=target.get('full_category_ssd') or payload['s_id'],g_id=target['full_category_id'])
    expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/get-lcar-subcat',%s)).data?.result||[]);})()"%(auto._post_helper_js(),json.dumps(p))
    raw=await auto._evaluate(ws,call_id,expr,True);units=json.loads(raw) if isinstance(raw,str) else raw
    units=[u for u in units if isinstance(u,dict) and u.get('unitid')] if isinstance(units,list) else []
    available=len(units);units,unit_scope=scoped_units(units,target)
    group=dict(name=target.get('native_category_path'),units=[]);started=time.monotonic();errors=[];read_count=0
    # Read every scoped unit up to an explicit budget. The old first-three
    # slice silently lost later diagrams and their parts.
    for i,unit in enumerate(units[:24]):
        if time.monotonic()-started>35:break
        if not isinstance(unit,dict) or not unit.get('unitid'):continue
        if i:await asyncio.sleep(.25)
        q=dict(p,s_id=unit.get('ssd') or p['s_id'],u_id=unit['unitid'],repere=True)
        expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/get-lcar-image',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(q))
        try:
            raw=await auto._evaluate(ws,call_id+i+1,expr,True);image=json.loads(raw) if isinstance(raw,str) else raw
        except Exception as exc:
            from quote_test_worker import failure_category
            category=failure_category(str(exc))
            errors.append(dict(unit_index=i,exception=type(exc).__name__,category=category));read_count+=1
            if category in {'authentication_required','read_forbidden_or_throttled','read_throttled','provider_access_blocked','provider_unavailable'}:break
            continue
        read_count+=1
        details=(image or {}).get('repere')
        if isinstance(details,list):group['units'].append(dict(name=unit.get('name'),filter=unit.get('filter'),attributes=unit.get('attributes') or [],details=details))
    return dict(groups=[group],read_diagnostics=dict(available_units=available,eligible_units=len(units),read_units=read_count,
        truncated=read_count<len(units),unit_scope=unit_scope,scope_unconfirmed=unit_scope['status']=='no_matching_units',failed_units=errors))

def select_targets(query,plan,tree,legacy):
    linked=[r for r in nodes(tree.get('categs') or []) if str(r.get('link'))=='1' and str(r.get('quickgroupid') or '').isdigit()]
    result=[];diagnostics=[]
    for item in plan:
        name=item['requested_item'];ident=family(name)
        # Some labels need the explicit intent rather than a legacy alias.
        if ident is None:
            from quote_scope_manifest import manifest
            exact=[op['id'] for op in manifest(query)['operations'] if text(op.get('canonical'))==text(name)]
            ident=exact[0] if len(exact)==1 else None
        custom=item.get('oe_rule') if item.get('source_component_demand') else None
        axle_intent=(item.get('source_component_demand') or {}).get('intent') if custom else ident
        rule=(custom['category_pattern'],custom.get('context_pattern'),tuple(custom['terms']),tuple(custom.get('exclude') or [])) if custom else RULES.get(ident)
        matched=[]
        if rule:
            label,context,terms,exclude=rule
            matched=[r for r in linked if re.search(label,text(r['name'])) and (not context or re.search(context,text(r['_path'])))]
            # Narrow named leaves first. Shared native group IDs are cached by
            # the reader. A bounded group list prevents a broad BOM dump.
            ordered=sorted(matched,key=lambda r:(len(r['_path']),str(r['quickgroupid'])))
            matched=ordered[:12]
            for row in matched:
                result.append(dict(requested_item=name,group_id=int(row['quickgroupid']),terms=terms,exclude=exclude,
                    native_category_path=row['_path'],component_only=bool(custom or ident and ident.startswith('timing_')),
                    **(dict(front=axle_intent.endswith('_front'),rear=axle_intent.endswith('_rear'),require_position_context=True) if axle_intent and axle_intent.startswith('brake_pads_') else {}),
                    source_component_demand=item.get('source_component_demand'),
                    category_scan=dict(available=len(ordered),selected=len(matched),truncated=len(ordered)>len(matched))))
        if not matched:
            # Preserve established VIN readers for other physical families;
            # remove headings that the live native taxonomy says lack a link.
            nonlinks={str(r.get('quickgroupid')) for r in nodes(tree.get('categs') or []) if str(r.get('link'))=='0'}
            from quote_test_scope import allowed_part
            result.extend(dict(r) for r in legacy if str(r.get('group_id')) not in nonlinks and allowed_part(r['requested_item'],query,plan)
                          and (family(r['requested_item'])==ident if ident else r['requested_item']==name))
        diagnostics.append(dict(requested_item=name,family=ident,linked_categories=[dict(id=r['quickgroupid'],path=r['_path']) for r in matched],status='linked_native_categories' if matched else 'legacy_or_unavailable'))
    unique={}
    for row in result:unique[(row['requested_item'],row['group_id'],row.get('front'),row.get('rear'))]=row
    return list(unique.values()),diagnostics

async def targets(auto,ws,context,vin,query,plan,call_id=250):
    lx=next(iter((context.get('lx_catalog') or {}).values()),{})
    if not lx.get('catalog') or not lx.get('ssd') or not hasattr(auto,'_evaluate'):
        return None,dict(status='native_taxonomy_unavailable',categories=[])
    payload=dict(t_id='0',c_id=str(lx['catalog']),s_id=str(lx['ssd']),vin=vin)
    expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/get-lcar-groups',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(payload))
    raw=await auto._evaluate(ws,call_id,expr,True)
    tree=json.loads(raw) if isinstance(raw,str) else raw
    if not isinstance(tree,dict) or not isinstance(tree.get('categs'),list):
        return None,dict(status='native_taxonomy_not_returned',categories=[])
    result,diagnostics=select_targets(query,plan,tree,auto._oe_vin_targets(query))
    return result,dict(status='native_taxonomy_captured',categories=diagnostics)
