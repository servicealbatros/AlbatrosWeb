"""Read exact DSM reference documents for a laboratory case. No DSM mutations."""
import json
import re


def document(payload,vin,expected_id):
    h=payload.get('transaction') or {}
    if str(h.get('transaction_head__id'))!=str(expected_id) or h.get('car_body_series')!=vin:
        raise ValueError('Documentul DSM nu corespunde cazului de test.')
    rows=payload.get('transaction_rows') or []
    output=dict(id=str(expected_id),code=str(h.get('transaction_head__code') or ''),vin=vin,
        collection='transaction',source='DSM · citire directă',verified=True,scope_confirmed=False,
        date=str(h.get('transaction_head__date') or ''),parts=[],labors=[])
    for r in rows:
        kind=r.get('transaction_row__type')
        if kind not in {'P','W'}:continue
        output['parts' if kind=='P' else 'labors'].append(dict(
            code=r.get('transaction_row__code') or '',manufacturer=r.get('transaction_row__manufacturer') or '',
            name=r.get('transaction_row__name') or '',quantity=r.get('transaction_row__qty__line'),
            unit=r.get('transaction_row__stock__id__uom') or ''))
    return output


async def read_advisor(data):
    from dsm_open_orders_readonly import _evaluate
    from dsm_readonly import _search_transactions
    ident=str(data.get('work_order_id') or '')
    if not ident.isdigit():raise ValueError('Completează ID-ul devizului DSM pentru această citire.')
    async def read(ident):
        expression='''(async()=>{
          const r=await fetch('/special/transaction/get_transaction/'+__ID__,{credentials:'same-origin',signal:AbortSignal.timeout(15000)});
          if(!r.ok||r.url.includes('/login'))throw Error('DSM authentication required');
          const p=await r.json();return JSON.stringify({transaction:p.transaction,transaction_rows:p.transaction_rows});
        })()'''.replace('__ID__',json.dumps(ident))
        return await _evaluate(expression)
    root=await read(ident);doc=document(root,data['vin'],ident);h=root['transaction']
    if data.get('work_order_code') and data['work_order_code']!=doc['code']:
        raise ValueError('Codul documentului DSM nu corespunde devizului selectat pentru test.')
    kind=str(h.get('transaction_head__type'))
    if kind=='1':return doc
    if kind!='2' or str(h.get('parent_transaction_type'))!='1' or not h.get('parent_transaction_code'):
        raise ValueError('Oferta inițială nu este legată explicit de acest deviz. Adaugă documentul de referință verificat.')
    registration=str(h.get('car_auto_number') or data['registration'])
    rows=await _search_transactions(registration)
    matches={str(r.get('transaction_id')) for r in rows
        if str(r.get('transaction_type'))=='1'
        and (r.get('transaction_head__code') or r.get('code'))==h['parent_transaction_code']
        and str(r.get('transaction_id') or '').isdigit()}
    if len(matches)!=1:raise ValueError('Oferta inițială nu poate fi identificată univoc în DSM.')
    parent=next(iter(matches));payload=await read(parent);advisor=document(payload,data['vin'],parent)
    if str(payload['transaction'].get('transaction_head__type'))!='1' or advisor['code']!=h['parent_transaction_code']:
        raise ValueError('Legătura ofertă–deviz nu este confirmată.')
    return advisor
