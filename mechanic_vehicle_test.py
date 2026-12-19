"""One explicitly requested staff test; never sends or locks an official schedule."""
from contextlib import closing
from datetime import datetime, timezone
import json
import re
import sqlite3

from offer_send_evidence import phone_key
from mechanic_schedule_clock import local_time


def prepare(db, technician_id, appointment_id):
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        technician = conn.execute('SELECT * FROM scheduler_technicians WHERE id=? AND active=1', (technician_id,)).fetchone()
        appointment = conn.execute('SELECT * FROM scheduler_appointments WHERE id=?', (appointment_id,)).fetchone()
    if not technician or not appointment or appointment['technician_id'] != technician_id:
        raise ValueError('Programarea trebuie să aparțină mecanicului selectat.')
    if appointment['status'] in {'anulat', 'finalizat'} or appointment['source'] == 'yard_capacity_exercise':
        raise ValueError('Selectează o programare reală, activă.')
    target = phone_key(technician['phone'])
    reference = re.search(r'\bAPP-\d+\b', str(appointment['job_number'] or ''), re.I)
    if not target or not reference:
        raise ValueError('Lipsește telefonul mecanicului sau codul APP exact.')
    start = datetime.fromisoformat(appointment['start_at'])
    end = datetime.fromisoformat(appointment['end_at'])
    message = (f"{technician['name']}, facem un TEST de identificare a mașinii în robotul Albatros. "
               f"Programarea aleasă: {reference[0]} · {appointment['registration']} · "
               f"{start.strftime('%d.%m.%Y %H:%M')}–{end.strftime('%H:%M')}. "
               f"Te rog să răspunzi cu «Detalii {reference[0]}» sau «Ce mașină este {appointment['registration']}?». "
               "Robotul trebuie să îți spună marca/modelul și lucrarea. Este doar un test; programarea rămâne neschimbată.")
    return dict(technician=dict(technician), appointment=dict(appointment), target=target,
                reference=reference[0], message=message, case_id='mechanic-info:'+str(technician_id))


def _existing(conn, test_id):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='mechanic_vehicle_info_tests'").fetchone():
        return None
    conn.row_factory = sqlite3.Row
    row = conn.execute('SELECT * FROM mechanic_vehicle_info_tests WHERE id=?', (test_id,)).fetchone()
    return dict(row) if row else None


async def send(db, technician_id, appointment_id, test_id, sender):
    if not re.fullmatch(r'[A-Za-z0-9_-]{10,100}', str(test_id)):
        raise ValueError('Identificator de test invalid.')
    plan = prepare(db, technician_id, appointment_id)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        previous = _existing(conn, test_id)
        if previous:
            if previous['technician_id'] != technician_id or previous['appointment_id'] != appointment_id:
                raise ValueError('Identificatorul aparține altui test.')
            return dict(test_id=test_id, status=previous['status'], duplicate=True)
        conn.execute('''CREATE TABLE IF NOT EXISTS mechanic_vehicle_info_tests(
            id TEXT PRIMARY KEY,technician_id INTEGER,appointment_id INTEGER,created_at TEXT,
            recipient TEXT,message TEXT,message_id TEXT,status TEXT,error_type TEXT)''')
        conn.execute('INSERT INTO mechanic_vehicle_info_tests VALUES(?,?,?,?,?,?,NULL,?,NULL)',
                     (test_id, technician_id, appointment_id, datetime.now(timezone.utc).isoformat(), plan['target'], plan['message'], 'sending'))
    try:
        result = await sender(plan)
        message_id = str(((result.get('messages') or [{}])[0]).get('id') or '')
        if not message_id:
            raise RuntimeError('Trimiterea nu are identificator Meta.')
        status = result.get('delivery_status') or 'accepted_by_meta'
    except Exception as exc:
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE mechanic_vehicle_info_tests SET status='send_unconfirmed',error_type=? WHERE id=?", (type(exc).__name__, test_id))
        return dict(test_id=test_id, status='send_unconfirmed', duplicate=False)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute('UPDATE mechanic_vehicle_info_tests SET message_id=?,status=? WHERE id=?', (message_id, status, test_id))
    return dict(test_id=test_id, status=status, duplicate=False)


def reply_context(db, technician_id, message_id):
    with closing(sqlite3.connect(db)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='mechanic_vehicle_info_tests'").fetchone():
            return None
        conn.row_factory = sqlite3.Row
        row = conn.execute('''SELECT a.* FROM mechanic_vehicle_info_tests t JOIN scheduler_appointments a ON a.id=t.appointment_id
            WHERE t.technician_id=? AND t.message_id=? AND a.technician_id=? AND a.status!='anulat' ''',
            (technician_id, message_id, technician_id)).fetchone()
    return dict(row) if row else None


def conversation(db, path, technician_id, test_id, receipts):
    with closing(sqlite3.connect(db)) as conn:
        record = _existing(conn, test_id)
    if not record or record['technician_id'] != technician_id:
        raise ValueError('Testul nu există pentru acest mecanic.')
    start = local_time(datetime.fromisoformat(record['created_at'])).replace(tzinfo=None, microsecond=0)
    messages = []
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                row = json.loads(line)
                if (not isinstance(row, dict) or row.get('case_id') != 'mechanic-info:'+str(technician_id)
                        or phone_key(row.get('phone')) != record['recipient']):
                    continue
                stamp = local_time(datetime.fromisoformat(row['timestamp'])).replace(tzinfo=None)
                if stamp >= start and row.get('direction') in {'robot', 'mechanic'}:
                    messages.append(dict(timestamp=row['timestamp'], direction=row['direction'], text=row.get('text') or ''))
            except (ValueError, KeyError, TypeError):
                continue
    actual_staff = [i for i, row in enumerate(messages) if row['direction'] == 'mechanic']
    reference = re.search(r'\bAPP-\d+\b', record['message'], re.I)
    answer_seen = bool(actual_staff and reference and any(row['direction'] == 'robot' and 'Programare:' in row['text'] and reference[0] in row['text']
                                           for row in messages[actual_staff[0]+1:]))
    status = record['status']
    latest = (receipts.get(record['message_id']) or {}).get('status')
    ranks = {'accepted_by_meta': 0, 'sent': 1, 'delivered': 2, 'read': 3}
    if latest in ranks and ranks[latest] >= ranks.get(status, -1) or latest == 'failed' and status not in {'delivered', 'read'}:
        status = latest
    return dict(test_id=test_id, technician_id=technician_id, appointment_id=record['appointment_id'],
                delivery_status=status, reply_received=bool(actual_staff), vehicle_answer_received=answer_seen,
                messages=messages)
