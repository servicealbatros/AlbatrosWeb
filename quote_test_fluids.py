"""Per-compartment evidence. Never reuse engine approval for transmission oil."""
import re
from tecrmi_technical_catalogue import text

FLUID_IDS={'automatic_transmission_oil','transmission_oil_unknown','transfer_case_oil','differential_oil_front','differential_oil_rear','engine_oil'}
PATTERNS={
 'transmission_oil_unknown':r'(?:manual|viteze|gearbox|transmis)',
 'automatic_transmission_oil':r'automat|\batf\b',
 'transfer_case_oil':r'transfer|distributie',
 'differential_oil_front':r'(?:diferent|differ|axle).*(?:front|fata)|(?:front|fata).*(?:diferent|differ|axle)',
 'differential_oil_rear':r'(?:diferent|differ|axle).*(?:rear|spate)|(?:rear|spate).*(?:diferent|differ|axle)'}

def compartments(raw,requested):
    out=[];sections=[]
    for k,v in raw.items():
        if k=='allLub' and isinstance(v,list):sections.extend(('allLub['+str(i)+']',entry) for i,entry in enumerate(v) if isinstance(entry,dict))
        elif isinstance(v,dict):sections.append((k,v))
    def label(k,v):
        fields=[k,str(v.get('label') or v.get('name') or ''),str(v.get('lubricant_id') or ''),str(v.get('lubricant_description') or '')]
        fields.extend(str(x.get('description') or '') for name in ('grades','capacities','types') for x in v.get(name) or [] if isinstance(x,dict))
        return text(' '.join(fields))
    for ident in sorted(set(requested)&FLUID_IDS):
        if ident=='engine_oil':
            matches=[('engOil',raw['engOil'])] if isinstance(raw.get('engOil'),dict) else []
        else:
            matches=[(k,v) for k,v in sections if k!='engOil' and re.search(PATTERNS[ident],label(k,v))]
        out.append(dict(intent=ident,status='source_options_require_selection' if len(matches)==1 else 'ambiguous_compartment' if matches else 'not_exposed',
            source='/car/capacitati-umplere',source_fields=[k for k,v in matches],options=[v for k,v in matches],
            source_notes_require_review=any(x.get('note') for k,v in matches for field in ('capacities','grades','types') for x in v.get(field) or [] if isinstance(x,dict)),
            automatic_product_selection=False,reason='Grade, approval, capacity, service-fill mode and pack UOM must agree for this compartment.'))
    return out
