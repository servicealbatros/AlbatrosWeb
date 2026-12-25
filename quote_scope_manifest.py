"""Complete intake manifest; expansions never become explicit customer requests."""
import re
from tecrmi_technical_catalogue import text

FILTER_PATTERNS={
 'oil_filter':r'filtr\w*\s+(?:de\s+)?ulei',
 'air_filter':r'filtr\w*\s+(?:de\s+)?aer',
 'cabin_filter':r'filtr\w*\s+(?:de\s+)?(?:habitaclu|polen|cabina|clima)',
 'fuel_filter':r'filtr\w*\s+(?:de\s+)?(?:combustibil|motorina|benzina|carburant)'}
EXTRA={
 'intake_cleaning':('curățare galerie admisie',r'curat\w*.*(?:galer\w*.*admis|admis)'),
 'oil_cooler_seals':('înlocuire garnituri răcitor ulei',r'garnitur\w*.*(?:termoflot|racitor.*ulei)'),
 'transmission_oil_unknown':('ulei cutie viteze — tip de confirmat',r'ulei\s+(?:(?:de\s+)?cuti\w*\s+(?:de\s+)?viteze|cv\b)'),
 'fluid_inspection':('verificare fluide',r'verific\w*.*(?:ulei|lichid)')}
EXTRA.update({
 'valve_cover':('înlocuire capac chiulasă',r'capac\w*\s+(?:de\s+)?(?:culbutor\w*|supap\w*|chiulas\w*)'),
 'coolant_flange':('înlocuire racord lichid răcire chiulasă',r'corp\s+apa|flans\w*.*(?:apa|racir)|racord\w*.*chiulas'),
 'gearbox_mount':('înlocuire suport cutie viteze',r'tampon\w*\s+(?:de\s+)?cuti\w*|suport\w*\s+(?:de\s+)?cuti\w*'),
 'egr_valve':('înlocuire supapă recirculare gaze',r'\begr\b|supap\w*.*recircul'),
 'charge_air_hose':('înlocuire furtun aer supraalimentare',r'furtun\w*.*(?:intercooler|supraaliment|aer.*turbo)'),
 'turbo_hose_unknown':('furtun turbo — circuit de confirmat',r'furtun\w*\s+turbo\b'),
 'haldex_oil':('înlocuire ulei cuplaj Haldex',r'ulei\s+(?:de\s+)?haldex'),
 'transmission_filter':('înlocuire filtru cutie viteze',r'filtr\w*.*cuti\w*|filtr\w*.*transmis'),
})
INSPECT=r'verific\w*|control\w*|constatar\w*|diagno\w*|problem\w*|zgomot\w*|martor\w*|smuc\w*|pierder\w*|da fum'
REPLACE=r'inlocu\w*|schimb\w*|montat\w*|repar\w*|curat\w*|revizi\w*'

def manifest(query):
    from technician_request_worker_v6_time_parse_fix import detect_operations,OPERATION_LIBRARY
    original=re.split(r'\|\s*termeni tehnici\s*:',str(query),maxsplit=1,flags=re.I)[0]
    plain=text(original);library={r['id']:r for r in OPERATION_LIBRARY}
    explicit_filters={ident for ident,pattern in FILTER_PATTERNS.items() if re.search(pattern,plain)}
    all_filters=bool(re.search(r'toate filtr|filtrele toate|all filters',plain))
    generic_service=bool(re.search(r'\brevizi\w*\b|\bfiltre\b|full service',plain))
    filter_ids=set(FILTER_PATTERNS) if all_filters or (generic_service and not explicit_filters) else explicit_filters
    clauses=[];operations={};previous_mode='requested';previous_transmission=False
    for raw in re.split(r'[\n;,]+|\s*\+\s*',original):
        raw=raw.strip().lstrip('-• ').strip()
        if not raw:continue
        p=text(raw)
        transmission_filter=bool(re.fullmatch(r'filtru(?:l)?',p) and previous_transmission)
        mode='requested' if re.search(REPLACE,p) else 'inspection' if re.search(INSPECT,p) else previous_mode
        if re.search(r'\b(?:constatar|diagno)',p):mode='diagnosis'
        coolant_drain=bool(re.search(r'golir|golit',p) and re.search(r'instalat|sistem',p) and re.search(r'antigel|racir',plain))
        if coolant_drain:mode='requested'
        if mode=='requested' and re.search(r'\bverific\w*\b',p) and not re.search(r'inlocu|schimb|montat|curat',p):mode='inspection'
        previous_mode=mode
        detected=detect_operations(raw.replace('+',' si '))
        if mode!='requested':
            detected=detect_operations('inlocuire '+re.sub(INSPECT,' ',raw,flags=re.I))
        if coolant_drain:detected.append(dict(id='coolant',canonical='înlocuire lichid de răcire'))
        if mode!='requested' and re.search(r'pierder|scurger|neetan',p) and re.search(r'antigel|racir',p):
            detected=[dict(r,id='coolant_leak_inspection',canonical='Sistem de răcire verificare etanșeitate') if r['id']=='coolant' else r for r in detected]
        # Legacy timing expansions inject an engine service. Remove all such
        # rows, then restore only physical families evidenced in the raw text.
        detected=[r for r in detected if r['id'] not in set(FILTER_PATTERNS)|{'engine_oil'}]
        local_filters={ident for ident,pattern in FILTER_PATTERNS.items() if re.search(pattern,p)}
        if 'oil_filter' in local_filters and re.search(r'cuti|transmis|\bcv\b',p):
            local_filters.remove('oil_filter')
            detected.append(dict(id='transmission_filter',canonical=EXTRA['transmission_filter'][0]))
        if transmission_filter:detected.append(dict(id='transmission_filter',canonical=EXTRA['transmission_filter'][0]))
        if re.search(r'\brevizi\w*\b|\bfiltre\b',p):local_filters|=filter_ids
        for ident in local_filters:
            detected.append(dict(id=ident,canonical=library[ident]['canonical']))
        drivetrain=bool(re.search(r'cuti\w*|transmisi\w*|diferent\w*|\bhaldex\b|\bgrup\b|\bcv\b|\batf\b|\bdtf\b',p))
        previous_transmission=drivetrain or transmission_filter
        oil_engine=bool(re.search(r'\brevizi\w*\b|ulei\s+(?:de\s+)?motor',p))
        if re.search(r'^(?:(?:schimb\w*|inlocu\w*)\s+)?ulei\b',p) and not drivetrain:oil_engine=True
        if oil_engine:detected.append(dict(id='engine_oil',canonical=library['engine_oil']['canonical']))
        if re.search(r'ulei\s+(?:de\s+)?cuti\w*(?:\s+de\s+viteze)?\b|ulei\s+cv\b',p) and not re.search(r'automat|transfer|distribut',p):
            detected.append(dict(id='transmission_oil_unknown',canonical=EXTRA['transmission_oil_unknown'][0]))
        for ident,(label,pattern) in EXTRA.items():
            if ident!='transmission_oil_unknown' and re.search(pattern,p):detected.append(dict(id=ident,canonical=label))
        if re.search(r'bielet\w*.*bara\s+stab\b',p):detected.append(dict(id='stabilizer_link_front',canonical=library['stabilizer_link_front']['canonical']))
        if 'distribut' in p and not re.search(r'cuti\w*.{0,15}distribut',p):
            if bool(re.search(r'\blant\w*\b',p)) != bool(re.search(r'\bcurea\b|\bcurele\b',p)):
                excluded='timing_belt' if re.search(r'\blant\w*\b',p) else 'timing_chain'
                detected=[r for r in detected if r['id']!=excluded]
            if not re.search(r'lant|curea',p):
                detected=[r for r in detected if r['id'] not in {'timing_belt','timing_chain'}]
                if not any(r['id']=='timing_unknown' for r in detected):detected.append(dict(id='timing_unknown',canonical='distribuție — tip de confirmat'))
        ids=[]
        for op in detected:
            op=dict(op,mode=mode,explicit_source=raw)
            ident=op['id'];ids.append(ident)
            # An explicitly requested replacement wins only for that same
            # component; an inspection of another component remains separate.
            if ident not in operations or mode=='requested':operations[ident]=op
        clauses.append(dict(text=raw,mode=mode,operations=sorted(set(ids)),
            status='recognized' if ids else 'diagnosis_required' if mode in {'diagnosis','inspection'} else 'unsupported'))
    return dict(clauses=clauses,operations=list(operations.values()),
        unresolved_clauses=[c['text'] for c in clauses if c['status']!='recognized'],
        inspection_clauses=[c['text'] for c in clauses if c['mode']!='requested'],
        generic_maintenance_requires_confirmation=generic_service and not explicit_filters and not all_filters)
