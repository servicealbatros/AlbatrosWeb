"""Intake-only scope contract used by both laboratory readers.

No adviser references, previous fitted parts, prices or invoice quantities.
Missing source data must remain missing rather than become a default order.
"""
import re
from tecrmi_technical_catalogue import text

FILTERS={'oil_filter':'filtru ulei','air_filter':'filtru aer',
         'cabin_filter':'filtru habitaclu','fuel_filter':'filtru combustibil'}

def family(name):
    p=text(name)
    if 'filtr' in p and re.search(r'cuti|transmis|\bcv\b',p):return 'transmission_filter'
    for ident,label in FILTERS.items():
        if text(label) in p:return ident
    extended={'engine_oil':r'^ulei.*motor','coolant':r'^antigel$|^lichid.*racir',
              'thermostat':r'termostat',
              'automatic_transmission_oil':r'^ulei.*cutie.*automat',
              'transfer_case_oil':r'^ulei.*cutie.*transfer',
              'transmission_oil_unknown':r'^ulei.*cutie',
              'differential_oil_rear':r'^ulei.*diferential.*spate',
              'differential_oil_front':r'^ulei.*diferential.*fata',
              'valve_cover':r'capac.*(?:chiulas|culbutor|supap)',
              'coolant_flange':r'(?:corp|racord|flans).*(?:apa|racir|chiulas)',
              'gearbox_mount':r'(?:tampon|suport|suspens).*cuti',
              'egr_valve':r'\begr\b|supap.*recircul',
              'charge_air_hose':r'furtun.*(?:supraaliment|intercooler)',
              'haldex_oil':r'ulei.*haldex',
              'transmission_filter':r'filtru.*(?:cuti|transmis)'}
    for ident,pattern in extended.items():
        if re.search(pattern,p):return ident
    axle='rear' if 'spate' in p else 'front'
    if 'placut' in p:return 'brake_pads_'+axle
    if 'disc' in p and 'fran' in p:return 'brake_discs_'+axle
    if 'etrier' in p:return 'brake_caliper_'+axle
    if 'pivot' in p:return 'ball_joint_front'
    if 'cap' in p and 'bara' in p:return 'tie_rod'
    if 'bielet' in p and 'axial' in p:return 'axial_tie_rod'
    if 'bielet' in p and ('stabiliz' in p or 'antiruliu' in p):return 'stabilizer_link_front'
    if 'bascul' in p or 'brat suspensie' in p:return 'lower_arm_front'
    if 'curea' in p and 'accesor' in p:return 'drive_belt'
    if 'pompa' in p and 'apa' in p:return 'water_pump'
    if 'amortizor' in p:return 'shock_'+axle
    if 'rulment' in p and 'roata' in p:return 'wheel_bearing_'+axle
    if 'distribut' in p:return 'timing_chain' if 'lant' in p else 'timing_belt' if 'curea' in p else 'timing_unknown'
    return None

def allowed_part(name,query,plan):
    # Associated components need an explicit, confirmed native work demand.
    # A caller-supplied label or generic ID alone cannot widen intake scope.
    for item in plan:
        demand=item.get('source_component_demand') or {}
        if (text(item['requested_item'])==text(name) and demand.get('source')=='/car/repair/getProd'
                and demand.get('variant_confirmed') is True and demand.get('operation_reference')
                and demand.get('work_id') and str(demand.get('criterion_id') or '0')=='0'
                and not str(demand.get('criterion_value') or '').strip()):return True
    requested={i['id'] for i in intents(query) if i.get('mode')=='requested'}
    f=family(name)
    if f:return f in requested or (f.startswith('timing_') and 'timing_unknown' in requested)
    return text(name) in {text(p['requested_item']) for p in plan if not p.get('source_component_demand')}

def intents(query):
    from quote_scope_manifest import manifest
    return manifest(query)['operations']

def scoped_plan(query,legacy,*,resolved_timing_family=None):
    """Keep exact requested filters; add missing primary mechanical families."""
    requested={i['id'] for i in intents(query) if i.get('mode')=='requested'}
    if 'timing_unknown' in requested and resolved_timing_family in {'belt','chain'}:
        requested.remove('timing_unknown')
        requested.add('timing_'+resolved_timing_family)
    wanted={name for ident,name in FILTERS.items() if ident in requested}
    rows=[dict(p) for p in legacy if family(p['requested_item']) in requested]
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
        'brake_pads_front':('plăcuțe frână față','placute frana',r'PLACUT.*FRAN'),
        'brake_pads_rear':('plăcuțe frână spate','placute frana',r'PLACUT.*FRAN'),
        'engine_oil':('ulei motor','ulei motor',r'ULEI.*MOTOR'),
        'coolant':('antigel','antigel',r'ANTIGEL|LICHID.*RACIR'),
        'valve_cover':('capac chiulasă','capac chiulasa',r'CAPAC.*(?:CHIULAS|CULBUTOR|SUPAP)'),
        'coolant_flange':('racord apă chiulasă','racord apa chiulasa',r'(?:RACORD|FLANS|CORP).*(?:APA|RACIR|CHIULAS)'),
        'gearbox_mount':('suport cutie viteze','suport cutie viteze',r'(?:SUPORT|TAMPON).*(?:CUTIE|TRANSMIS)'),
        'egr_valve':('supapă recirculare gaze','supapa recirculare gaze',r'(?:SUPAP|VENTIL).*(?:RECIRCUL|EGR)'),
        'charge_air_hose':('furtun aer supraalimentare','furtun aer supraalimentare',r'FURTUN.*(?:SUPRAALIMENT|INTERCOOLER)'),
        'haldex_oil':('ulei Haldex','ulei haldex',r'ULEI.*HALDEX'),
        'transmission_filter':('filtru cutie viteze','filtru cutie viteze',r'FILTRU.*(?:CUTIE|TRANSMIS)'),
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
        'water_pump':('pompă apă','pompa apa',r'POMPA.*(?:APA|RACIRE)'),
        'shock_front':('amortizoare față','amortizor',r'AMORTIZOR(?!.*(?:USA|CAPOTA|PORTBAGAJ))'),
        'shock_rear':('amortizoare spate','amortizor',r'AMORTIZOR(?!.*(?:USA|CAPOTA|PORTBAGAJ))'),
        'lower_arm_front':('braț suspensie față','brat suspensie',r'(?:BRAT|BASCULA).*(?:SUSPENSIE|TRANSVERSAL)'),
        'stabilizer_link_front':('bieletă bară stabilizatoare','bieleta antiruliu',r'(?:BIELETA|TIJA).*(?:ANTIRULIU|STABILIZ)'),
        'oil_cooler_seals':('garnituri răcitor ulei','garnitura radiator ulei',r'GARNITUR.*(?:RADIATOR|RACITOR|ULEI)'),
        'automatic_transmission_oil':('ulei cutie automată','ulei cutie automata',r'ULEI.*(?:AUTOMAT|ATF)'),
        'automatic_transmission_service':('kit service cutie automată','set schimb ulei cutie automata',r'(?:SET|KIT).*CUTIE'),
        'transmission_oil_unknown':('ulei cutie viteze','ulei cutie viteze',r'ULEI.*(?:TRANSMIS|CUTIE)'),
        'transfer_case_oil':('ulei cutie transfer','ulei cutie transfer',r'ULEI.*TRANSFER'),
        'differential_oil_front':('ulei diferențial față','ulei diferential',r'ULEI.*(?:DIFERENT|TRANSMIS)'),
        'differential_oil_rear':('ulei diferențial spate','ulei diferential',r'ULEI.*(?:DIFERENT|TRANSMIS)'),
    }
    # A bare "distributie" must not default to belt; source identification is
    # required before either kit is selected. Both remain missing if unresolved.
    if 'timing_unknown' in requested:requested.discard('timing_belt')
    for ident,(name,search,kind) in additions.items():
        if ident in requested and not any(text(p['requested_item'])==text(name) for p in rows):
            rows.append(dict(requested_item=name,search=search,kind=kind,
                brands=('OE','BOSCH','NGK','BERU','DENSO','INA','CONTITECH','GATES','DAYCO','SKF','LUK','SACHS','VALEO','NRF','MAHLE')))
    for row in rows:
        f=family(row['requested_item'])
        if f=='cabin_filter':
            row['catalogue_aliases']=['filtru spatiu interior','filtru aer habitaclu','filtru polen']
            row['kind']=r'FILTRU.*(?:HABITACLU|POLEN|CABINA|SPATIU.*INTERIOR)'
        elif f=='timing_belt':
            row['catalogue_aliases']=['kit distributie','set curea dintata','curea distributie','curea dintata','distributie']
            row['kind']=r'(?:SET|KIT).*(?:CUREA|CURELE|DISTRIBUT)|(?:CUREA|CURELE).*DINTAT.*(?:SET|KIT)'
        elif f=='timing_chain':row['catalogue_aliases']=['lant distributie','set lant distributie','distributie']
        elif f=='brake_discs_front' or f=='brake_discs_rear':row['catalogue_aliases']=['disc frana','discuri frana']
    return rows

def clean_code(value):
    """Strip only the observed retailer stock badge, preserving leading zeros."""
    return re.sub(r'^\s*(?:-\s*)?STOC\s+AD\s+', '',str(value or ''),flags=re.I).strip()

def coverage(query,plan,products):
    from quote_scope_manifest import manifest
    scope=manifest(query)
    requested={i['id'] for i in scope['operations'] if i.get('mode')=='requested'}
    present={text(p.get('requested_item')) for p in products}
    missing=[p['requested_item'] for p in plan if text(p['requested_item']) not in present]
    if 'engine_oil' in requested and 'ulei motor' not in present:missing.append('ulei motor')
    if 'timing_unknown' in requested and not any('distribut' in p for p in present):missing.append('distribuție — tip/componente de confirmat')
    mapped={i for i in requested if i in FILTERS or i in {'engine_oil','timing_unknown','timing_belt','timing_chain','spark_plugs','glow_plugs','clutch','flywheel','alternator','starter','thermostat','radiator','ac_compressor','battery'}}
    mapped|={'oil_cooler_seals','automatic_transmission_oil','automatic_transmission_service','transmission_oil_unknown','transfer_case_oil','differential_oil_front','differential_oil_rear'}
    mapped|={family(p['requested_item']) for p in plan if family(p['requested_item'])}
    unsupported=sorted(requested-mapped)
    for ident in unsupported:
        if not any(text(p.get('requested_item'))==text(next(i['canonical'] for i in scope['operations'] if i['id']==ident)) for p in products):
            missing.append(next(i['canonical'] for i in scope['operations'] if i['id']==ident))
    return dict(requested_operations=sorted(requested),missing_requested_parts=sorted(set(missing)),
        manifest=scope,unresolved_clauses=scope['unresolved_clauses'],unsupported_part_operations=unsupported,
        inspection_requires_confirmation=bool(scope['inspection_clauses']),
        scope_recognition='recognized' if requested else 'diagnosis_or_scope_required',
        part_applications_require_review=True,
        automatic_offer_ready=False)
