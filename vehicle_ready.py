"""Advisor-confirmed collection messages; never run by a background sender."""
import sqlite3
import hashlib
import json
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


@contextmanager
def connection(db):
    conn = sqlite3.connect(db)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS vehicle_ready_inspections (
        appointment_id INTEGER PRIMARY KEY, actor TEXT NOT NULL, engineer_name TEXT NOT NULL,
        verified INTEGER NOT NULL, fingerprint TEXT NOT NULL, verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS vehicle_ready_messages (
        appointment_id INTEGER PRIMARY KEY, actor TEXT NOT NULL, verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        message TEXT NOT NULL, status TEXT NOT NULL, meta_id TEXT, delivery_status TEXT)''')
    if 'recipient_phone' not in {r[1] for r in conn.execute('PRAGMA table_info(vehicle_ready_messages)')}:
        conn.execute('ALTER TABLE vehicle_ready_messages ADD COLUMN recipient_phone TEXT')


def fingerprint(row):
    values = {k: row[k] for k in ('registration','vehicle','job_number','operations','completion_note','status','start_at','end_at','phone')}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def inspected(row):
    return bool(row['inspection_verified'] and row['inspection_fingerprint'] == fingerprint(row))


def today_window(now=None):
    local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo('Europe/Bucharest'))
    start = datetime.combine(local.date(), time.min, tzinfo=local.tzinfo)
    end = datetime.combine(local.date()+timedelta(days=1), time.min, tzinfo=local.tzinfo)
    return (local.date().isoformat(), start.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
            end.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))


def candidates(conn):
    today, start, end = today_window()
    return conn.execute('''SELECT a.*,m.status AS notification_status,m.delivery_status,m.recipient_phone,
        i.verified AS inspection_verified,i.fingerprint AS inspection_fingerprint,
        i.engineer_name,i.verified_at AS inspection_at
        FROM scheduler_appointments a LEFT JOIN vehicle_ready_messages m ON m.appointment_id=a.id
        LEFT JOIN vehicle_ready_inspections i ON i.appointment_id=a.id
        LEFT JOIN (SELECT appointment_id,MAX(datetime(created_at)) AS completed_at,COUNT(*) AS events
                   FROM scheduler_mechanic_messages WHERE action='completed' GROUP BY appointment_id) f
                   ON f.appointment_id=a.id
        WHERE a.status='finalizat' AND COALESCE(a.source,'')!='yard_capacity_exercise'
        AND ((f.completed_at>=? AND f.completed_at<?)
             OR (f.events IS NULL AND TRIM(COALESCE(a.completion_note,''))!='' AND date(a.end_at)=?))
        ORDER BY a.end_at DESC,a.id DESC LIMIT 100''', (start,end,today)).fetchall()


def listing(db):
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        return [dict(id=r['id'], registration=r['registration'], vehicle=r['vehicle'],
            job_number=r['job_number'], phone=r['recipient_phone'] or r['phone'], updated_at=r['updated_at'],
            notification_status=r['notification_status'], delivery_status=r['delivery_status'],
            inspected=inspected(r), engineer_name=r['engineer_name'],
            inspection_at=(r['inspection_at'].replace(' ', 'T')+'Z') if r['inspection_at'] else None,
            message=f"Bună ziua! Mașina dumneavoastră cu numărul de înmatriculare {r['registration'] or ''} este pregătită pentru ridicare. Vă așteptăm la Service Albatros.")
            for r in candidates(conn)]


def verify(db, ident, data, actor):
    if type(data.get('verified')) is not bool:
        raise ValueError('Confirmă explicit verificarea inginerului.')
    name = str(data.get('engineer_name') or '').strip()
    if not name or len(name) > 120:
        raise ValueError('Completează numele inginerului de service.')
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        row = next((r for r in candidates(conn) if r['id'] == ident), None)
        if not row or row['updated_at'] != data.get('updated_at'):
            raise ValueError('Starea mașinii s-a schimbat. Reîncarcă lista.')
        if row['notification_status']:
            raise ValueError('Mesajul este deja procesat; verificarea nu mai poate fi schimbată aici.')
        conn.execute('''INSERT INTO vehicle_ready_inspections(appointment_id,actor,engineer_name,verified,fingerprint)
            VALUES(?,?,?,?,?) ON CONFLICT(appointment_id) DO UPDATE SET actor=excluded.actor,
            engineer_name=excluded.engineer_name,verified=excluded.verified,fingerprint=excluded.fingerprint,
            verified_at=CURRENT_TIMESTAMP''', (ident,actor,name,int(data['verified']),fingerprint(row)))
    return {'ok': True, 'inspected': data['verified']}


async def send(db, ident, data, actor, sender, normalize_phone):
    if data.get('vehicle_checked') is not True:
        raise ValueError('Confirmă că mașina a fost verificată înainte de trimitere.')
    message = str(data.get('message') or '').strip()
    if not message or len(message) > 4000:
        raise ValueError('Completează mesajul către client (maximum 4000 de caractere).')
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        row = next((r for r in candidates(conn) if r['id'] == ident), None)
        if not row or row['updated_at'] != data.get('updated_at'):
            raise ValueError('Starea mașinii s-a schimbat. Reîncarcă lista și verifică din nou.')
        if row['notification_status']:
            raise ValueError('Mesajul este deja procesat. Verifică starea înainte de o nouă trimitere.')
        if not inspected(row):
            raise ValueError('Mașina nu este verificată de inginerul de service. Mesajul nu poate fi trimis.')
        phone = normalize_phone(str(data.get('phone') or row['phone'] or ''))
        conn.execute('INSERT INTO vehicle_ready_messages(appointment_id,actor,message,status,recipient_phone) VALUES (?,?,?,?,?)',
                     (ident, actor, message, 'sending', phone))
        name = row['customer_name'] or 'client'
    try:
        result = await sender(phone, message, kind='vehicle_ready', subject='mașina este gata de ridicare', recipient_name=name)
        meta_id = str(((result.get('messages') or [{}])[0]).get('id') or '')
        if not meta_id:
            raise RuntimeError('Trimiterea nu a fost confirmată de WhatsApp.')
    except Exception:
        with connection(db) as conn:
            conn.execute("UPDATE vehicle_ready_messages SET status='needs_review' WHERE appointment_id=?", (ident,))
        raise
    delivery = result.get('delivery_status') or 'accepted_by_meta'
    with connection(db) as conn:
        conn.execute("UPDATE vehicle_ready_messages SET status='sent',meta_id=?,delivery_status=? WHERE appointment_id=?",
                     (meta_id, delivery, ident))
    return {'ok': True, 'delivery_status': delivery}


async def dsm_contact(db, ident):
    """Read the contact on this exact native appointment's linked document."""
    from dsm_booking_reconciliation import read_appointment, plate
    from dsm_open_orders_readonly import _evaluate
    from dsm_history_import import READ_DETAIL_JS
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        row = next((dict(r) for r in candidates(conn) if r['id'] == ident), None)
    if not row:
        raise ValueError('Mașina nu mai este în lista de predare.')
    native = str(row.get('dsm_native_appointment_id') or '')
    if not native.isdigit():
        raise ValueError('Lipsește legătura exactă cu programarea DSM. Completează telefonul din fișa clientului.')
    appointment = await read_appointment(native)
    transaction = str(appointment.get('estimateId') or '')
    if (plate(appointment.get('carNumber')) != plate(row['registration'])
            or str(appointment.get('estimateType')) not in {'1','2'} or not transaction.isdigit()
            or not str(appointment.get('carId') or '').isdigit() or int(appointment['carId']) <= 1):
        raise ValueError('Contactul nu poate fi asociat sigur acestei mașini. Verifică telefonul în DSM.')
    values = await _evaluate('('+READ_DETAIL_JS+')('+json.dumps([transaction])+')')
    detail = (values[0].get('detail') or {}) if isinstance(values,list) and len(values)==1 else {}
    if (str(detail.get('transaction_id')) != transaction
            or str(detail.get('dsm_car_id')) != str(appointment['carId'])
            or plate(detail.get('registration')) != plate(row['registration'])):
        raise ValueError('Identitatea mașinii din DSM nu a putut fi confirmată.')
    phone = str(detail.get('customer_phone') or '').strip()
    if not phone:
        raise ValueError('Clientul nu are telefon în documentul DSM. Completează numărul verificat cu clientul.')
    return {'phone': phone, 'source': 'DSM', 'document_code': detail.get('document_code')}
