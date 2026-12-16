"""A customer's explicit quote request for an already-sent mechanic finding."""
import json
import re
import sqlite3
import unicodedata
from vehicle_ready import connection
from dsm_schedule_contacts import digits


def wants_quote(text):
    text=unicodedata.normalize('NFKD',str(text)).encode('ascii','ignore').decode().lower()
    if re.search(r'\bnu\s+(?:mai\s+)?(?:vreau|doresc|solicit|dorim)\b',text):return False
    return bool(re.search(r'\b(?:doresc|vreau|solicit|dorim|as dori|va rog|cerere|trimiteti|trimite|puteti trimite)\b.*\bofert[ae]\b',text))


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS mechanic_finding_quote_requests (
        finding_id INTEGER PRIMARY KEY,request_id INTEGER NOT NULL,sender TEXT NOT NULL,
        customer_reply TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')


def request_quote(db,sender,text,reply_to=None):
    if not wants_quote(text):return None
    phone=digits(sender)
    if not phone:return None
    with connection(db) as conn:
        conn.row_factory=sqlite3.Row
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='mechanic_findings'").fetchone():return None
        conn.execute('BEGIN IMMEDIATE');schema(conn)
        rows=[dict(r) for r in conn.execute("SELECT * FROM mechanic_findings WHERE status='sent'")
              if digits(r['recipient_phone'])==phone]
        if reply_to=='__ambiguous__' and rows:return {'clarify':True}
        if reply_to:
            matched=[]
            for row in rows:
                ids={row['meta_id']}
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='mechanic_finding_resends'").fetchone():
                    ids.update(r[0] for r in conn.execute("SELECT meta_id FROM mechanic_finding_resends WHERE finding_id=? AND status='sent'",(row['id'],)))
                if reply_to in ids:matched.append(row)
            rows=matched
            if not rows:return None
        else:
            # A bare request can match only a recent finding and never a guessed latest car.
            recent={r[0] for r in conn.execute("SELECT id FROM mechanic_findings WHERE sent_at>=datetime('now','-30 days')")}
            rows=[r for r in rows if r['id'] in recent]
        if not rows:return None
        plates=set(re.findall(r'\b[A-Z]{1,3}\s*\d{1,4}\s*[A-Z]{1,3}\b',text.upper()))
        plates={re.sub(r'\s','',p) for p in plates}
        if plates:
            rows=[r for r in rows if (car:=conn.execute('SELECT registration FROM scheduler_appointments WHERE id=?',(r['appointment_id'],)).fetchone())
                  and re.sub(r'[^A-Z0-9]','',str(car[0] or '').upper()) in plates]
        if len(rows)!=1:return {'clarify':True}
        finding=rows[0]
        previous=conn.execute('SELECT request_id FROM mechanic_finding_quote_requests WHERE finding_id=?',(finding['id'],)).fetchone()
        if previous:return {'request_id':previous[0],'created':False,'case_id':f"finding-quote:{finding['id']}"}
        appointment=conn.execute('SELECT * FROM scheduler_appointments WHERE id=?',(finding['appointment_id'],)).fetchone()
        if not appointment:return {'clarify':True}
        symptom=f"Cerere de ofertă pentru constatarea #{finding['id']}:\n{finding['customer_message']}"
        case=f"finding-quote:{finding['id']}"
        request_id=conn.execute('''INSERT INTO service_requests
            (session_id,conversation_id,customer_name,phone,registration,vehicle,symptom,category,priority,
             status,request_type,requested_operations,parts_needed,labour_needed,source)
            VALUES(?,?,?,?,?,?,?,'Mecanică','normală','nou','SERVICE',?,1,1,'whatsapp_mechanic_finding')''',
            (case,case,appointment['customer_name'],'+'+phone,appointment['registration'],appointment['vehicle'],symptom,json.dumps([symptom],ensure_ascii=False))).lastrowid
        conn.execute('INSERT INTO mechanic_finding_quote_requests(finding_id,request_id,sender,customer_reply) VALUES(?,?,?,?)',
            (finding['id'],request_id,phone,text))
        return {'request_id':request_id,'created':True,'registration':appointment['registration'],'case_id':case}
