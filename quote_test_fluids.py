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
    out=[]
    for ident in sorted(set(requested)&FLUID_IDS):
        if ident=='engine_oil':
            matches=[('engOil',raw['engOil'])] if isinstance(raw.get('engOil'),dict) else []
        else:
            matches=[(k,v) for k,v in raw.items() if isinstance(v,(dict,list)) and re.search(PATTERNS[ident],text(k+' '+str(v.get('label') or v.get('name') or '') if isinstance(v,dict) else k))]
        out.append(dict(intent=ident,status='source_options_require_selection' if len(matches)==1 else 'ambiguous_compartment' if matches else 'not_exposed',
            source='/car/capacitati-umplere',source_fields=[k for k,v in matches],options=[v for k,v in matches],
            automatic_product_selection=False,reason='Grade, approval, capacity, service-fill mode and pack UOM must agree for this compartment.'))
    return out
