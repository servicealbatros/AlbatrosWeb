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
    from vehicle_recheck import schema as recheck_schema
    recheck_schema(conn)
    from mechanic_completion import schema as completion_schema
    completion_schema(conn)
    conn.execute('''CREATE TABLE IF NOT EXISTS vehicle_ready_inspections (
        appointment_id INTEGER PRIMARY KEY, actor TEXT NOT NULL, engineer_name TEXT NOT NULL,
        verified INTEGER NOT NULL, fingerprint TEXT NOT NULL, verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS vehicle_ready_messages (
        appointment_id INTEGER PRIMARY KEY, actor TEXT NOT NULL, verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        message TEXT NOT NULL, status TEXT NOT NULL, meta_id TEXT, delivery_status TEXT)''')
    if 'recipient_phone' not in {r[1] for r in conn.execute('PRAGMA table_info(vehicle_ready_messages)')}:
        conn.execute('ALTER TABLE vehicle_ready_messages ADD COLUMN recipient_phone TEXT')
    if 'cancellation_reason' not in {r[1] for r in conn.execute('PRAGMA table_info(vehicle_ready_messages)')}:
        conn.execute('ALTER TABLE vehicle_ready_messages ADD COLUMN cancellation_reason TEXT')


def fingerprint(row, *, legacy=False):
    keys = ('registration','vehicle','job_number','operations','completion_note','status','start_at','end_at')
    values = {k: row[k] for k in (*keys,'phone') if legacy or k!='phone'}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def inspected(row):
    return bool(row['inspection_verified'] and row['inspection_fingerprint'] in {fingerprint(row),fingerprint(row,legacy=True)})


def preserve_inspection_before_contact_update(conn, row):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_ready_inspections'").fetchone():
        return
    current = conn.execute('SELECT fingerprint FROM vehicle_ready_inspections WHERE appointment_id=?',(row['id'],)).fetchone()
    if current and current[0] == fingerprint(row,legacy=True):
        conn.execute('UPDATE vehicle_ready_inspections SET fingerprint=? WHERE appointment_id=?',(fingerprint(row),row['id']))


def today_window(now=None):
    local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo('Europe/Bucharest'))
    start = datetime.combine(local.date(), time.min, tzinfo=local.tzinfo)
    end = datetime.combine(local.date()+timedelta(days=1), time.min, tzinfo=local.tzinfo)
    return (local.date().isoformat(), start.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
            end.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))


def candidates(conn, appointment_id=None):
    today, start, end = today_window()
    # Keep the daily queue unchanged. A calendar shortcut may open one older
    # completed job by its exact ID, provided actual completion evidence exists.
    if appointment_id is None:
        scope = '''((f.completed_at>=? AND f.completed_at<?)
             OR (f.events IS NULL AND TRIM(COALESCE(a.completion_note,''))!='' AND date(a.end_at)=?))'''
        params = (start, end, today)
    else:
        if type(appointment_id) is not int or not 0 < appointment_id <= 9223372036854775807:
            raise ValueError('Programare selectată invalidă.')
        scope = "a.id=? AND (f.completed_at IS NOT NULL OR (f.events IS NULL AND TRIM(COALESCE(a.completion_note,''))!=''))"
        params = (appointment_id,)
    return conn.execute('''SELECT a.*,t.name AS technician_name,m.status AS notification_status,m.delivery_status,m.recipient_phone,
        m.cancellation_reason,m.actor AS notification_actor,m.verified_at AS notification_at,
        i.verified AS inspection_verified,i.fingerprint AS inspection_fingerprint,
        i.engineer_name,i.verified_at AS inspection_at
        FROM scheduler_appointments a LEFT JOIN scheduler_technicians t ON t.id=a.technician_id
        LEFT JOIN vehicle_ready_messages m ON m.appointment_id=a.id
        LEFT JOIN vehicle_ready_inspections i ON i.appointment_id=a.id
        LEFT JOIN (SELECT appointment_id,MAX(datetime(created_at)) AS completed_at,COUNT(*) AS events
                   FROM scheduler_mechanic_messages WHERE action='completed' GROUP BY appointment_id) f
                   ON f.appointment_id=a.id
        WHERE a.status='finalizat' AND COALESCE(a.source,'')!='yard_capacity_exercise'
        AND NOT EXISTS(SELECT 1 FROM scheduler_completion_checks c
                       WHERE c.appointment_id=a.id AND c.status!='confirmed'
                         AND c.id=(SELECT MAX(h.id) FROM scheduler_completion_checks h WHERE h.appointment_id=a.id))
        AND ''' + scope + '''
        ORDER BY a.end_at DESC,a.id DESC''', params).fetchall()


def listing(db, appointment_id=None):
    from vehicle_recheck import history as recheck_history
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        return [dict(id=r['id'], registration=r['registration'], vehicle=r['vehicle'],
            job_number=r['job_number'], phone=r['recipient_phone'] or r['phone'], updated_at=r['updated_at'],
            technician_name=r['technician_name'], rechecks=recheck_history(conn,r['id']),
            notification_status=r['notification_status'], delivery_status=r['delivery_status'],
            cancellation_reason=r['cancellation_reason'],
            notification_actor=r['notification_actor'],
            notification_at=(r['notification_at'].replace(' ', 'T')+'Z') if r['notification_at'] else None,
            inspected=inspected(r), engineer_name=r['engineer_name'],
            inspection_at=(r['inspection_at'].replace(' ', 'T')+'Z') if r['inspection_at'] else None,
            message=f"Bună ziua! Mașina dumneavoastră cu numărul de înmatriculare {r['registration'] or ''} este pregătită pentru ridicare. Vă așteptăm la Service Albatros.")
            for r in candidates(conn, appointment_id)]


def needs_notification(row):
    """Keep failed/uncertain sends visible; an accepted send leaves the queue."""
    return row.get('notification_status') != 'cancelled' and (
        row.get('notification_status') != 'sent' or row.get('delivery_status') == 'failed')


def cancel_notification(db, ident, data, actor):
    """Record an explicit adviser decision, without sending or signing anything."""
    if data.get('client_present') is not True:
        raise ValueError('Confirmă că clientul este deja la service și nu mai trebuie anunțat.')
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        row = next(iter(candidates(conn, ident)), None)
        if not row or row['updated_at'] != data.get('updated_at'):
            raise ValueError('Starea mașinii s-a schimbat. Reîncarcă lista.')
        if row['notification_status']:
            raise ValueError('Mesajul este deja procesat. Nu poate fi anulat aici; verifică istoricul trimiterii.')
        conn.execute('''INSERT INTO vehicle_ready_messages
            (appointment_id,actor,message,status,cancellation_reason)
            VALUES(?,?,'','cancelled','client_present')''', (ident, actor))
    return {'ok': True, 'notification_status': 'cancelled'}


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
        row = next(iter(candidates(conn, ident)), None)
        if not row or row['updated_at'] != data.get('updated_at'):
            raise ValueError('Starea mașinii s-a schimbat. Reîncarcă lista.')
        if row['notification_status'] and row['notification_status'] != 'cancelled':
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
        row = next(iter(candidates(conn, ident)), None)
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
    from dsm_schedule_contacts import read_contact
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        row = next((dict(r) for r in candidates(conn, ident)), None)
    if not row:
        raise ValueError('Mașina nu mai este în lista de predare.')
    native = str(row.get('dsm_native_appointment_id') or '')
    if not native.isdigit():
        raise ValueError('Lipsește legătura exactă cu programarea DSM. Completează telefonul din fișa clientului.')
    return await read_contact(native, row['registration'], str(row.get('dsm_appointment_id') or '').split('@')[0])


async def refresh_contacts(db):
    from dsm_schedule_contacts import enrich
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        rows = [dict(r) for r in candidates(conn)]
    warnings = await enrich(rows)
    updated = 0
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        for row in rows:
            if row.get('contact_resolution') != 'verified':
                continue
            current = conn.execute('SELECT * FROM scheduler_appointments WHERE id=?',(row['id'],)).fetchone()
            if (not current or current['updated_at'] != row['updated_at']
                    or current['registration'] != row['registration'] or current['dsm_native_appointment_id'] != row['dsm_native_appointment_id']):
                continue
            preserve_inspection_before_contact_update(conn,current)
            conn.execute('''UPDATE scheduler_appointments SET phone=?,customer_name=CASE WHEN ?!='' THEN ? ELSE customer_name END,
                            updated_at=CURRENT_TIMESTAMP WHERE id=?''',
                         (row['phone'],row.get('customer_name') or '',row.get('customer_name') or '',row['id']))
            updated += 1
    return {'ok': True, 'updated': updated, 'contact_warnings': warnings}
