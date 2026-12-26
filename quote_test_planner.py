"""Independent intake-to-catalogue suggestions, with no reference documents.

Reuses vocabulary and semantic guards, not the commercial maximum-time,
buffer, history lookup or quotation policy. Ambiguous source rows stay open.
"""
import json,re
from tecrmi_technical_catalogue import text


def tokens(value):
    return {'inlocuire' if w in {'schimb','schimbare'} else w for w in text(value).split()
            if w not in {'de','din','pentru','si','la','cu','a','al','ale'}}

def native_label(value):
    value=text(value)
    value=re.sub(r'cure(?:a|le) dintat[ae]', 'curea de distributie',value)
    value=re.sub(r'pompa agent de racire','pompa lichid de racire',value)
    value=re.sub(r'filtrul spatiului de habitaclu|set de filtre pentru habitaclu','filtru habitaclu',value)
    if not re.search(r'climatiz|conditionat',value):
        value=re.sub(r'^(?:agent(?:ul)?|lichidul) de racire\b','lichid de racire',value)
    return value


def propose_oe_parts(candidates):
    """Retain every source alternative; never pick an OE code lexically."""
    groups={}
    for index,p in enumerate(candidates):
        if p.get('brand')!='OE' or not (p.get('native_oe_reference') or p.get('vin_exact_oe_cross_reference')) or not p.get('part_code'):continue
        group=(p.get('requested_item') or p.get('name'),p.get('position'),p.get('side'))
        groups.setdefault(group,[]).append((index,p))
    output=[]
    for group,options in groups.items():
        unique_codes={str(p['part_code']) for _,p in options}
        for index,p in options:
            output.append(dict(candidate_index=index,code=p['part_code'],manufacturer='OE',name=group[0],
                position=group[1],side=group[2],quantity=p.get('quantity'),unit=p.get('unit'),
                quantity_confirmed=p.get('quantity_confirmed') is True,unit_confirmed=p.get('unit_confirmed') is True,
                quantity_source=p.get('quantity_source'),quantity_scope=p.get('quantity_scope'),
                oe_code=p.get('oe_code') or p['part_code'],
                vin_cross_reference=bool(p.get('vin_exact_oe_cross_reference')),application_review_required=True,
                native_applicability=p.get('native_applicability') or 'NOT_EXPOSED',
                native_filter_pending=p.get('native_filter_pending') or [],
                query_group_match=p.get('query_group_match'),
                oe_selection_status='single_source_reference' if len(unique_codes)==1 else 'source_alternatives_require_selection',
                selection_basis='Scoped native OE catalogue reference; group match is not fitment; all alternatives retained',
                catalog_notes=p.get('catalog_notes') or []))
    return output


def propose_parts(candidates,query,*,parts_policy='mixed'):
    """Freeze one independent proposal, distinct from validated billable parts.

    A proposed/default quantity or unknown UOM is explicitly unverified. No
    historical code, price, invoice or advisor document participates in ranking.
    """
    if parts_policy=='oe_only':return propose_oe_parts(candidates)
    if parts_policy!='mixed':raise ValueError('Unknown parts policy')
    groups={}
    for index,p in enumerate(candidates):
        if not p.get('part_code') or not p.get('brand'):continue
        group=(p.get('requested_item') or p.get('name'),p.get('position'),p.get('side'))
        groups.setdefault(group,[]).append((index,p))
    proposed=[]
    for group,options in groups.items():
        item=text(group[0]);preferences=('MANN-FILTER','BOSCH','MAHLE','HENGST','PURFLUX','OE') if 'filtr' in item else ('TRW','DELPHI','LEMFORDER','OE') if any(w in item for w in ('bara','bielet','brat','pivot')) else ('OE','CONTITECH','DAYCO','INA','SKF','SACHS','LUK')
        def rank(option):
            _,p=option;brand=str(p['brand']).upper()
            brand_key=text(brand).replace(' ','')
            preferred_keys=[text(value).replace(' ','') for value in preferences]
            return (bool(p.get('requires_human_review')),not bool(p.get('vin_exact_oe_cross_reference')),
                    preferred_keys.index(brand_key) if brand_key in preferred_keys else len(preferences),str(p['part_code']))
        index,p=min(options,key=rank)
        proposed.append(dict(candidate_index=index,code=p['part_code'],manufacturer=p['brand'],
            name=p.get('requested_item') or p.get('name'),quantity=p.get('quantity'),unit=p.get('unit'),
            quantity_confirmed=p.get('quantity_confirmed') is True,unit_confirmed=p.get('unit_confirmed') is True,
            quantity_source=p.get('quantity_source'),native_article=p.get('native_article'),
            structured_identity_status=p.get('structured_identity_status'),
            generic_article_id=p.get('generic_article_id'),generic_article_label=p.get('generic_article_label'),
            work_category_link_verified=p.get('work_category_link_verified') is True,
            oe_code=p.get('oe_code'),vin_cross_reference=bool(p.get('vin_exact_oe_cross_reference')),
            application_review_required=bool(p.get('requires_human_review')) or not bool(p.get('vin_exact_oe_cross_reference')),
            selection_basis='VIN/OE evidence, then predefined brand preference; no historical reference'))
    return proposed


def side_requests(intents,operations,matcher):
    """An explicit pair can use native side-specific jobs, without doubling one.

    Prefer a genuine native pair job. Otherwise retain each side as a separate
    source operation; the labour calculator still requires overlap evidence.
    """
    expanded=[]
    plural={'lower_arm_front':r'\bbascule(?:le)?\b|\bbrate(?:le)?\b',
            'stabilizer_link_front':r'\bbielete(?:le)?\b'}
    for intent in intents:
        ident=intent['id'];explicit=text(intent.get('explicit_source') or '')
        sides={s for s in ('stanga','dreapta') if re.search(r'\b'+s+r'\b',explicit)}
        pair=(intent.get('quantity_scope')=='pair' or bool(re.search(plural.get(ident,r'(?!)'),explicit))
              or bool(re.search(r'\b(?:ambele|ambelor|pereche)\b',explicit)) or len(sides)==2)
        if ident not in plural or intent.get('mode','requested')!='requested' or not pair or len(sides)==1 or re.search(r'bucs|garnitur',explicit):
            expanded.append(intent);continue
        pair_intent=dict(intent,quantity_scope='pair')
        combined=[o for o in operations if re.search(r'\b(?:ambele|ambelor|pereche)\b',text(o['description']))
                  and matcher(pair_intent,native_label(o['description']))]
        if combined:
            expanded.append(pair_intent);continue
        for side in ('stanga','dreapta'):
            expanded.append(dict(intent,canonical=intent['canonical']+' '+side,
                requested_side=side,quantity_scope='single',source_pair_request=True))
    return expanded


def plan(query,operations):
    from technician_request_worker_v6_time_parse_fix import tecrmi_row_matches_request
    from quote_test_scope import intents as scope_intents
    output=[]
    # '+' is a genuine clause boundary. Flattening it lost the second "ulei"
    # in "filtru ulei + ulei" and hid requests from the scope manifest.
    normalized_query=query
    intents=scope_intents(normalized_query)
    if any(i['id']=='timing_unknown' for i in intents):
        intents=[i for i in intents if i['id'] not in {'timing_belt','timing_chain'}]
    if re.search(r'\bulei si filtru (?:de )?ulei\b',text(normalized_query)) and not any(i['id']=='engine_oil' for i in intents):
        intents.append(dict(id='engine_oil',canonical='schimb ulei motor',matched_alias='ulei + filtru ulei'))
    intents=side_requests(intents,operations,tecrmi_row_matches_request)
    for intent in intents:
        mode=intent.get('mode','requested')
        extra_patterns={
            'valve_cover':r'^(?:capacul?|capac)\s+(?:de\s+)?(?:chiulas|supap|culbutor)',
            'coolant_flange':r'(?:racord|flans|carcasa).*(?:racir|lichid|termostat)',
            'gearbox_mount':r'(?:suport|suspens|tampon).*(?:cuti|transmis)',
            'egr_valve':r'(?:supap|ventil).*(?:recircul|egr)',
            'charge_air_hose':r'furtun.*(?:supraaliment|intercooler|aer.*turbo)',
            'turbo_hose_unknown':r'(?:furtun|conduct).*(?:turbo|supraaliment|intercooler)',
            'haldex_oil':r'ulei.*(?:haldex|cuplaj.*(?:tract|integral))',
            'transmission_filter':r'filtru.*(?:cuti|transmis)',
        }
        if intent['id'] in extra_patterns:
            candidates=[o for o in operations if re.search(extra_patterns[intent['id']],native_label(o['description']))]
        elif intent['id'] in {'intake_cleaning','oil_cooler_seals','transmission_oil_unknown'}:
            patterns={'intake_cleaning':r'curat.*(?:admis|colector)|(?:admis|colector).*curat',
                      'oil_cooler_seals':r'(?:garnitur|etans).*racitor.*ulei|racitor.*ulei.*(?:garnitur|etans)',
                      'transmission_oil_unknown':r'ulei.*(?:cuti|transmis)'}
            candidates=[o for o in operations if re.search(patterns[intent['id']],text(o['description']))]
        else:candidates=[o for o in operations if tecrmi_row_matches_request(intent,native_label(o['description']))]
        if mode!='requested':
            from tecrmi_technical_catalogue import search
            candidates=[o for o in search(operations,intent['canonical'].replace('inlocuire','')) if re.search(r'verific|control|diagn',text(o['description']))]
            # A coolant-concentration test does not diagnose a coolant leak.
            if re.search(r'pierder|scurger|neetan',text(intent.get('explicit_source'))):
                candidates=[o for o in operations if re.search(r'verific|control|diagn',text(o['description']))
                    and re.search(r'etanse|pierder|scurger|presiun',text(o['description']))
                    and (not intent['id'].startswith('coolant') or re.search(r'racir|antigel',text(o['description'])))]
        if intent.get('requested_side'):
            side=intent['requested_side'];other='dreapta' if side=='stanga' else 'stanga'
            candidates=[o for o in candidates if re.search(r'\b'+side+r'\b',text(o['description']))
                        and not re.search(r'\b'+other+r'\b',text(o['description']))]
        # A filter is distinct from its flange/housing and from transmission
        # filtration. These source titles occur together in the real tree.
        if intent['id']=='oil_filter':
            candidates=[o for o in candidates if text(o['description']).startswith('filtru ')
                        and not re.search(r'transmis|cutie|cutia',text(o['description']))]
        if intent['id']=='engine_oil':
            candidates=[o for o in candidates if text(o['description']).startswith('ulei ')]
        if intent['id']=='coolant' and mode=='requested':
            candidates=[o for o in candidates if re.fullmatch(r'lichid de racire (?:inlocuire|schimbare|demontare montare)',native_label(o['description']))]
        if intent['id']=='air_filter':
            candidates=[o for o in candidates if text(o['description']).startswith('filtru ')]
        if intent['id']=='timing_unknown' and mode=='requested':
            candidates=[o for o in operations if re.search(r'(?:curea|lant).{0,40}distribut|distribut.{0,30}(?:curea|lant)',native_label(o['description']))
                        and re.search(r'^(?:set\s+(?:de\s+)?)?(?:curea|lant)',native_label(o['description']))
                        and re.search(r'inlocu|demontare.*montare',text(o['description']))
                        and not re.search(r'capac|carcasa|senzor|verific|reglaj',text(o['description']))]
            complete_sets=[o for o in candidates if re.search(r'\bset\s+(?:de\s+)?(?:lant|cure)',text(o['description']))]
            families={'chain' if 'lant' in text(o['description']) else 'belt' for o in candidates}
            if complete_sets and len(families)==1:candidates=complete_sets
        desired=tokens(intent['canonical'])
        exact=[o for o in candidates if tokens(native_label(o['description']))==desired]
        if not exact:
            # A unique minimal source title may add "de motor". The physical
            # family was checked above; flange, sensor or gearbox never qualify.
            supersets=[o for o in candidates if desired<=tokens(native_label(o['description']))]
            if supersets:
                least=min(len(tokens(native_label(o['description']))-desired) for o in supersets)
                exact=[o for o in supersets if len(tokens(native_label(o['description']))-desired)==least]
        selected=exact[0] if len(exact)==1 else candidates[0] if len(candidates)==1 else None
        if intent['id']=='turbo_hose_unknown':selected=None
        # Source identities/variants, rather than a numerical allowance, decide
        # selection. Never choose the largest norm or consult an invoice.
        output.append(dict(intent=intent['id'],request=intent['canonical'],
            mode=mode,
            requested_side=intent.get('requested_side'),source_pair_request=intent.get('source_pair_request',False),
            status='selected' if selected else 'ambiguous' if candidates else 'not_found',
            reference=selected['reference'] if selected else None,
            candidates=[dict(reference=o['reference'],description=o['description']) for o in candidates]))
    from quote_scope_manifest import manifest
    # Prefer an explicit native combined oil/filter job over adding its two
    # overlapping individual norms. Other operations remain separate scope.
    service=[r for r in output if r['intent'] in {'engine_oil','oil_filter'} and r.get('mode')=='requested']
    if {r['intent'] for r in service}=={'engine_oil','oil_filter'}:
        combined=[o for o in operations if re.search(r'^ulei (?:de )?motor (?:si|cu) filtru (?:de ulei )?(?:inlocuire|demontare)',text(o['description']))
                  and not re.search(r'transmis|cuti|carcasa|flansa',text(o['description']))]
        if len(combined)==1:
            source=combined[0]
            for r in service:r.update(status='selected',reference=source['reference'],source_combined_operation=True,
                candidates=[dict(reference=source['reference'],description=source['description'])])
    unresolved=manifest(query)['unresolved_clauses']
    if not output:
        from tecrmi_technical_catalogue import search
        candidates=search(operations,query)
        output.append(dict(intent='catalogue_query',request=query,status='selected' if len(candidates)==1 else 'ambiguous' if candidates else 'not_found',
            reference=candidates[0]['reference'] if len(candidates)==1 else None,
            candidates=[dict(reference=o['reference'],description=o['description']) for o in candidates]))
    elif unresolved:
        for clause in unresolved:output.append(dict(intent='unresolved_clause',request=clause,status='not_found',reference=None,candidates=[]))
    return output


async def extract(read,identity,vin,query,operations,explicit_reference=None):
    suggestions=plan(query,operations)
    references=list(dict.fromkeys(r['reference'] for r in suggestions if r['reference']))
    # Capture narrow unresolved alternatives as distinct source rows, so an
    # ambiguous operation does not silently lose all available norm evidence.
    for suggestion in suggestions:
        if not suggestion['reference'] and 0<len(suggestion['candidates'])<=3:
            references.extend(c['reference'] for c in suggestion['candidates'])
    references=list(dict.fromkeys(references))
    if explicit_reference:references=[explicit_reference]
    # Bounded by request scope. Every detail is retained independently: included
    # work and variant choices must be checked before computing an overall sum.
    details=[];failures=[]
    for reference in references[:16]:
        try:
            value=await read(1,identity,vin,reference=reference,operations=operations)
            details.append(value)
        except Exception as exc:
            failures.append(dict(reference=reference,exception=type(exc).__name__))
    single=details[0] if len(details)==1 else None
    by_ref={d['operation']['reference']:d for d in details if d.get('operation')}
    for suggestion in suggestions:
        options=[by_ref.get(c['reference']) for c in suggestion['candidates']]
        if suggestion.get('reference') or not options or not all(o and o.get('variants') for o in options):continue
        def signature(detail):
            return json.dumps([{k:v.get(k) for k in ('work_id','technical_hours','qualifiers','included_operations','additional_operations')}
                               for v in detail['variants']],sort_keys=True,ensure_ascii=False)
        if len({signature(o) for o in options})==1:
            suggestion.update(status='selected',reference=options[0]['operation']['reference'],
                              equivalent_source_aliases=[c['reference'] for c in suggestion['candidates']],
                              selection_basis='All source aliases returned identical work IDs, times, qualifiers and included positions')
    from quote_test_labour import calculate
    from labour_vehicle import read_identity
    native_vehicle=(read_identity(identity,1,vin).get('vehicle') or {}) if identity else {}
    calculation=calculate(suggestions,details,vehicle=native_vehicle)
    return dict(operation_plan=suggestions,operation_details=details,
        technical_hours=calculation['technical_hours'],labour_calculation=calculation,
        hours_reference=references[0] if single else dict(source='TecRMI',operation_references=references,calculation=calculation['compound_calculation_source']) if calculation['technical_hours'] is not None else None,
        technical_details=single,technical_detail_failures=failures,
        labour_status='source_rows_captured' if details else 'selection_required',
        total_status='single_operation' if single and len(suggestions)==1 else 'overlap_and_scope_review_required')


def timing_family(suggestions):
    """Only a single source-supported family can disambiguate a bare request."""
    descriptions=[c['description'] for s in suggestions if s['intent'].startswith('timing_') for c in s.get('candidates') or []]
    found=set()
    for label in descriptions:
        if 'lant' in native_label(label):found.add('chain')
        if 'curea' in native_label(label):found.add('belt')
    return next(iter(found)) if len(found)==1 else None
