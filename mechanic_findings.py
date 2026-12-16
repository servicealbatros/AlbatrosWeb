"""Written mechanic findings, reviewed and sent manually by reception."""
import re
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from vehicle_ready import connection


def finding_text(body):
    match = re.search(r'\bconstat(?:are|area|at)\b\s*[:\-]?\s*(.*)', str(body), re.I | re.S)
    return match.group(1).strip() if match else None


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS mechanic_finding_resends (
        id TEXT PRIMARY KEY, finding_id INTEGER NOT NULL, actor TEXT NOT NULL,
        recipient_phone TEXT NOT NULL, customer_message TEXT NOT NULL,
        status TEXT NOT NULL, meta_id TEXT, delivery_status TEXT,
        requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, sent_at TEXT)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS mechanic_findings (
        id INTEGER PRIMARY KEY, source_message_id INTEGER NOT NULL UNIQUE,
        technician_id INTEGER NOT NULL, sender TEXT NOT NULL, original_text TEXT NOT NULL,
        finding_text TEXT NOT NULL, source_appointment_id INTEGER, appointment_id INTEGER,
        status TEXT NOT NULL DEFAULT 'pending_review', received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        reviewed_by TEXT, reviewed_at TEXT, recipient_phone TEXT, customer_message TEXT,
        meta_id TEXT, delivery_status TEXT, sent_at TEXT)''')


def choices(conn):
    today = datetime.now(ZoneInfo('Europe/Bucharest')).date()
    return [dict(r) for r in conn.execute('''SELECT * FROM scheduler_appointments
        WHERE status!='anulat' AND COALESCE(source,'')!='yard_capacity_exercise'
        AND (substr(start_at,1,10) BETWEEN ? AND ? OR status IN ('in_lucru','neterminat')
             OR id IN (SELECT appointment_id FROM mechanic_findings WHERE status='pending_review'))
        ORDER BY start_at DESC,id DESC''', ((today-timedelta(days=14)).isoformat(), (today+timedelta(days=14)).isoformat()))]


def resolve(conn, technician_id, job_reference, plate, matches):
    rows = choices(conn)
    if job_reference:
        rows = [r for r in rows if matches(r,job_reference)]
        if plate:
            rows = [r for r in rows if re.sub(r'[^A-Z0-9]','',str(r['registration'] or '').upper()) == plate]
    elif plate:
        today = datetime.now(ZoneInfo('Europe/Bucharest')).date().isoformat()
        rows = [r for r in rows if re.sub(r'[^A-Z0-9]','',str(r['registration'] or '').upper()) == plate
                and (str(r['start_at'])[:10]==today or r['status'] in {'in_lucru','neterminat'})]
    else:
        return None
    owned = [r for r in rows if r['technician_id']==technician_id]
    if len(owned)==1:
        return owned[0]
    return rows[0] if len(rows)==1 else None


def receive(db, technician_id, sender, original, content, source_message_id, appointment_id=None):
    with connection(db) as conn:
        schema(conn)
        cur = conn.execute('''INSERT INTO mechanic_findings
            (source_message_id,technician_id,sender,original_text,finding_text,source_appointment_id,appointment_id)
            VALUES(?,?,?,?,?,?,?)''', (source_message_id,technician_id,sender,original,content,appointment_id,appointment_id))
        return cur.lastrowid


def customer_text(registration, text):
    from finding_wording import wording
    return wording(registration,text)


def preview(db, ident, appointment_id):
    with connection(db) as conn:
        import sqlite3
        conn.row_factory=sqlite3.Row
        schema(conn)
        finding=conn.execute('SELECT * FROM mechanic_findings WHERE id=?',(ident,)).fetchone()
        appointment=next((r for r in choices(conn) if r['id']==appointment_id),None)
        if not finding or not appointment:
            raise ValueError('Constatarea sau programarea nu este disponibilă.')
        if finding['source_appointment_id'] and finding['source_appointment_id']!=appointment_id:
            raise ValueError('Constatarea aparține altei programări.')
        return {'message':customer_text(appointment['registration'],finding['finding_text'])}


def listing(db):
    with connection(db) as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        schema(conn)
        rows = [dict(r) for r in conn.execute('''SELECT f.*,t.name AS technician_name,
            a.registration,a.job_number,a.phone AS appointment_phone
            FROM mechanic_findings f LEFT JOIN scheduler_technicians t ON t.id=f.technician_id
            LEFT JOIN scheduler_appointments a ON a.id=f.appointment_id ORDER BY f.id DESC''')]
        for r in rows:
            quote=None
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='mechanic_finding_quote_requests'").fetchone():
                quote=conn.execute('SELECT request_id FROM mechanic_finding_quote_requests WHERE finding_id=?',(r['id'],)).fetchone()
            r['quote_request_id']=quote[0] if quote else None
            r.pop('sender',None)
            appointment_phone = r.pop('appointment_phone')
            r['phone'] = r['recipient_phone'] or appointment_phone or ''
            r['draft'] = r['customer_message'] or (customer_text(r['registration'],r['finding_text']) if r['registration'] else '')
            r['resends'] = [dict(x) for x in conn.execute('''SELECT id,actor,customer_message,status,meta_id,
                delivery_status,requested_at,sent_at FROM mechanic_finding_resends WHERE finding_id=?
                ORDER BY requested_at,id''',(r['id'],))]
        return {'rows': rows, 'appointments': [{k:r[k] for k in ('id','registration','job_number','phone','dsm_native_appointment_id','dsm_appointment_id','customer_name')} for r in choices(conn)]}


def pending_count(db):
    with connection(db) as conn:
        schema(conn)
        return conn.execute("SELECT COUNT(*) FROM mechanic_findings WHERE status!='sent'").fetchone()[0]


def retry(db, ident, data, actor):
    if data.get('confirmed_not_sent') is not True:
        raise ValueError('Confirmă că ai verificat în WhatsApp și mesajul nu a fost trimis.')
    with connection(db) as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        row = conn.execute('SELECT * FROM mechanic_findings WHERE id=?',(ident,)).fetchone()
        if not row or row['status']!='needs_review' or row['meta_id'] or row['sent_at']:
            raise ValueError('Constatarea nu poate fi reluată: este deja trimisă, în curs sau nu necesită verificare.')
        conn.execute('''CREATE TABLE IF NOT EXISTS mechanic_finding_retries (
            id INTEGER PRIMARY KEY, finding_id INTEGER NOT NULL, actor TEXT NOT NULL,
            previous_state TEXT NOT NULL, confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        conn.execute('INSERT INTO mechanic_finding_retries(finding_id,actor,previous_state) VALUES(?,?,?)',
                     (ident,actor,json.dumps(dict(row))))
        conn.execute("UPDATE mechanic_findings SET status='pending_review' WHERE id=?",(ident,))
    return {'ok': True}


async def send(db, ident, data, actor, sender, normalize_phone):
    if data.get('reviewed') is not True:
        raise ValueError('Confirmă constatarea, mașina și destinatarul înainte de trimitere.')
    text = str(data.get('message') or '').strip()
    if not text or len(text)>4000:
        raise ValueError('Completează mesajul pentru client (maximum 4000 de caractere).')
    with connection(db) as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        row = conn.execute('SELECT * FROM mechanic_findings WHERE id=?',(ident,)).fetchone()
        if not row or row['status']!='pending_review':
            raise ValueError('Constatarea este deja procesată sau nu există.')
        appointment = next((r for r in choices(conn) if r['id']==data.get('appointment_id')),None)
        if not appointment:
            raise ValueError('Alege programarea exactă a mașinii înainte de trimitere.')
        if row['source_appointment_id'] and row['source_appointment_id'] != appointment['id']:
            raise ValueError('Constatarea mecanicului aparține altei programări. Nu o trimitem pentru altă mașină.')
        phone = normalize_phone(str(data.get('phone') or appointment['phone'] or ''))
        case_id = f"finding:{ident}"
        if appointment.get('request_id') and conn.execute("SELECT 1 FROM sqlite_master WHERE name='service_requests'").fetchone():
            request = conn.execute('SELECT * FROM service_requests WHERE id=?',(appointment['request_id'],)).fetchone()
            if request:
                request = dict(request)
                case_id = request.get('session_id') or request.get('conversation_id') or case_id
        conn.execute('''UPDATE mechanic_findings SET status='sending',appointment_id=?,recipient_phone=?,
            customer_message=?,reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=?''',
            (appointment['id'],phone,text,actor,ident))
    try:
        from finding_wording import template_body
        result = await sender(phone,text,kind='mechanic_finding',subject=f"autovehiculul {appointment['registration']}",
                              recipient_name=appointment['customer_name'] or 'client',case_id=case_id,
                              template_text=template_body(text))
        meta_id = str(((result.get('messages') or [{}])[0]).get('id') or '')
        if not meta_id:
            raise RuntimeError('Trimiterea nu a fost confirmată de WhatsApp.')
    except Exception as error:
        with connection(db) as conn:
            # HTTP 409 is a preflight refusal, before any message is submitted.
            state='pending_review' if getattr(error,'status_code',None)==409 else 'needs_review'
            conn.execute('UPDATE mechanic_findings SET status=? WHERE id=?',(state,ident))
        raise
    delivery = result.get('delivery_status') or 'accepted_by_meta'
    with connection(db) as conn:
        conn.execute('''UPDATE mechanic_findings SET status='sent',meta_id=?,delivery_status=?,sent_at=CURRENT_TIMESTAMP WHERE id=?''',(meta_id,delivery,ident))
        conn.execute("UPDATE scheduler_mechanic_messages SET status='forwarded_to_client',updated_at=CURRENT_TIMESTAMP WHERE id=?",(row['source_message_id'],))
    return {'ok': True,'delivery_status': delivery}


async def resend(db, ident, data, actor, sender, normalize_phone):
    if data.get('resend_confirmed') is not True:
        raise ValueError('Confirmă explicit a doua trimitere către același client.')
    request_key = str(data.get('request_key') or '')
    text = str(data.get('message') or '').strip()
    if not re.fullmatch(r'[a-f0-9]{32}',request_key) or not text or len(text)>4000:
        raise ValueError('Cererea de retrimitere sau mesajul nu este valid.')
    with connection(db) as conn:
        import sqlite3
        conn.row_factory=sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        previous=conn.execute('SELECT * FROM mechanic_finding_resends WHERE id=?',(request_key,)).fetchone()
        if previous:
            if previous['finding_id']!=ident or previous['customer_message']!=text:
                raise ValueError('Identificatorul retrimiterii aparține altei cereri.')
            if previous['status']=='sent':
                return {'ok':True,'resend_id':request_key,'delivery_status':previous['delivery_status'],'already_sent':True}
            raise ValueError('Retrimiterea este deja procesată; verifică istoricul înainte de a continua.')
        finding=conn.execute('SELECT * FROM mechanic_findings WHERE id=?',(ident,)).fetchone()
        if not finding or finding['status']!='sent' or not finding['meta_id'] or not finding['recipient_phone']:
            raise ValueError('Prima trimitere nu este confirmată; folosește fluxul de verificare a constatării.')
        appointment=conn.execute('SELECT * FROM scheduler_appointments WHERE id=?',(finding['appointment_id'],)).fetchone()
        if not appointment:
            raise ValueError('Programarea inițială nu mai există.')
        phone=normalize_phone(finding['recipient_phone'])
        conn.execute('''INSERT INTO mechanic_finding_resends(id,finding_id,actor,recipient_phone,customer_message,status)
            VALUES(?,?,?,?,?,'sending')''',(request_key,ident,actor,phone,text))
    try:
        from finding_wording import template_body
        result=await sender(phone,text,kind='mechanic_finding',subject=f"autovehiculul {appointment['registration']}",
            recipient_name=appointment['customer_name'] or 'client',case_id=f'finding:{ident}',template_text=template_body(text))
        meta_id=str(((result.get('messages') or [{}])[0]).get('id') or '')
        if not meta_id:
            raise RuntimeError('WhatsApp nu a confirmat retrimiterea.')
    except Exception:
        with connection(db) as conn:
            conn.execute("UPDATE mechanic_finding_resends SET status='needs_review' WHERE id=?",(request_key,))
        raise
    delivery=result.get('delivery_status') or 'accepted_by_meta'
    with connection(db) as conn:
        conn.execute("UPDATE mechanic_finding_resends SET status='sent',meta_id=?,delivery_status=?,sent_at=CURRENT_TIMESTAMP WHERE id=?",(meta_id,delivery,request_key))
    return {'ok':True,'resend_id':request_key,'delivery_status':delivery}
