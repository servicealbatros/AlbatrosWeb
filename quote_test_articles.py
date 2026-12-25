"""Observed native article fields. Stock/order quantities are never repair demand."""
import re

def key(value):return re.sub('[^A-Z0-9]','',str(value or '').upper())

def articles(payload,path,query=None):
    query=query if isinstance(query,dict) else {}
    raw=(payload.get('result') or {}).get('articles') or {}
    rows=raw.items() if isinstance(raw,dict) else enumerate(raw) if isinstance(raw,list) else []
    filters=(payload.get('result') or {}).get('filters') or {}
    out=[]
    for source_id,r in rows:
        if not isinstance(r,dict) or not r.get('anr') or not r.get('brand'):continue
        criteria=filters.get(str(r.get('rID') or '')) or filters.get(str(source_id)) or [] if isinstance(filters,dict) else []
        out.append(dict(code=str(r['anr']).strip(),brand=str(r['brand']).strip(),
            name=str(r.get('genericName') or r.get('articleName') or '')[:300],
            article_title=str(r.get('articleName') or '')[:300],
            article_id=str(r.get('rID') or r.get('aid') or ''),source_path=path,
            source_fields={'code':'anr','brand':'brand','name':'genericName' if r.get('genericName') else 'articleName','title':'articleName'},
            source_type_id=str(query.get('typeID') or ''),source_generic_article_id=str(query.get('gID') or ''),
            application_criteria=[{k:str(v)[:300] for k,v in c.items() if k in {'f','i','l'}} for c in criteria if isinstance(c,dict)] if isinstance(criteria,list) else [],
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
