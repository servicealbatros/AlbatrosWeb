"""Exclude older quotations from the sent-offer view without completing work or changing appointments."""
import asyncio
from contextlib import closing
from datetime import datetime,time,timedelta,timezone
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


def queue_dates(db):
    with closing(sqlite3.connect(db)) as conn:
        tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        current={r['request_id']:r for r in bindings(conn)}
        native={r[0]:json.loads(r[2]) for r in conn.execute('SELECT request_id,binding_hash,date_json FROM dsm_offer_queue_dates')
                if r[0] in current and r[1]==fingerprint(current[r[0]])} if 'dsm_offer_queue_dates' in tables else {}
        sent=dict(conn.execute('SELECT request_id,sent_at FROM request_offer_sends')) if 'request_offer_sends' in tables else {}
        return native,sent,current


def remember_sent(db,request_id,now=None):
    # Called only after the send API succeeds; drafts and status changes never count as sends.
    stamp=local_time(now or datetime.now(timezone.utc)).isoformat()
    with closing(sqlite3.connect(db)) as conn,conn:
        conn.execute('CREATE TABLE IF NOT EXISTS request_offer_sends(request_id INTEGER PRIMARY KEY,sent_at TEXT NOT NULL)')
        conn.execute('INSERT INTO request_offer_sends VALUES(?,?) ON CONFLICT(request_id) DO UPDATE SET sent_at=excluded.sent_at',
                     (request_id,stamp))


def membership(item,record=None,conversion=None,quote_date=None,sent_at=None,now=None,binding=None):
    """Independent work and offer views. Hiding an offer never completes the work."""
    from request_archive_policy import TERMINAL,status
    now=local_time(now or datetime.now(timezone.utc))
    detail=json.loads(record['payload_json']) if record else {}
    source=str(item.get('source') or 'whatsapp').lower()
    local=source in {'dashboard','manual'} or source.startswith('whatsapp')
    terminal=status(item.get('status')) in TERMINAL or status(item.get('desktop_status')) in TERMINAL
    is_order=str(detail.get('document_type') or (binding or {}).get('document_type'))=='2'
    open_order=bool(item.get('dsm_has_open_order') or (is_order and (not record or record.get('eligibility') in {'accepted','offered'}))
                    or source=='dsm_open_order_readonly')
    converted=bool(conversion or detail.get('order_ids') or (binding or {}).get('order_ids') or is_order)
    signature=str(record.get('signature_state') or '') if record else ''
    native_sent=bool(record and str(detail.get('document_type'))=='1'
                     and signature in {'sent','delivered','pending_signature','signed','complete','completed'}
                     and record.get('eligibility') in {'accepted','offered'})
    accepted=status(item.get('desktop_status'))=='acceptat' and (not record or signature in {'signed','complete','completed'})
    stamp=({'value':sent_at,'precision':'datetime','field':'sent_at'} if sent_at else quote_date)
    age='unknown';expiry=''
    if stamp:
        try:
            parsed=local_time(datetime.fromisoformat(stamp['value'].replace('Z','+00:00')))
            if parsed<=now:
                end=parsed+timedelta(days=10);expiry=end.isoformat()
                expired=now.date()>end.date() if stamp.get('precision')=='date' else now>end
                age='expired' if expired else 'valid'
        except (ValueError,TypeError,KeyError):pass
    eligible=bool(not terminal and not converted and age=='valid' and (native_sent or sent_at)
                  and status(item.get('desktop_status')) in {'ofertat','acceptat'})
    item.update(dashboard_visible=bool(not terminal and (local or open_order)),
                offer_queue_visible=eligible,offer_queue_accepted=bool(eligible and accepted),
                offer_queue_age=age,offer_queue_expires_at=expiry,
                offer_queue_date=stamp['value'] if stamp else '',
                offer_queue_exclusion=('closed' if terminal else 'converted' if converted else
                    'expired' if age=='expired' else 'date_unknown' if age=='unknown' else
                    'not_sent' if not (native_sent or sent_at) else ''))
    return item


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
        verified=[];pending=[];cache={};dates=[]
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
            root=(details.get(binding['document_id']) or {}).get('transaction') or {}
            native_date=next((document_date(r) for r in refs if str(r.get('transaction_id') or r.get('id'))==binding['document_id']),None)
            if (native_date and str(root.get('transaction_head__id'))==binding['document_id']
                and str(root.get('transaction_head__type'))=='1' and root.get('transaction_head__code')==binding['document_code']
                and identity(binding,root)):
                dates.append((binding,native_date))
            evidence,reason=proof(binding,refs,details)
            if evidence:verified.append((binding,evidence))
            else:pending.append(dict(request_id=binding['request_id'],offer_code=binding['document_code'],reason=reason,
                date_fields_seen=sorted({k for r in refs for k in r if 'date' in k.lower()})))
        plan_hash=fingerprint(dict(verified=verified,dates=dates))
        result=dict(ok=True,checked=len(quotes),verified=[dict(request_id=b['request_id'],**p) for b,p in verified],
                    pending=pending,dated=len(dates),plan_hash=plan_hash,applied=apply,changed_request_ids=[])
        if not apply:return result
        if expected_plan_hash is not None and expected_plan_hash!=plan_hash:raise ValueError('Datele DSM s-au schimbat. Reia verificarea.')
        with closing(sqlite3.connect(db,timeout=30)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('''CREATE TABLE IF NOT EXISTS dsm_offer_queue_progress(
                request_id INTEGER PRIMARY KEY,binding_hash TEXT NOT NULL,proof_json TEXT NOT NULL,verified_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
            current={r['request_id']:r for r in bindings(conn)}
            conn.execute('''CREATE TABLE IF NOT EXISTS dsm_offer_queue_dates(
                request_id INTEGER PRIMARY KEY,binding_hash TEXT NOT NULL,date_json TEXT NOT NULL)''')
            for binding,native_date in dates:
                if current.get(binding['request_id'])!=binding:raise ValueError('Cererea s-a modificat în timpul verificării.')
                conn.execute('INSERT INTO dsm_offer_queue_dates VALUES(?,?,?) ON CONFLICT(request_id) DO UPDATE SET binding_hash=excluded.binding_hash,date_json=excluded.date_json',
                             (binding['request_id'],fingerprint(binding),json.dumps(native_date)))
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
