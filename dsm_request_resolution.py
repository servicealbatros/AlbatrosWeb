"""Explicit advisor association of an intake with an existing closed DSM document.

DSM is read-only. Only the selected local request is linked and archived;
neither matching a plate alone nor an advance invoice closes a request.
"""
from datetime import datetime, timezone
import json
import re

from dsm_accepted_offers import connection
from dsm_offer_queue import document_date
from dsm_request_lifecycle import LOCK, CLOSED, CANCELLED, bindings, fingerprint, terminal_evidence, apply_proof, vin
from mechanic_schedule_clock import local_time
from request_archive_policy import TERMINAL, status


def _request(conn, ident):
    import sqlite3
    conn.row_factory = sqlite3.Row
    row = conn.execute('SELECT * FROM service_requests WHERE id=?', (ident,)).fetchone()
    if not row:
        raise ValueError('Cererea nu există.')
    return dict(row)


async def read_order(ident):
    from dsm_open_orders_readonly import _evaluate
    return await _evaluate('''(async()=>{
      const id=__ID__;
      const r=await fetch('/special/transaction/get_transaction/'+id,{credentials:'same-origin',signal:AbortSignal.timeout(12000)});
      if(!r.ok||r.url.includes('/login'))throw Error('Citire DSM indisponibila');
      const p=await r.json();if(String(p.transaction?.transaction_head__id)!==id)throw Error('ID DSM neconcordant');
      return JSON.stringify({transaction:p.transaction,transaction_head_childs:p.transaction_head_childs,
        labors:(p.transaction_rows||[]).filter(r=>r.transaction_row__type==='W').map(r=>String(r.transaction_row__name||''))});
    })()'''.replace('__ID__', json.dumps(ident)))


def _date(ref):
    result = document_date(ref)
    # Native record_date is a business date, often padded with 00:00:00.
    if result and result['field'] == 'record_date':
        result = {**result, 'value': result['value'][:10], 'precision': 'date'}
    return result


def plan(row, ident, refs, payload):
    h = payload.get('transaction') or {}
    kind = str(h.get('transaction_head__type'))
    plate = lambda value: re.sub('[^A-Z0-9]', '', str(value or '').upper())
    code_pattern = r'PHDEV-\d+' if kind == '2' else r'OFERTA-\d+'
    if (str(h.get('transaction_head__id')) != ident or kind not in {'1', '2'}
            or not re.fullmatch(code_pattern, str(h.get('transaction_head__code') or ''))):
        raise ValueError('Documentul selectat nu este devizul DSM cerut.')
    expected = vin(row.get('vin'))
    if (not expected or vin(h.get('car_body_series')) != expected
            or not plate(row.get('registration')) or plate(h.get('car_auto_number')) != plate(row['registration'])):
        raise ValueError('Identitatea mașinii din deviz nu corespunde cererii.')
    car = str(h.get('car_id') or '')
    if not car.isdigit() or int(car) <= 1:
        raise ValueError('Identitatea internă DSM nu este confirmată.')
    state = h.get('transaction_head__status')
    if not (kind == '2' and state in CLOSED or kind == '1' and state in CANCELLED):
        raise ValueError('Devizul nu este închis sau facturat. O factură de avans nu închide lucrarea.')
    indexed = {str(r.get('transaction_id') or r.get('id') or ''): r for r in refs}
    ref = indexed.get(ident) or {}
    if str(ref.get('transaction_type')) != kind:
        raise ValueError('Devizul nu apare în istoricul actual al mașinii.')
    invoices = []
    for child in payload.get('transaction_head_childs') or []:
        child_id = str(child.get('transaction_id') or '')
        native = indexed.get(child_id) or {}
        if (str(child.get('transaction_head__type')) in {'4', '5', '6', '10'}
                and str(child.get('transaction_status')) not in {'4', 'canceled', 'cancelled'}
                and child_id.isdigit() and native
                and str(native.get('transaction_type')) == str(child.get('transaction_head__type'))):
            invoices.append(dict(document_id=child_id, document_date=_date(native)))
    stamp = _date(ref)
    try:
        created = datetime.fromisoformat(str(row['created_at']).replace('Z', '+00:00'))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)  # SQLite CURRENT_TIMESTAMP
        dated = [d for d in [stamp, *(i['document_date'] for i in invoices)] if d]
        chronological = any((local_time(created).date() <= datetime.fromisoformat(d['value']).date())
                            if d['precision'] == 'date' else
                            created <= local_time(datetime.fromisoformat(d['value'])) for d in dated)
    except (ValueError, KeyError, TypeError):
        chronological = False
    if not chronological:
        raise ValueError('Nu există o dată de deviz sau factură ulterioară înregistrării cererii.')
    return dict(request_id=row['id'], request_created_at=row['created_at'], request_operations=row.get('symptom'),
                document_id=ident, document_code=h['transaction_head__code'], document_status=h['transaction_head__status'],
                document_type=kind, resolved_status='anulat' if kind == '1' else 'rezolvat',
                document_date=stamp, parent_offer_code=h.get('parent_transaction_code'),
                description=h.get('transaction_head__description') or '', labors=payload.get('labors') or [],
                invoices=invoices, identity_verified=True, requires_same_work_confirmation=True)


async def reconcile(db, request_id, document_id, *, apply=False, expected_plan_hash=None, confirm_same_work=False):
    from dsm_readonly import _search_transactions, normalize_registration
    ident = str(document_id)
    if not re.fullmatch(r'[1-9]\d{0,11}', ident):
        raise ValueError('ID de deviz invalid.')
    if apply and (not expected_plan_hash or not confirm_same_work):
        raise ValueError('Verifică previzualizarea și confirmă că devizul acoperă această lucrare.')
    async with LOCK:
        with connection(db) as conn:
            row = _request(conn, request_id)
            current = bindings(conn, request_id)
            if status(row['status']) in TERMINAL:
                raise ValueError('Cererea este deja închisă sau programată; nu este modificată.')
            if current and any(r['document_id'] != ident for r in current):
                raise ValueError('Cererea are deja alt document DSM asociat.')
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'request_archive' in tables and conn.execute('SELECT 1 FROM request_archive WHERE request_id=?', (request_id,)).fetchone():
                raise ValueError('Cererea este arhivată; nu este modificată.')
        refs = await _search_transactions(normalize_registration(row['registration']))
        payload = await read_order(ident)
        proposal = plan(row, ident, refs, payload)
        native_identity = {key: payload['transaction'].get(key) for key in (
            'transaction_head__id', 'transaction_head__type', 'transaction_head__code', 'transaction_head__status',
            'car_id', 'car_body_series', 'car_auto_number', 'parent_transaction_type', 'parent_transaction_code')}
        digest = fingerprint(dict(request=row, proposal=proposal, native_identity=native_identity))
        result = dict(ok=True, **proposal, plan_hash=digest, applied=False, changed_request_ids=[])
        if not apply:
            return result
        if digest != expected_plan_hash:
            raise ValueError('Datele cererii sau ale devizului s-au schimbat. Reia previzualizarea.')
        with connection(db) as conn:
            conn.execute('BEGIN IMMEDIATE')
            if _request(conn, request_id) != row or bindings(conn, request_id) != current:
                raise ValueError('Cererea s-a schimbat în timpul verificării.')
            conn.execute('''CREATE TABLE IF NOT EXISTS dsm_request_document_links(
                request_id INTEGER PRIMARY KEY,document_id TEXT NOT NULL,payload_json TEXT NOT NULL,verified_at TEXT NOT NULL)''')
            basis = ('advisor_verified_request_and_native_work_order' if proposal['document_type'] == '2'
                     else 'advisor_verified_request_and_cancelled_quote')
            link = dict(document_code=proposal['document_code'], document_type=proposal['document_type'], vin=vin(row['vin']),
                        dsm_car_id=str(payload['transaction']['car_id']), binding_basis=basis)
            conn.execute('INSERT OR REPLACE INTO dsm_request_document_links VALUES(?,?,?,?)',
                         (request_id, ident, json.dumps(link), datetime.now(timezone.utc).isoformat()))
            binding = next(iter(bindings(conn, request_id)), None)
            evidence = terminal_evidence(binding, {ident: payload}) if binding else None
            if not evidence:
                raise ValueError('Nu există o dovadă exactă de închidere; corecția a fost oprită.')
            evidence['advisor_association'] = proposal
            if not apply_proof(conn, binding, evidence):
                raise ValueError('Legătura cererii s-a schimbat; corecția a fost oprită.')
        result.update(applied=True, changed_request_ids=[request_id], status=proposal['resolved_status'])
        return result
