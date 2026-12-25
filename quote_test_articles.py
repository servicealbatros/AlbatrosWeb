"""Observed native article fields. Stock/order quantities are never repair demand."""
import re

def key(value):return re.sub('[^A-Z0-9]','',str(value or '').upper())

def articles(payload,path):
    raw=(payload.get('result') or {}).get('articles') or {}
    rows=raw.values() if isinstance(raw,dict) else raw if isinstance(raw,list) else []
    out=[]
    for r in rows:
        if not isinstance(r,dict) or not r.get('anr') or not r.get('brand'):continue
        out.append(dict(code=str(r['anr']).strip(),brand=str(r['brand']).strip(),
            name=str(r.get('articleName') or r.get('genericName') or '')[:300],
            article_id=str(r.get('rID') or r.get('aid') or ''),source_path=path,
            source_fields={'code':'anr','brand':'brand','name':'articleName'},
            required_quantity=None,unit=None))
    return out

def enrich(product,rows):
    p=dict(product)
    matches=[r for r in rows if key(r['code'])==key(p.get('manufacturer_ref') or p.get('part_code'))
        and (key(r['brand'])==key(p.get('brand')) or key(p.get('brand'))=='OE' and key(r['brand']).startswith('OE'))]
    unique={(key(r['code']),key(r['brand'])) for r in matches}
    p['structured_identity_status']='verified' if len(unique)==1 else 'ambiguous' if matches else 'not_matched'
    if len(unique)==1:
        r=matches[-1];p.update(manufacturer_ref=r['code'],brand=r['brand'],native_article=r)
    if not p.get('quantity_source'):p['quantity_source']='unconfirmed_default'
    return p
