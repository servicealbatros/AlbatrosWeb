"""An engineer returns a completed appointment to work and notifies its mechanic."""
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from mechanic_schedule_clock import local_time


def review_time():
    return local_time(datetime.now(timezone.utc))


def working_day(moment, technician=None, *, late_review=False):
    moment=local_time(moment)
    closing=str((technician or {}).get('work_end') or '17:00')
    hour,minute=map(int,closing.split(':'))
    if late_review:
        hour,minute=min((hour,minute),(16,0))
    day=moment.date()
    if moment.weekday()>=5 or (moment.hour,moment.minute)>=(hour,minute):
        if moment.weekday()<5:day+=timedelta(days=1)
        while day.weekday()>=5:day+=timedelta(days=1)
    return day


def review_interval(row, moment, technician=None):
    """Schedule returns from 16:00 on the next working day, with the same mechanic."""
    start=local_time(datetime.fromisoformat(row['start_at'])).replace(tzinfo=None)
    end=local_time(datetime.fromisoformat(row['end_at'])).replace(tzinfo=None)
    day=working_day(moment,technician,late_review=True)
    if end<=start:
        raise ValueError('Intervalul programării este invalid. Verifică programarea înainte de revenire.')
    if start.date()>=day:
        return row['start_at'],row['end_at']
    opening=str((technician or {}).get('work_start') or '08:30')
    at=datetime.strptime(opening,'%H:%M').time() if day!=local_time(moment).date() else start.time()
    moved=datetime.combine(day,at)
    return moved.isoformat(timespec='minutes'),(moved+(end-start)).isoformat(timespec='minutes')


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
    columns={r[1] for r in conn.execute('PRAGMA table_info(vehicle_rechecks)')}
    for column in ('review_date','scheduled_start_at','scheduled_end_at'):
        if column not in columns:
            conn.execute('ALTER TABLE vehicle_rechecks ADD COLUMN '+column+' TEXT')
    conn.execute('''CREATE TABLE IF NOT EXISTS vehicle_recheck_rollovers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,recheck_id INTEGER NOT NULL,appointment_id INTEGER NOT NULL,
        previous_start_at TEXT NOT NULL,previous_end_at TEXT NOT NULL,
        start_at TEXT NOT NULL,end_at TEXT NOT NULL,target_date TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(recheck_id,appointment_id,target_date))''')


def rollover(db, now=None, *, dry_run=False):
    """Carry unfinished returns forward without duplicating an existing continuation."""
    from vehicle_ready import connection
    moment=local_time(now or review_time())
    result=dict(checked_at=moment.isoformat(),checked=0,moved=[],covered=[],errors=[])
    with connection(db) as conn:
        conn.row_factory=sqlite3.Row
        conn.execute('BEGIN IMMEDIATE');schema(conn)
        for check in conn.execute("SELECT * FROM vehicle_rechecks WHERE state='open' ORDER BY id").fetchall():
            family=conn.execute('''WITH RECURSIVE family(id) AS (
                SELECT ? UNION SELECT a.id FROM scheduler_appointments a JOIN family f ON a.continued_from_id=f.id)
                SELECT a.*,t.work_start,t.work_end FROM scheduler_appointments a JOIN family f ON f.id=a.id
                LEFT JOIN scheduler_technicians t ON t.id=a.technician_id
                WHERE a.status NOT IN ('anulat','finalizat') ORDER BY a.start_at DESC,a.id DESC''',(check['appointment_id'],)).fetchall()
            if not family:continue
            result['checked']+=1
            try:
                # The latest elapsed block is the work currently left unfinished.
                past=[r for r in family if datetime.fromisoformat(r['start_at']).date()<=moment.date()]
                if not past:continue
                reviewed=datetime.fromisoformat(check['created_at'].replace(' ','T'))
                if reviewed.tzinfo is None:reviewed=reviewed.replace(tzinfo=timezone.utc)
                reviewed=local_time(reviewed)
                late_review=reviewed.date()==moment.date() and (reviewed.hour,reviewed.minute)>=(16,0)
                current=dict(past[0]);day=working_day(moment,current,late_review=late_review)
                existing=next((r for r in family if str(r['start_at'])[:10]==day.isoformat()),None)
                if existing:
                    result['covered'].append(dict(recheck_id=check['id'],appointment_id=existing['id'],date=day.isoformat()))
                    continue
                if datetime.fromisoformat(current['start_at']).date()>=day:continue
                start=datetime.combine(day,datetime.strptime(current.get('work_start') or '08:30','%H:%M').time())
                duration=datetime.fromisoformat(current['end_at'])-datetime.fromisoformat(current['start_at'])
                if duration<=timedelta(0):raise ValueError('invalid_interval')
                end=start+duration
                target=dict(recheck_id=check['id'],appointment_id=current['id'],date=day.isoformat(),
                            start_at=start.isoformat(timespec='minutes'),end_at=end.isoformat(timespec='minutes'))
                if not dry_run:
                    conn.execute('''INSERT OR IGNORE INTO vehicle_recheck_rollovers
                        (recheck_id,appointment_id,previous_start_at,previous_end_at,start_at,end_at,target_date)
                        VALUES(?,?,?,?,?,?,?)''',(check['id'],current['id'],current['start_at'],current['end_at'],
                                               target['start_at'],target['end_at'],target['date']))
                    conn.execute('''UPDATE scheduler_appointments SET start_at=?,end_at=?,
                        updated_at=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?''',
                        (target['start_at'],target['end_at'],current['id']))
                    conn.execute('UPDATE vehicle_rechecks SET scheduled_start_at=?,scheduled_end_at=? WHERE id=?',
                                 (target['start_at'],target['end_at'],check['id']))
                result['moved'].append(target)
            except (ValueError,TypeError):
                result['errors'].append(dict(recheck_id=check['id'],error='invalid_calendar_data'))
    return result


def active(conn, ident):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_rechecks'").fetchone():
        return False
    return latest_open(conn,ident) is not None


def ancestors(conn,ident):
    ids=[]
    while ident and ident not in ids:
        ids.append(ident)
        parent=conn.execute('SELECT continued_from_id FROM scheduler_appointments WHERE id=?',(ident,)).fetchone()
        ident=parent[0] if parent else None
    return ids


def latest_open(conn,ident):
    ids=ancestors(conn,ident)
    return conn.execute("SELECT * FROM vehicle_rechecks WHERE state='open' AND appointment_id IN ("+
                        ','.join('?' for _ in ids)+") ORDER BY id DESC LIMIT 1",ids).fetchone()


def finish(conn, ident):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_rechecks'").fetchone():
        ids=ancestors(conn,ident)
        conn.execute("UPDATE vehicle_rechecks SET state='completed',completed_at=CURRENT_TIMESTAMP WHERE state='open' AND appointment_id IN ("+
                     ','.join('?' for _ in ids)+')',ids)


def completion_guard(conn):
    """Administrative resolution/billing must not finish an open engineer return."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_rechecks'").fetchone():
        return ''
    return """ AND id NOT IN (WITH RECURSIVE held(id) AS (
        SELECT appointment_id FROM vehicle_rechecks WHERE state='open'
        UNION SELECT a.id FROM scheduler_appointments a JOIN held h ON a.continued_from_id=h.id)
        SELECT id FROM held)"""


def history(conn, ident):
    schema(conn)
    rows=[]
    ids=ancestors(conn,ident)
    for r in conn.execute('SELECT * FROM vehicle_rechecks WHERE appointment_id IN ('+
                          ','.join('?' for _ in ids)+') ORDER BY id DESC',ids):
        previous=json.loads(r['previous_message_json']) if r['previous_message_json'] else None
        rows.append(dict(id=r['id'], engineer_name=r['engineer_name'], reason=r['reason'],
                 created_at=r['created_at'].replace(' ', 'T')+'Z', state=r['state'],
                 notification_status=r['notification_status'], delivery_status=r['delivery_status'],
                 review_date=r['review_date'], scheduled_start_at=r['scheduled_start_at'],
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
                notification_status=status, delivery_status=row['delivery_status'], warning=warning,
                review_date=row['review_date'],scheduled_start_at=row['scheduled_start_at'],scheduled_end_at=row['scheduled_end_at'],
                department=json.loads(row['previous_appointment_json']).get('department') or 'mecanica')


def audit(db, appointment_id=None):
    """Read exact calendar/message evidence for an administrator; never send or move work."""
    from vehicle_ready import connection
    def phone_identity(value):
        value=re.sub(r'\D','',str(value or ''))
        if value.startswith('00'):value=value[2:]
        if len(value)==10 and value.startswith('0'):value='40'+value[1:]
        elif len(value)==9 and value.startswith('7'):value='40'+value
        return value
    with connection(db) as conn:
        conn.row_factory=sqlite3.Row
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_rechecks'").fetchone():
            return []
        rows=conn.execute('''SELECT r.*,a.registration,a.job_number,a.technician_id AS current_technician_id,
                            t.name AS technician_name,t.phone AS technician_phone
            FROM vehicle_rechecks r JOIN scheduler_appointments a ON a.id=r.appointment_id
            LEFT JOIN scheduler_technicians t ON t.id=r.technician_id
            WHERE (? IS NULL OR r.appointment_id=?) ORDER BY r.id DESC LIMIT 100''',
            (appointment_id,appointment_id)).fetchall()
        out=[]
        for r in rows:
            moment=datetime.fromisoformat(r['created_at'].replace(' ','T')).replace(tzinfo=timezone.utc)
            day=r['review_date'] or local_time(moment).date().isoformat()
            calendar=[dict(a) for a in conn.execute('''WITH RECURSIVE family(id) AS (
                SELECT ? UNION SELECT a.id FROM scheduler_appointments a JOIN family f ON a.continued_from_id=f.id)
                SELECT a.id,a.start_at,a.end_at,a.status,a.technician_id FROM scheduler_appointments a
                JOIN family f ON f.id=a.id WHERE a.status!='anulat' ORDER BY a.start_at,a.id''',(r['appointment_id'],))]
            target=phone_identity(r['notification_phone'])
            out.append(dict(id=r['id'],appointment_id=r['appointment_id'],registration=r['registration'],
                job_number=r['job_number'],reason=r['reason'],created_at=r['created_at'],review_date=day,
                technician_id=r['technician_id'],technician_name=r['technician_name'],state=r['state'],
                notification_status=r['notification_status'],delivery_status=r['delivery_status'],
                meta_id=r['meta_id'],message=r['message'],reason_in_message=r['reason'] in r['message'],
                rollovers=[dict(x) for x in conn.execute('''SELECT appointment_id,previous_start_at,previous_end_at,
                    start_at,end_at,created_at FROM vehicle_recheck_rollovers WHERE recheck_id=? ORDER BY id''',(r['id'],))],
                recipient_matches_mechanic=bool(target and target==phone_identity(r['technician_phone'])),
                calendar=calendar,visible_on_review_day=any(a['start_at'][:10]==day and a['technician_id']==r['technician_id'] for a in calendar)))
        return out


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
        moment=local_time(review_time())
        technician = conn.execute('SELECT * FROM scheduler_technicians WHERE id=?', (row['technician_id'],)).fetchone()
        start_at,end_at=review_interval(row,moment,dict(technician) if technician else None)
        calendar_start,calendar_end=start_at,end_at
        if start_at!=row['start_at']:
            # Reuse an exact linked continuation; a matching plate alone is insufficient.
            existing=conn.execute('''WITH RECURSIVE family(id) AS (
                SELECT ? UNION SELECT a.id FROM scheduler_appointments a JOIN family f ON a.continued_from_id=f.id)
                SELECT a.* FROM scheduler_appointments a JOIN family f ON f.id=a.id
                WHERE a.id!=? AND a.technician_id=? AND a.status NOT IN ('anulat','finalizat')
                AND substr(a.start_at,1,10)=? ORDER BY a.start_at,a.id LIMIT 1''',
                (ident,ident,row['technician_id'],start_at[:10])).fetchone()
            if existing:
                start_at,end_at=existing['start_at'],existing['end_at']
                calendar_start,calendar_end=row['start_at'],row['end_at']
        phone = ''
        if technician and technician['active'] and technician['phone']:
            try:
                phone = normalize_phone(technician['phone'])
            except Exception:
                pass
        label = ' · '.join(str(row[k] or '') for k in ('registration','job_number')).strip(' ·')
        command=re.search(r'\bAPP-\d+\b',str(row['job_number'] or ''),re.I)
        command=command[0] if command else row['registration'] or row['job_number']
        message = (f'ALBATROS AI · REVERIFICARE\n{label}\n'
                   f'Mașina revine la tine pentru reverificare și este ÎN LUCRU în programul din {datetime.fromisoformat(start_at).strftime("%d.%m.%Y")}.\n'
                   f'Motiv: {reason}\nInginer service: {name}\n'
                   f'Verifică mașina și anunță întârzierea în funcție de ce găsești și de timpul suplimentar necesar.\n'
                   f'De exemplu: {command} ÎNTÂRZIERE 1h (înlocuiește 1h cu estimarea ta).\n'
                   f'După remediere, trimite {row["registration"] or row["job_number"]} GATA și confirmă verificările cerute.')
        inspection = conn.execute('SELECT * FROM vehicle_ready_inspections WHERE appointment_id=?', (ident,)).fetchone()
        old_message = conn.execute('SELECT * FROM vehicle_ready_messages WHERE appointment_id=?', (ident,)).fetchone()
        recheck_id = conn.execute('''INSERT INTO vehicle_rechecks
            (appointment_id,request_key,actor,engineer_name,reason,technician_id,notification_phone,message,
             notification_status,previous_appointment_json,previous_inspection_json,previous_message_json,
             review_date,scheduled_start_at,scheduled_end_at,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (ident,key,actor,name,reason,row['technician_id'],phone,message,'sending' if phone else 'missing_contact',
             json.dumps(dict(row)),json.dumps(dict(inspection)) if inspection else None,
             json.dumps(dict(old_message)) if old_message else None,moment.date().isoformat(),start_at,end_at,
             moment.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))).lastrowid
        # Preserve the old message/inspection in the immutable return record.
        # The next completed cycle must require a new engineer decision.
        conn.execute('DELETE FROM vehicle_ready_messages WHERE appointment_id=?', (ident,))
        conn.execute('UPDATE vehicle_ready_inspections SET verified=0 WHERE appointment_id=?', (ident,))
        conn.execute('''UPDATE scheduler_appointments SET status='in_lucru',completion_note=?,start_at=?,end_at=?,
                        updated_at=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?''',
                     (f'Reverificare cerută de {name}: {reason}',calendar_start,calendar_end,ident))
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
