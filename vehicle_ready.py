"""Advisor-confirmed collection messages; never run by a background sender."""
import sqlite3
import hashlib
import json
from contextlib import contextmanager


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


def fingerprint(row):
    values = {k: row[k] for k in ('registration','vehicle','job_number','operations','completion_note','status','start_at','end_at','phone')}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def inspected(row):
    return bool(row['inspection_verified'] and row['inspection_fingerprint'] == fingerprint(row))


def candidates(conn):
    return conn.execute('''SELECT a.*,m.status AS notification_status,m.delivery_status,
        i.verified AS inspection_verified,i.fingerprint AS inspection_fingerprint,
        i.engineer_name,i.verified_at AS inspection_at
        FROM scheduler_appointments a LEFT JOIN vehicle_ready_messages m ON m.appointment_id=a.id
        LEFT JOIN vehicle_ready_inspections i ON i.appointment_id=a.id
        WHERE a.status='finalizat' AND COALESCE(a.source,'')!='yard_capacity_exercise'
        AND (TRIM(COALESCE(a.completion_note,''))!='' OR EXISTS (
            SELECT 1 FROM scheduler_mechanic_messages s WHERE s.appointment_id=a.id AND s.action='completed'))
        ORDER BY a.end_at DESC,a.id DESC LIMIT 100''').fetchall()


def listing(db):
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        return [dict(id=r['id'], registration=r['registration'], vehicle=r['vehicle'],
            job_number=r['job_number'], phone=r['phone'], updated_at=r['updated_at'],
            notification_status=r['notification_status'], delivery_status=r['delivery_status'],
            inspected=inspected(r), engineer_name=r['engineer_name'],
            inspection_at=(r['inspection_at'].replace(' ', 'T')+'Z') if r['inspection_at'] else None,
            message=f"Bună ziua! Mașina {r['registration'] or ''} a fost verificată și este gata de ridicare. Vă așteptăm la Service Albatros.")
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
        phone = normalize_phone(row['phone'] or '')
        conn.execute('INSERT INTO vehicle_ready_messages(appointment_id,actor,message,status) VALUES (?,?,?,?)',
                     (ident, actor, message, 'sending'))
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
