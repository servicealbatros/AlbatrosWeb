"""Intake-only scope contract used by both laboratory readers.

No adviser references, previous fitted parts, prices or invoice quantities.
Missing source data must remain missing rather than become a default order.
"""
import re
from tecrmi_technical_catalogue import text

FILTERS={'oil_filter':'filtru ulei','air_filter':'filtru aer',
         'cabin_filter':'filtru habitaclu','fuel_filter':'filtru combustibil'}

def intents(query):
    from technician_request_worker_v6_time_parse_fix import detect_operations
    result=detect_operations(query.replace('+',' si '))
    plain=text(query)
    if re.search(r'\bulei (?:si )?filtru (?:de )?ulei\b',plain) and not any(i['id']=='engine_oil' for i in result):
        result.append(dict(id='engine_oil',canonical='schimb ulei motor'))
    return result

def scoped_plan(query,legacy):
    """Keep exact requested filters; add missing primary mechanical families."""
    requested={i['id'] for i in intents(query)}
    wanted={name for ident,name in FILTERS.items() if ident in requested}
    rows=[dict(p) for p in legacy if p['requested_item'] not in FILTERS.values()
          or p['requested_item'] in wanted]
    # A drain plug is a possible associated item, never a mandatory requested
    # component unless explicitly requested or its replacement is source-backed.
    rows=[p for p in rows if 'buson' not in text(p['requested_item']) or re.search(r'buson|surub.*golire',text(query))]
    for name in sorted(wanted):
        if not any(p['requested_item']==name for p in rows):
            kind={'filtru ulei':r'FILTRU\s+(?:DE\s+)?ULEI',
                  'filtru aer':r'FILTRU\s+(?:DE\s+)?AER',
                  'filtru combustibil':r'FILTRU\s+(?:COMBUSTIBIL|MOTORINA|BENZINA|CARBURANT)',
                  'filtru habitaclu':r'FILTRU\s+(?:HABITACLU|POLEN|CABINA)'}[name]
            rows.append(dict(requested_item=name,search=name,kind=kind))
    additions={
        'spark_plugs':('bujii','bujie',r'BUJI(?:E|I)(?!.*INCANDESC)'),
        'glow_plugs':('bujii incandescente','bujie incandescenta',r'BUJI.*INCANDESC'),
        'timing_belt':('kit distribuție pe curea','set curea distributie',r'(?:SET|KIT).*CUREA.*DISTRIBUT'),
        'timing_chain':('kit distribuție pe lanț','kit lant distributie',r'(?:KIT|SET).*LANT.*DISTRIBUT'),
        'clutch':('kit ambreiaj','kit ambreiaj',r'(?:KIT|SET).*AMBREIAJ'),
        'flywheel':('volantă','volanta',r'VOLANT'),
        'alternator':('alternator','alternator',r'ALTERNATOR|GENERATOR'),
        'starter':('demaror','starter',r'DEMAROR|STARTER'),
        'thermostat':('termostat','termostat',r'TERMOSTAT'),
        'radiator':('radiator răcire','radiator racire',r'RADIATOR.*RACIRE'),
        'ac_compressor':('compresor aer condiționat','compresor aer conditionat',r'COMPRESOR.*(?:AER|CLIMA)'),
        'battery':('baterie','baterie',r'BATERIE|ACUMULATOR'),
    }
    # A bare "distributie" must not default to belt; source identification is
    # required before either kit is selected. Both remain missing if unresolved.
    if 'timing_unknown' in requested:requested.discard('timing_belt')
    for ident,(name,search,kind) in additions.items():
        if ident in requested and not any(text(p['requested_item'])==text(name) for p in rows):
            rows.append(dict(requested_item=name,search=search,kind=kind,
                brands=('OE','BOSCH','NGK','BERU','DENSO','INA','CONTITECH','GATES','DAYCO','SKF','LUK','SACHS','VALEO','NRF','MAHLE')))
    return rows

def clean_code(value):
    """Strip only the observed retailer stock badge, preserving leading zeros."""
    return re.sub(r'^\s*(?:-\s*)?STOC\s+AD\s+', '',str(value or ''),flags=re.I).strip()

def coverage(query,plan,products):
    requested={i['id'] for i in intents(query)}
    present={text(p.get('requested_item')) for p in products}
    missing=[p['requested_item'] for p in plan if text(p['requested_item']) not in present]
    if 'engine_oil' in requested and 'ulei motor' not in present:missing.append('ulei motor')
    if 'timing_unknown' in requested and not any('distribut' in p for p in present):missing.append('distribuție — tip/componente de confirmat')
    return dict(requested_operations=sorted(requested),missing_requested_parts=sorted(set(missing)),
        scope_recognition='recognized' if requested else 'diagnosis_or_scope_required',
        part_applications_require_review=True,
        automatic_offer_ready=False)
