"""Archive request cards from exact native cancellation/closure evidence, without changing bookings."""
import asyncio
from contextlib import closing
from datetime import datetime,timezone
import hashlib
import json
import re
import sqlite3

from request_archive_policy import TERMINAL,archive,status

LOCK=asyncio.Lock()
CANCELLED={'canceled','cancelled','lost_sale'}
CLOSED={'billed','completed','closed'}


def vin(value):
    value=str(value or '').strip().upper()
    return value if re.fullmatch('[A-HJ-NPR-Z0-9]{17}',value) else ''


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def bindings(conn,request_id=None):
    conn.row_factory=sqlite3.Row
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'service_requests' not in tables:return []
    hidden='AND r.id NOT IN (SELECT request_id FROM request_archive)' if 'request_archive' in tables else ''
    requests={r['id']:dict(r) for r in conn.execute(f'SELECT r.* FROM service_requests r WHERE 1=1 {hidden}')
              if status(r['status']) not in TERMINAL and (request_id is None or r['id']==request_id)}
    found={}
    for table,column in (('dsm_accepted_offer_links','transaction_id'),('dsm_booking_approvals','offer_id')):
        if table not in tables:continue
        for link in conn.execute(f'SELECT request_id,{column} AS document_id,payload_json FROM {table}'):
            row=requests.get(link['request_id'])
            if not row:continue
            data=json.loads(link['payload_json']);ident=str(link['document_id'])
            code=str(data.get('document_code') or data.get('offer_code') or '')
            if not code and table=='dsm_accepted_offer_links':
                code=conn.execute('SELECT document_code FROM dsm_accepted_offer_links WHERE request_id=?',(row['id'],)).fetchone()[0]
            kind=str(data.get('document_type') or ('2' if code.startswith('PHDEV-') else '1'))
            if not ident.isdigit() or kind not in {'1','2'} or not code:continue
            binding=dict(request_id=row['id'],document_id=ident,document_code=code,document_type=kind,
                request_case=row.get('session_id'),request_operations=row.get('symptom'),
                request_status=row['status'],vin=vin(row.get('vin')),stored_vin=vin(data.get('vin')),
                car_id=str(data.get('dsm_car_id') or data.get('car_id') or ''),
                order_ids=sorted({str(i) for i in data.get('order_ids',[]) if str(i).isdigit()}))
            found.setdefault(row['id'],[]).append(binding)
    result=[]
    for values in found.values():
        if len({(r['document_id'],r['document_code'],r['document_type']) for r in values})!=1:continue
        item=values[0]
        if any(len({r[key] for r in values if r[key]})>1 for key in ('vin','stored_vin','car_id')):continue
        for key in ('vin','stored_vin','car_id'):
            item[key]=next((r[key] for r in values if r[key]),'')
        item['order_ids']=sorted({i for r in values for i in r['order_ids']})
        result.append(item)
    return result


def identity(binding,head):
    expected=binding['vin'] or binding['stored_vin'];native=vin(head.get('car_body_series'))
    if binding['vin'] and binding['stored_vin'] and binding['vin']!=binding['stored_vin']:return ''
    if expected and native and expected!=native:return ''
    if expected and native==expected:return 'exact_document_and_vin'
    car=binding['car_id']
    if car.isdigit() and int(car)>1 and car==str(head.get('car_id')):return 'exact_document_and_native_car_id'
    return ''


def terminal_evidence(binding,details):
    root=details.get(binding['document_id']) or {};head=root.get('transaction') or {}
    if (str(head.get('transaction_head__id'))!=binding['document_id'] or
        str(head.get('transaction_head__type'))!=binding['document_type'] or
        head.get('transaction_head__code')!=binding['document_code']):return None
    basis=identity(binding,head)
    if not basis:return None
    native_status=str(head.get('transaction_head__status') or '')
    proof=dict(document_id=binding['document_id'],document_code=binding['document_code'],
               document_type=binding['document_type'],document_status=native_status,identity_basis=basis,orders=[])
    if native_status in CANCELLED:return dict(proof,status='anulat')
    if binding['document_type']=='2':
        return dict(proof,status='rezolvat') if native_status in CLOSED else None
    orders={str(c.get('transaction_id') or '') for c in root.get('transaction_head_childs') or []
            if str(c.get('transaction_head__type'))=='2'} | set(binding['order_ids'])
    if not orders:return None  # A completed quote alone does not prove completed work.
    for ident in sorted(orders):
        order=(details.get(ident) or {}).get('transaction') or {}
        forward=any(str(c.get('transaction_id'))==ident and str(c.get('transaction_head__type'))=='2'
                    for c in root.get('transaction_head_childs') or [])
        reverse=str(order.get('parent_transaction_type'))=='1' and order.get('parent_transaction_code')==binding['document_code']
        state=str(order.get('transaction_head__status') or '')
        if (str(order.get('transaction_head__id'))!=ident or str(order.get('transaction_head__type'))!='2'
            or not (forward or reverse) or not identity(binding,order) or state not in CANCELLED|CLOSED):return None
        proof['orders'].append(dict(document_id=ident,document_code=order.get('transaction_head__code'),document_status=state))
    return dict(proof,status='rezolvat' if any(r['document_status'] in CLOSED for r in proof['orders']) else 'anulat')


def apply_proof(conn,binding,proof):
    current=next(iter(bindings(conn,binding['request_id'])),None)
    if current!=binding:return False
    conn.execute('''CREATE TABLE IF NOT EXISTS dsm_request_lifecycle_reconciliations(
        request_id INTEGER PRIMARY KEY,payload_json TEXT NOT NULL,verified_at TEXT NOT NULL)''')
    conn.execute('UPDATE service_requests SET status=? WHERE id=? AND status=?',
                 (proof['status'],binding['request_id'],binding['request_status']))
    conn.execute('INSERT OR REPLACE INTO dsm_request_lifecycle_reconciliations VALUES(?,?,?)',
                 (binding['request_id'],json.dumps(proof),datetime.now(timezone.utc).isoformat()))
    archive(conn,[binding['request_id']])
    return True


def apply_native_snapshot(db,snapshot):
    evidence={key:payload for row in snapshot for key,payload in (row.get('lifecycle_evidence') or {}).items()}
    changed=[]
    if not evidence:return dict(changed_request_ids=[])
    with closing(sqlite3.connect(db,timeout=30)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        for binding in bindings(conn):
            proof=terminal_evidence(binding,evidence)
            if proof and apply_proof(conn,binding,proof):changed.append(binding['request_id'])
    return dict(changed_request_ids=changed)


async def reconcile(db,*,apply=False,expected_plan_hash=None):
    from dsm_billing_sync import _read_details
    async with LOCK:
        with closing(sqlite3.connect(db)) as conn:linked=bindings(conn)
        ids={r['document_id'] for r in linked}
        details=await _read_details(ids) if ids else {}
        orders={str(c.get('transaction_id') or '') for p in details.values() for c in p.get('transaction_head_childs') or []
                if str(c.get('transaction_head__type'))=='2'} | {i for r in linked for i in r['order_ids']}
        if any(not ident.isdigit() for ident in orders):raise ValueError('Legături DSM incomplete.')
        missing=orders-details.keys()
        if missing:details.update(await _read_details(missing))
        proofs=[(r,terminal_evidence(r,details)) for r in linked]
        verified=[dict(request_id=r['request_id'],**p) for r,p in proofs if p]
        plan_hash=fingerprint([(r,p) for r,p in proofs if p])
        result=dict(ok=True,checked=len(linked),verified=verified,
            pending=[dict(request_id=r['request_id'],reason='no_exact_terminal_evidence') for r,p in proofs if not p],
            plan_hash=plan_hash,applied=apply,changed_request_ids=[],cancelled_request_ids=[],resolved_request_ids=[])
        if not apply:return result
        if expected_plan_hash is not None and expected_plan_hash!=plan_hash:
            raise ValueError('Starea documentelor DSM s-a schimbat; reia verificarea.')
        with closing(sqlite3.connect(db,timeout=30)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            for binding,proof in proofs:
                if proof and not apply_proof(conn,binding,proof):
                    raise ValueError('Cererea locală s-a modificat; corecția a fost oprită.')
                if proof:
                    ident=binding['request_id'];result['changed_request_ids'].append(ident)
                    result['cancelled_request_ids' if proof['status']=='anulat' else 'resolved_request_ids'].append(ident)
        return result
