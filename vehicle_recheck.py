"""An engineer returns a completed appointment to work and notifies its mechanic."""
import json
import re
import sqlite3


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS vehicle_rechecks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, appointment_id INTEGER NOT NULL,
        request_key TEXT NOT NULL UNIQUE, actor TEXT NOT NULL, engineer_name TEXT NOT NULL,
        reason TEXT NOT NULL, technician_id INTEGER, notification_phone TEXT,
        message TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open',
        notification_status TEXT NOT NULL DEFAULT 'sending', meta_id TEXT, delivery_status TEXT,
        previous_appointment_json TEXT NOT NULL, previous_inspection_json TEXT,
        previous_message_json TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        completed_at TEXT)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_vehicle_rechecks_appointment ON vehicle_rechecks(appointment_id,state)')


def active(conn, ident):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_rechecks'").fetchone():
        return False
    return bool(conn.execute("SELECT 1 FROM vehicle_rechecks WHERE appointment_id=? AND state='open'", (ident,)).fetchone())


def finish(conn, ident):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_rechecks'").fetchone():
        conn.execute("UPDATE vehicle_rechecks SET state='completed',completed_at=CURRENT_TIMESTAMP WHERE appointment_id=? AND state='open'", (ident,))


def completion_guard(conn):
    """Administrative resolution/billing must not finish an open engineer return."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_rechecks'").fetchone():
        return ''
    return " AND id NOT IN (SELECT appointment_id FROM vehicle_rechecks WHERE state='open')"


def history(conn, ident):
    schema(conn)
    rows=[]
    for r in conn.execute('SELECT * FROM vehicle_rechecks WHERE appointment_id=? ORDER BY id DESC', (ident,)):
        previous=json.loads(r['previous_message_json']) if r['previous_message_json'] else None
        rows.append(dict(id=r['id'], engineer_name=r['engineer_name'], reason=r['reason'],
                 created_at=r['created_at'].replace(' ', 'T')+'Z', state=r['state'],
                 notification_status=r['notification_status'], delivery_status=r['delivery_status'],
                 client_previously_notified=bool(previous and previous.get('status')=='sent'),
                 previous_client_message={k:previous.get(k) for k in ('message','status','delivery_status','verified_at')} if previous else None))
    return rows


def result(row):
    status = row['notification_status']
    warning = {
        'missing_contact': 'Mașina este în lucru, dar lipsește contactul mecanicului. Anunță-l direct și completează telefonul în Programator.',
        'not_sent': 'Mașina este în lucru, dar mesajul către mecanic nu a putut fi trimis. Anunță-l direct.',
        'needs_review': 'Mașina este în lucru. Trimiterea către mecanic este neconfirmată; verifică WhatsApp înainte de orice retrimitere.',
        'sending': 'Mașina este în lucru. Notificarea mecanicului este în curs; nu repeta trimiterea.',
    }.get(status)
    if row['delivery_status']=='failed':
        warning = 'Mașina este în lucru, dar mesajul către mecanic nu a fost livrat. Anunță-l direct.'
    return dict(ok=True, recheck_id=row['id'], appointment_id=row['appointment_id'],
                notification_status=status, delivery_status=row['delivery_status'], warning=warning)


async def return_to_work(db, ident, data, actor, sender, normalize_phone):
    from vehicle_ready import connection, schema as ready_schema, candidates
    if data.get('return_confirmed') is not True:
        raise ValueError('Confirmă revenirea mașinii în lucru și anunțarea mecanicului.')
    name = str(data.get('engineer_name') or '').strip()
    reason = str(data.get('reason') or '').strip()
    key = str(data.get('request_key') or '')
    if not name or len(name)>120 or not reason or len(reason)>2000:
        raise ValueError('Completează numele inginerului și motivul revenirii (maximum 2000 de caractere).')
    if not re.fullmatch('[a-f0-9]{32}', key):
        raise ValueError('Cerere de reverificare invalidă. Redeschide verificarea.')
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        ready_schema(conn); schema(conn)
        previous = conn.execute('SELECT * FROM vehicle_rechecks WHERE request_key=?', (key,)).fetchone()
        if previous:
            if (previous['appointment_id']!=ident or previous['engineer_name']!=name
                    or previous['reason']!=reason or previous['actor']!=actor):
                raise ValueError('Cererea a fost deja folosită pentru o altă verificare.')
            return result(previous)
        row = next(iter(candidates(conn, ident)), None)
        if not row or row['updated_at']!=data.get('updated_at'):
            raise ValueError('Starea mașinii s-a schimbat. Reîncarcă lista înainte de revenire.')
        if row['notification_status'] in {'sending','needs_review'}:
            raise ValueError('O trimitere către client este încă neconfirmată. Verifică WhatsApp înainte de revenire.')
        technician = conn.execute('SELECT * FROM scheduler_technicians WHERE id=?', (row['technician_id'],)).fetchone()
        phone = ''
        if technician and technician['active'] and technician['phone']:
            try:
                phone = normalize_phone(technician['phone'])
            except Exception:
                pass
        label = ' · '.join(str(row[k] or '') for k in ('registration','job_number')).strip(' ·')
        message = (f'ALBATROS AI · REVERIFICARE\n{label}\n'
                   f'Mașina revine la tine pentru reverificare și este din nou ÎN LUCRU în Programator.\n'
                   f'Motiv: {reason}\nInginer service: {name}\n'
                   f'După remediere, trimite {row["registration"] or row["job_number"]} GATA și confirmă verificările cerute.')
        inspection = conn.execute('SELECT * FROM vehicle_ready_inspections WHERE appointment_id=?', (ident,)).fetchone()
        old_message = conn.execute('SELECT * FROM vehicle_ready_messages WHERE appointment_id=?', (ident,)).fetchone()
        recheck_id = conn.execute('''INSERT INTO vehicle_rechecks
            (appointment_id,request_key,actor,engineer_name,reason,technician_id,notification_phone,message,
             notification_status,previous_appointment_json,previous_inspection_json,previous_message_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
            (ident,key,actor,name,reason,row['technician_id'],phone,message,'sending' if phone else 'missing_contact',
             json.dumps(dict(row)),json.dumps(dict(inspection)) if inspection else None,
             json.dumps(dict(old_message)) if old_message else None)).lastrowid
        # Preserve the old message/inspection in the immutable return record.
        # The next completed cycle must require a new engineer decision.
        conn.execute('DELETE FROM vehicle_ready_messages WHERE appointment_id=?', (ident,))
        conn.execute('UPDATE vehicle_ready_inspections SET verified=0 WHERE appointment_id=?', (ident,))
        conn.execute('''UPDATE scheduler_appointments SET status='in_lucru',completion_note=?,
                        updated_at=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?''',
                     (f'Reverificare cerută de {name}: {reason}',ident))
        if technician:
            conn.execute('''INSERT INTO scheduler_mechanic_messages
                (technician_id,appointment_id,sender,message,action,status)
                VALUES(?,?,?,?,'engineer_recheck','recorded')''', (row['technician_id'],ident,actor,message))
    if phone:
        try:
            response = await sender(phone,message,kind='mechanic_recheck',subject=f'reverificarea mașinii {label}',
                                    recipient_name=technician['name'])
            meta_id = str(((response.get('messages') or [{}])[0]).get('id') or '')
            if not meta_id:
                raise RuntimeError('Unconfirmed WhatsApp result')
            notification_status, delivery_status = 'sent', response.get('delivery_status') or 'accepted_by_meta'
        except Exception as error:
            notification_status = 'not_sent' if getattr(error,'status_code',None)==409 else 'needs_review'
            meta_id, delivery_status = None, None
        with connection(db) as conn:
            conn.execute('UPDATE vehicle_rechecks SET notification_status=?,meta_id=?,delivery_status=? WHERE id=?',
                         (notification_status,meta_id,delivery_status,recheck_id))
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        return result(conn.execute('SELECT * FROM vehicle_rechecks WHERE id=?', (recheck_id,)).fetchone())
