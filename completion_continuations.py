"""Retire unused continuation slots after an evidenced mechanic completion.

Keep the completed booking and its inspection, other jobs on the same car,
active engineer returns, work underway, and changes made after completion.
"""
import json
import re
import sqlite3


def plan(conn, ident):
    from vehicle_recheck import ancestors, latest_open
    anchor = conn.execute('SELECT * FROM scheduler_appointments WHERE id=?', (ident,)).fetchone()
    check = conn.execute('''SELECT * FROM scheduler_completion_checks
        WHERE appointment_id=? ORDER BY id DESC LIMIT 1''', (ident,)).fetchone()
    if (not anchor or anchor['status'] != 'finalizat' or not check
            or check['status'] != 'confirmed' or not check['confirmed_at']
            or not check['wheels_checked'] or not check['worked_parts_checked']):
        raise ValueError('Lipsește finalizarea cu verificările mecanicului confirmate.')
    # Native billing/import status or a note alone must never retire another slot.
    if not conn.execute('''SELECT 1 FROM scheduler_mechanic_messages
            WHERE appointment_id=? AND action='completed' AND status='processed'
              AND datetime(created_at)>=datetime(?) LIMIT 1''', (ident, check['confirmed_at'])).fetchone():
        raise ValueError('Lipsește dovada finalizării mecanicului.')
    chain = ancestors(conn, ident)
    family = conn.execute('''WITH RECURSIVE family(id) AS (
        SELECT ? UNION SELECT a.id FROM scheduler_appointments a JOIN family f ON a.continued_from_id=f.id)
        SELECT a.* FROM scheduler_appointments a JOIN family f ON a.id=f.id ORDER BY a.id''', (chain[-1],)).fetchall()
    plate = lambda value: re.sub('[^A-Z0-9]', '', str(value or '').upper())
    rows = []
    for row in family:
        if (row['id'] == ident or not row['continued_from_id'] or row['status'] != 'programat'
                or row['source'] not in {'albatros_safe_local', 'local_schedule_override', 'recheck_gap_continuation'}
                or row['dsm_appointment_id'] or row['technician_id'] != anchor['technician_id']
                or not plate(anchor['registration']) or plate(row['registration']) != plate(anchor['registration'])
                or not str(anchor['job_number'] or '').strip() or row['job_number'] != anchor['job_number']
                or latest_open(conn, row['id'])):
            continue
        # A later edit or reply may represent new work; leave it for the adviser.
        if conn.execute('''SELECT 1 WHERE julianday(?)>julianday(?)
                OR EXISTS(SELECT 1 FROM scheduler_mechanic_messages WHERE appointment_id=? AND julianday(created_at)>julianday(?))
                OR EXISTS(SELECT 1 FROM scheduler_completion_checks WHERE appointment_id=? AND status='awaiting_confirmation')''',
                (row['updated_at'], check['confirmed_at'], row['id'], check['confirmed_at'], row['id'])).fetchone():
            continue
        rows.append({key: row[key] for key in ('id', 'status', 'source', 'start_at', 'end_at', 'updated_at', 'technician_id')})
    return dict(appointment_id=ident, completed_at=check['confirmed_at'],
                anchor_updated_at=anchor['updated_at'], continuations=rows)


def retire(conn, preview, actor):
    current = plan(conn, preview['appointment_id'])
    if current != preview:
        raise ValueError('Calendarul s-a modificat. Reia verificarea continuărilor.')
    conn.execute('''CREATE TABLE IF NOT EXISTS scheduler_completion_retirements (
        id INTEGER PRIMARY KEY, completed_appointment_id INTEGER NOT NULL,
        appointment_id INTEGER NOT NULL, actor TEXT NOT NULL, before_json TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    ids = []
    for row in current['continuations']:
        conn.execute('''INSERT INTO scheduler_completion_retirements
            (completed_appointment_id,appointment_id,actor,before_json) VALUES(?,?,?,?)''',
            (current['appointment_id'], row['id'], actor, json.dumps(row)))
        conn.execute("UPDATE scheduler_appointments SET status='anulat',updated_at=CURRENT_TIMESTAMP WHERE id=?", (row['id'],))
        conn.execute('''UPDATE scheduler_notifications SET status='superseded',auto_send_after=NULL
            WHERE appointment_id=? AND status IN ('pending_review','failed')''', (row['id'],))
        ids.append(row['id'])
    return dict(ok=True, completed_appointment_id=current['appointment_id'], retired_ids=ids)


def repair(db, ident, data, actor):
    from vehicle_ready import connection
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE' if data.get('apply') else 'BEGIN')
        preview = plan(conn, ident)
        if not data.get('apply'):
            return dict(ok=True, applied=False, plan=preview)
        if data.get('expected_plan') != preview:
            raise ValueError('Calendarul s-a modificat. Reia verificarea continuărilor.')
        return dict(retire(conn, preview, actor), applied=True)
