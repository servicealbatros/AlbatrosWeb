"""Exclude older quotations from the sent-offer view without completing work or changing appointments."""
import asyncio
from contextlib import closing
from datetime import datetime,time
import json
import sqlite3

from mechanic_schedule_clock import local_time
from dsm_request_lifecycle import bindings,identity,vin,fingerprint

LOCK=asyncio.Lock()


def document_date(row):
    # Only the native document/list row is inspected, never part rows, pictures or import times.
    for field in ('record_insert__datetime','transaction_head__date','record_date','transaction_date','date'):
        value=row.get(field)
        if not isinstance(value,str) or not value.strip():continue
        value=value.strip();parsed=None
        try:parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        except ValueError:
            for fmt in ('%d-%m-%Y','%d.%m.%Y','%d/%m/%Y','%d-%m-%Y %H:%M','%d.%m.%Y %H:%M','%d/%m/%Y %H:%M','%d-%m-%Y %H:%M:%S','%d.%m.%Y %H:%M:%S'):
                try:parsed=datetime.strptime(value,fmt);break
                except ValueError:pass
        if parsed is None:continue
        parsed=local_time(parsed).replace(tzinfo=None)
        date_only=len(value)==10
        return dict(value=parsed.date().isoformat() if date_only else parsed.isoformat(),
                    precision='date' if date_only else 'datetime',field=field)
    return None


def earlier(offer,order):
    if not offer or not order:return False
    left=datetime.fromisoformat(offer['value']);right=datetime.fromisoformat(order['value'])
    if offer['precision']=='date':left=datetime.combine(left.date(),time.max)
    return left<right


def proof(binding,refs,details):
    root=(details.get(binding['document_id']) or {}).get('transaction') or {}
    if (str(root.get('transaction_head__id'))!=binding['document_id'] or str(root.get('transaction_head__type'))!='1'
        or root.get('transaction_head__code')!=binding['document_code'] or not identity(binding,root)):
        return None,'document_identity_not_confirmed'
    if root.get('transaction_head__status') in {'canceled','cancelled','lost_sale'}:return None,'quote_cancelled'
    indexed={str(r.get('transaction_id') or r.get('id') or ''):r for r in refs}
    quote_date=document_date(indexed.get(binding['document_id'],{}))
    if not quote_date:return None,'quote_date_unknown'
    matches=[]
    for ident,payload in details.items():
        h=payload.get('transaction') or {}
        if str(h.get('transaction_head__type'))!='2' or h.get('transaction_head__status') not in {'working','billed','completed','closed'}:continue
        car=str(root.get('car_id') or '')
        if not car.isdigit() or int(car)<=1 or str(h.get('car_id'))!=car:continue
        a,b=vin(root.get('car_body_series')),vin(h.get('car_body_series'))
        if a and b and a!=b:continue
        order_date=document_date(indexed.get(ident,{}))
        if not earlier(quote_date,order_date):continue
        direct=(str(h.get('parent_transaction_type'))=='1' and h.get('parent_transaction_code')==binding['document_code'])
        matches.append(dict(offer_id=binding['document_id'],offer_code=binding['document_code'],offer_date=quote_date,
            order_id=ident,order_code=h.get('transaction_head__code'),order_date=order_date,
            order_status=h.get('transaction_head__status'),basis='native_parent_and_chronology' if direct else 'same_native_vehicle_and_chronology'))
    if not matches:return None,'no_verified_later_order'
    return min(matches,key=lambda r:r['order_date']['value']),'verified'


def projections(db):
    with closing(sqlite3.connect(db)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='dsm_offer_queue_progress'").fetchone():return {}
        current={r['request_id']:r for r in bindings(conn)}
        return {r[0]:json.loads(r[2]) for r in conn.execute('SELECT request_id,binding_hash,proof_json FROM dsm_offer_queue_progress')
                if r[0] in current and r[1]==fingerprint(current[r[0]])}


def decorate(item,record,conversion=None,*,local_offer=False):
    if item.get('desktop_status')!='ofertat' or local_offer:return item
    detail=json.loads(record['payload_json']) if record else {}
    if str(detail.get('document_type'))=='2':
        item['desktop_status']='deviz_deschis' if item.get('dsm_has_open_order') else 'deviz_de_verificat'
    elif conversion:
        item['desktop_status']='oferta_anterioara_devizului'
        item['dsm_offer_queue_progress']=conversion
    return item


async def reconcile(db,*,apply=False,expected_plan_hash=None):
    from dsm_readonly import _search_transactions
    from dsm_billing_sync import _read_details
    async with LOCK:
        with closing(sqlite3.connect(db)) as conn:quotes=[r for r in bindings(conn) if r['document_type']=='1']
        verified=[];pending=[];cache={}
        for binding in quotes:
            registration=binding['request_registration']
            if not registration:
                pending.append(dict(request_id=binding['request_id'],offer_code=binding['document_code'],reason='vehicle_identity_missing'))
                continue
            if registration not in cache:
                refs=await _search_transactions(registration)
                ids={str(r.get('transaction_id') or '') for r in refs if str(r.get('transaction_type')) in {'1','2'}}
                if len(ids)>100 or any(not i.isdigit() for i in ids):raise ValueError('Istoric DSM incomplet sau ambiguu.')
                ids.add(binding['document_id'])
                cache[registration]=(refs,await _read_details(ids))
            refs,details=cache[registration]
            evidence,reason=proof(binding,refs,details)
            if evidence:verified.append((binding,evidence))
            else:pending.append(dict(request_id=binding['request_id'],offer_code=binding['document_code'],reason=reason,
                date_fields_seen=sorted({k for r in refs for k in r if 'date' in k.lower()})))
        plan_hash=fingerprint(verified)
        result=dict(ok=True,checked=len(quotes),verified=[dict(request_id=b['request_id'],**p) for b,p in verified],
                    pending=pending,plan_hash=plan_hash,applied=apply,changed_request_ids=[])
        if not apply:return result
        if expected_plan_hash is not None and expected_plan_hash!=plan_hash:raise ValueError('Datele DSM s-au schimbat. Reia verificarea.')
        with closing(sqlite3.connect(db,timeout=30)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('''CREATE TABLE IF NOT EXISTS dsm_offer_queue_progress(
                request_id INTEGER PRIMARY KEY,binding_hash TEXT NOT NULL,proof_json TEXT NOT NULL,verified_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
            current={r['request_id']:r for r in bindings(conn)}
            for binding,evidence in verified:
                ident=binding['request_id']
                if current.get(ident)!=binding:raise ValueError('Cererea s-a modificat în timpul verificării.')
                previous=conn.execute('SELECT proof_json FROM dsm_offer_queue_progress WHERE request_id=?',(ident,)).fetchone()
                if not previous or json.loads(previous[0])!=evidence:result['changed_request_ids'].append(ident)
                conn.execute('''INSERT INTO dsm_offer_queue_progress(request_id,binding_hash,proof_json) VALUES(?,?,?)
                    ON CONFLICT(request_id) DO UPDATE SET binding_hash=excluded.binding_hash,proof_json=excluded.proof_json,verified_at=CURRENT_TIMESTAMP''',
                    (ident,fingerprint(binding),json.dumps(evidence)))
            for row in pending:
                if row['reason'] not in {'quote_date_unknown'}:
                    conn.execute('DELETE FROM dsm_offer_queue_progress WHERE request_id=?',(row['request_id'],))
        return result
