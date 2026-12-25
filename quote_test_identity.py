"""Allowlisted native vehicle facts; never a projection of historical repairs."""
import re

def split_vehicle_label(label):
    value=' '.join(str(label or '').split())
    match=re.match(r'^(LAND ROVER|ALFA ROMEO|ASTON MARTIN|GREAT WALL|MERCEDES[ -]BENZ|[A-Z0-9-]+)(?:\s+(.*))?$',value,re.I)
    return (match[1].upper(),match[2] or '') if match else ('',value)

def diagnostics(payload):
    return dict(blocker=payload.get('identity_blocker'),status=payload.get('status'),
        vehicle={k:v for k,v in (payload.get('vehicle') or {}).items() if k in {'make','model','year','engine_or_variant','power_kw','drivetrain','identity_fields_from_dsm'}},
        candidate_count=len(payload.get('identity_candidates') or []),
        candidates=[{k:v for k,v in r.items() if k in {'typeIdField','typeNameField','typeDetailsField'}} for r in payload.get('identity_candidates') or []])

def technical_identity(value):
    value=value if isinstance(value,dict) else {}
    out={}
    # Native DSM source must be explicit, not inferred from invoice text.
    if value.get('source')!='DSM /special/car/get_car':return out
    out['source']=value['source']
    for key in ('engine_or_variant','gearbox','fuel'):
        if isinstance(value.get(key),str):out[key]=value[key].strip()[:100]
    for key,lo,hi in [('year',1950,2100),('displacement_cc',100,20000),('power_kw',1,2000)]:
        raw=value.get(key)
        try:n=float(raw)
        except (ValueError,TypeError):continue
        if lo<=n<=hi and n.is_integer():
            if key=='power_kw' and value.get('power_unit')!='kW':continue
            out[key]=int(n)
    if 'power_kw' in out:out['power_unit']='kW'
    out['source_fields']={k:str(v)[:80] for k,v in (value.get('source_fields') or {}).items()
        if k in out and re.fullmatch(r'car_[a-z_]+',str(v))}
    return out

def hints(data):
    label=' '.join(str(data.get('vehicle') or '').split());make,model=split_vehicle_label(label)
    native=technical_identity(data.get('technical_identity'))
    result=dict(vin=data['vin'],vehicle=label,make=make,model=model,**{
        k:v for k,v in native.items() if k in {'year','engine_or_variant','power_kw','displacement_cc','gearbox','fuel'}})
    if re.search(r'[,/;|]',str(result.get('engine_or_variant') or '')):
        result['dsm_engine_candidates']=result.pop('engine_or_variant')
    return result
