"""Additional workshop operations; vocabulary only, never estimated catalogue hours."""
import re


def operation_intent(ident,text):
    """A shared action/axle word is not evidence that the physical part was requested."""
    rules={
        'brake_pads':r'placut|pastil', 'brake_discs':r'\bdisc', 'brake_caliper':r'etrier',
        'brake_shoes':r'sabot|ferodou', 'brake_drums':r'tambur',
        'timing_belt':r'curea.{0,30}distribut|distribut.{0,30}curea|timing belt|zahnriemen|courroie', 'timing_chain':r'lant|timing chain',
        'oil_filter':r'filtr\w*\s+(?:de\s+)?ulei',
        'air_filter':r'filtr\w*\s+(?:de\s+)?aer(?!\s+habitaclu)',
        'cabin_filter':r'filtr\w*.{0,20}(?:habitaclu|polen|cabina)|filtru de praf',
        'fuel_filter':r'filtr\w*.{0,15}(?:combustibil|motorin|carburant)',
        'spark_plugs':r'buj|spark plug', 'glow_plugs':r'incandesc|glow plug',
        'clutch':r'ambreiaj|clutch', 'flywheel':r'volant|flywheel',
        'shock_mount':r'flans|suport amortiz|rulment sarcina',
        'spring':r'\barc(?:uri|ul|ulor)?\b', 'wheel_bearing':r'rulment|butuc',
        'alternator':r'alternator|generator', 'starter':r'demaror|electromotor|starter',
        'water_pump':r'pompa.{0,18}(?:apa|racir)', 'thermostat':r'termostat',
        'radiator':r'radiator', 'ac_compressor':r'compresor', 'battery':r'bateri|acumulator',
        'drive_belt':r'curea.{0,18}(?:accesor|alternator|auxiliar)|serpentine belt',
        'lower_arm':r'brat|bascul|trapez', 'tie_rod':r'cap(?:at|ete|ul)?\s+(?:de\s+)?bara|tie rod end',
        'ball_joint':r'pivot|rotula.{0,12}suspens|ball joint',
        'axial_tie_rod':r'(?:bielet|bara).{0,18}(?:axial|directi)|inner tie rod',
        'stabilizer_link':r'(?:bielet|tija).{0,24}(?:stabiliz|antiruliu)|stabilizer link',
        'wheel_alignment':r'geometr|convergent|reglaj directi|aliniere',
        'coolant':r'antigel|lichid.{0,8}racire', 'brake_fluid':r'lichid.{0,8}fran',
        'brake_bleeding':r'aeris',
    }
    family=re.sub(r'_(?:front|rear)$','',ident)
    if ident=='engine_oil':
        if not re.search(r'ulei|revizie',text):return False
        if re.search(r'filtr\w*\s+(?:de\s+)?ulei',text) and not re.search(r'ulei.{0,16}(?:si|cu).{0,10}filtr|(?:schimb|inlocuire)\s+ulei|revizie',text):return False
        return True
    pattern=rules.get(ident) or rules.get(family)
    if pattern and not re.search(pattern,text):return False
    if pattern:
        mentions=list(re.finditer(pattern,text))
        usable=[]
        for mention in mentions:
            prefix=text[max(0,mention.start()-50):mention.start()]
            if re.search(r'(?:fara|nu vreau|nu doresc|nu schimb|nu inlocui)\s+(?:(?:schimb|inlocuire|de|set)\s+)*$',prefix):continue
            if ident=='alternator' and re.search(r'curea\w*\s+(?:de\s+)?$',prefix):continue
            if family=='brake_pads' and re.search(r'(?:senzor\w*\s+(?:de\s+)?uzur\w*|martor\w*\s+(?:de\s+)?uzur\w*)\s*$',prefix):continue
            usable.append(mention)
        if not usable:return False
        clauses=[c for c in re.split(r'[;,]|\bsi\b',text) if re.search(pattern,c)]
        if clauses and all(re.search(r'\b(?:verific\w*|diagno\w*|constat\w*|inspect\w*|testare|control)\b',c)
                           and not re.search(r'\b(?:schimb\w*|inlocu\w*|mont\w*)\b',c) for c in clauses):return False
    if ident=='coolant' and 'antigel' not in text and re.search(r'(?:pompa|radiator|termostat).{0,18}lichid',text):return False
    if family in {'spring','shock_mount','wheel_bearing','shock','brake_caliper','brake_shoes','brake_drums'} and not re.search(r'\b(?:fata|spate)\b',text):return False
    if family in {'shock','wheel_bearing','lower_arm'}:
        nouns={'shock':r'amortiz\w*|telesco(?:p|a)\w*','wheel_bearing':r'rulment\w*|butuc\w*','lower_arm':r'brat\w*|bascul\w*'}
        real=[m for m in re.finditer(nouns[family],text)
              if not re.search(r'(?:flans\w*|suport\w*|bucs\w*|rulment\w*)\s+(?:de\s+)?$',text[max(0,m.start()-30):m.start()])]
        if not real:return False
    if ident.endswith('_front') and 'spate' in text and 'fata' not in text:return False
    if ident.endswith('_rear') and 'fata' in text and 'spate' not in text:return False
    return True
EXTRA_OPERATIONS=[
    dict(id='coolant',canonical='inlocuire lichid de racire',aliases=['schimb antigel','inlocuire antigel','antigel','coolant replacement','schimb lichid de racire']),
    dict(id='brake_fluid',canonical='inlocuire lichid de frana',aliases=['schimb lichid frana','inlocuire lichid de frana','brake fluid replacement']),
    dict(id='brake_bleeding',canonical='aerisire sistem de franare',aliases=['aerisire frane','aerisirea franelor','brake bleeding']),
    dict(id='brake_shoes_rear',canonical='inlocuire saboti de frana spate',aliases=['saboti spate','saboti frana spate','rear brake shoes','ferodouri spate']),
    dict(id='brake_drums_rear',canonical='inlocuire tamburi de frana spate',aliases=['tamburi spate','tamburi frana spate','rear brake drums']),
    dict(id='brake_caliper_front',canonical='inlocuire etrier de frana fata',aliases=['etrier fata','etrier frana fata','front brake caliper']),
    dict(id='wheel_alignment_rear',canonical='reglaj geometrie directie spate',aliases=['geometrie spate','reglaj convergenta spate','rear wheel alignment']),
    dict(id='spring_front',canonical='inlocuire arc suspensie fata',aliases=['arc fata','arcuri fata','arc suspensie fata','front coil spring']),
    dict(id='spring_rear',canonical='inlocuire arc suspensie spate',aliases=['arc spate','arcuri spate','arc suspensie spate','rear coil spring']),
    dict(id='shock_mount_front',canonical='inlocuire suport amortizor fata',aliases=['flansa amortizor fata','flanse fata','suport amortizor fata','front strut mount']),
    dict(id='shock_mount_rear',canonical='inlocuire suport amortizor spate',aliases=['flansa amortizor spate','flanse spate','suport amortizor spate','rear strut mount']),
]


def extra_row_matches(operation_id,text):
    rules={
        'coolant':lambda t:any(w in t for w in ('antigel','lichid de racire','agent de racire','coolant')) and not any(w in t for w in ('pompa','termostat','radiator','senzor','ventilator','vas','expansiune','furtun','conducta','buson')),
        'brake_fluid':lambda t:('lichid' in t and 'fran' in t) or 'brake fluid' in t,
        'brake_bleeding':lambda t:('aeris' in t and 'fran' in t) or 'brake bleeding' in t,
        'brake_shoes_rear':lambda t:('sabot' in t or 'brake shoes' in t) and 'spate' in t and 'fata' not in t and not any(w in t for w in ('parcare','mana','arcuri','cablu')),
        'brake_drums_rear':lambda t:('tambur' in t or 'brake drum' in t) and 'spate' in t and 'fata' not in t,
        'brake_caliper_front':lambda t:'etrier' in t and 'fata' in t and 'spate' not in t and not any(w in t for w in ('suport','piston','garnitura','cablu','motoras','kit repar')),
        'wheel_alignment_rear':lambda t:bool(re.search(r'geometr|converg|unghi.*(?:directie|punte)|aliniere.*(?:roti|directie)',t)) and 'spate' in t and not any(w in t for w in ('senzor','far','camera')),
        'spring_front':lambda t:bool(re.search(r'\barc(?:uri|ul|ulor)?\b',t)) and any(w in t for w in ('elicoidal','suspens','spiral','lamelar','foi')) and 'fata' in t and not any(w in t for w in ('spate','amortizor','frana','etrier','sabot')),
        'spring_rear':lambda t:bool(re.search(r'\barc(?:uri|ul|ulor)?\b',t)) and any(w in t for w in ('elicoidal','suspens','spiral','lamelar','foi')) and 'spate' in t and not any(w in t for w in ('fata','amortizor','frana','etrier','sabot')),
        'shock_mount_front':lambda t:any(w in t for w in ('suport','flans','rulment sarcina')) and 'amortiz' in t and 'fata' in t and 'spate' not in t,
        'shock_mount_rear':lambda t:any(w in t for w in ('suport','flans','rulment sarcina')) and 'amortiz' in t and 'spate' in t and 'fata' not in t,
    }
    rule=rules.get(operation_id)
    return rule(text) if rule else None
