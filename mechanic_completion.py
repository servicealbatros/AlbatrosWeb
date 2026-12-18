"""A mechanic's GATA requests a fastening check; only its explicit reply completes work."""
from contextlib import closing
import hashlib
import json
import re
import sqlite3
import unicodedata


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS scheduler_completion_checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        appointment_id INTEGER NOT NULL,
        technician_id INTEGER NOT NULL,
        sender TEXT NOT NULL,
        source_message_id INTEGER NOT NULL,
        fingerprint TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'awaiting_confirmation',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        confirmed_at TEXT,
        confirmation_message TEXT,
        wheels_checked INTEGER NOT NULL DEFAULT 0,
        worked_parts_checked INTEGER NOT NULL DEFAULT 0)''')
    conn.execute('''CREATE UNIQUE INDEX IF NOT EXISTS idx_completion_check_pending
        ON scheduler_completion_checks(appointment_id) WHERE status='awaiting_confirmation' ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_completion_check_history ON scheduler_completion_checks(appointment_id,id)')


def fingerprint(row):
    keys = ('id', 'technician_id', 'registration', 'job_number', 'operations', 'status',
            'start_at', 'end_at', 'source', 'dsm_appointment_id', 'updated_at', 'completion_note')
    return hashlib.sha256(json.dumps({key: row[key] for key in keys}, sort_keys=True).encode()).hexdigest()


def confirmation_id(text):
    text = ''.join(c for c in unicodedata.normalize('NFKD', str(text).lower())
                   if not unicodedata.combining(c)).strip()
    match = re.fullmatch(r'confirm(?: verificarile)?\s+v\s*-?\s*([1-9]\d{0,18})[.!]?', text)
    if match and int(match[1]) <= 9223372036854775807:
        return int(match[1])
    return None


def is_yes(text):
    return bool(re.fullmatch(r'\s*da[.!]?\s*', str(text), re.I))


def question(check, appointment):
    label = ' · '.join(str(appointment.get(key) or '') for key in ('registration', 'job_number')).strip(' ·')
    return (f'Înainte să marchez GATA: {label}.\n'
            'Ai verificat strângerea roților și strângerea tuturor pieselor și prinderilor la care ai intervenit?\n'
            'Efectuează ambele verificări, apoi răspunde DA.\n'
            f'Dacă ai mai multe mașini în așteptare, folosește CONFIRM V-{check["id"]}.\n'
            'Până la confirmare, mașina nu apare GATA. Confirmarea este valabilă 30 de minute.')


def _finish_check(conn, check, status):
    conn.execute('UPDATE scheduler_completion_checks SET status=? WHERE id=?', (status, check['id']))
    conn.execute('''UPDATE scheduler_mechanic_messages SET status=?,updated_at=CURRENT_TIMESTAMP
                    WHERE id=? AND status='awaiting_safety_confirmation' ''',
                 (status, check['source_message_id']))


def request_check(db, appointment_id, technician_id, sender, text, beta_test=False):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        row = conn.execute('SELECT * FROM scheduler_appointments WHERE id=?', (appointment_id,)).fetchone()
        if (not row or row['status'] == 'anulat' or row['source'] == 'yard_capacity_exercise'
                or int(row['technician_id'] or 0) != technician_id):
            raise ValueError('Programarea s-a schimbat. Verifică mașina și mecanicul repartizat.')
        latest = conn.execute('SELECT status FROM scheduler_completion_checks WHERE appointment_id=? ORDER BY id DESC LIMIT 1',
                              (appointment_id,)).fetchone()
        # Billing/administrative closure is not the mechanic's fastening confirmation.
        if row['status'] == 'finalizat' and (not latest or latest['status'] == 'confirmed'):
            return {'status': 'already_completed', 'appointment': dict(row)}
        snapshot = fingerprint(row)
        previous = conn.execute('''SELECT *,created_at>=datetime('now','-30 minutes') AS fresh
            FROM scheduler_completion_checks WHERE appointment_id=? AND status='awaiting_confirmation' ''',
            (appointment_id,)).fetchone()
        if previous:
            if (previous['sender'] == sender and previous['technician_id'] == technician_id
                    and previous['fingerprint'] == snapshot and previous['fresh']):
                return {'status': 'pending', 'check': dict(previous), 'appointment': dict(row)}
            _finish_check(conn, previous, 'superseded')
        source_id = conn.execute('''INSERT INTO scheduler_mechanic_messages
            (technician_id,appointment_id,sender,message,action,status,is_beta_test)
            VALUES(?,?,?,?,'completion_requested','awaiting_safety_confirmation',?)''',
            (technician_id, appointment_id, sender, text, int(beta_test))).lastrowid
        ident = conn.execute('''INSERT INTO scheduler_completion_checks
            (appointment_id,technician_id,sender,source_message_id,fingerprint) VALUES(?,?,?,?,?)''',
            (appointment_id, technician_id, sender, source_id, snapshot)).lastrowid
        return {'status': 'pending', 'check': {'id': ident}, 'appointment': dict(row)}


def pending_for_sender(db, sender, technician_id=None):
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        return [dict(row) for row in conn.execute('''SELECT c.*,a.registration,a.job_number,
            c.created_at>=datetime('now','-30 minutes') AS fresh
            FROM scheduler_completion_checks c JOIN scheduler_appointments a ON a.id=c.appointment_id
            WHERE c.sender=? AND c.status='awaiting_confirmation'
              AND (? IS NULL OR c.technician_id=?) ORDER BY c.id DESC''',
            (sender, technician_id, technician_id))]


def confirm_check(db, ident, sender, text, technician_id=None, beta_test=False):
    yes = is_yes(text)
    if not yes and (ident is None or confirmation_id(text) != ident):
        raise ValueError('Confirmă explicit ambele verificări folosind codul primit.')
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        if yes:
            # Resolve and confirm in the same transaction, so DA cannot race a
            # second question or accidentally select a different pending job.
            pending = conn.execute('''SELECT id FROM scheduler_completion_checks
                WHERE sender=? AND status='awaiting_confirmation' ''', (sender,)).fetchall()
            if not pending:
                return {'status': 'no_pending'}
            if len(pending) != 1:
                return {'status': 'ambiguous'}
            if ident is not None and ident != pending[0]['id']:
                return {'status': 'stale'}
            ident = pending[0]['id']
        check = conn.execute('''SELECT *,created_at>=datetime('now','-30 minutes') AS fresh
            FROM scheduler_completion_checks WHERE id=? AND sender=?''', (ident, sender)).fetchone()
        if not check or (technician_id is None and not beta_test) or (
                technician_id is not None and technician_id != check['technician_id']):
            raise ValueError('Nu există o verificare cerută acestui mecanic pentru codul primit.')
        if check['status'] != 'awaiting_confirmation':
            return {'status': 'already_processed'}
        row = conn.execute('SELECT * FROM scheduler_appointments WHERE id=?', (check['appointment_id'],)).fetchone()
        if not check['fresh']:
            _finish_check(conn, check, 'expired')
            return {'status': 'expired'}
        if (not row or fingerprint(row) != check['fingerprint']
                or row['status'] == 'anulat'
                or row['source'] == 'yard_capacity_exercise'
                or int(row['technician_id'] or 0) != check['technician_id']):
            _finish_check(conn, check, 'stale')
            return {'status': 'stale'}
        note = 'GATA — mecanicul a confirmat verificarea strângerii roților și a pieselor/prinderilor la care a intervenit.'
        conn.execute('''UPDATE scheduler_appointments SET status='finalizat',completion_note=?,
            updated_at=CURRENT_TIMESTAMP WHERE id=?''', (note, row['id']))
        conn.execute('''UPDATE scheduler_completion_checks SET status='confirmed',
            confirmed_at=CURRENT_TIMESTAMP,confirmation_message=?,wheels_checked=1,worked_parts_checked=1
            WHERE id=?''', (text, ident))
        conn.execute('''UPDATE scheduler_mechanic_messages SET status='safety_confirmed',updated_at=CURRENT_TIMESTAMP
            WHERE id=?''', (check['source_message_id'],))
        conn.execute('''UPDATE scheduler_mechanic_messages SET status='resolved_completed',updated_at=CURRENT_TIMESTAMP
            WHERE appointment_id=? AND status='awaiting_duration' ''', (row['id'],))
        conn.execute('''UPDATE scheduler_notifications SET status='superseded',auto_send_after=NULL
            WHERE appointment_id=? AND status IN ('pending_review','failed')''', (row['id'],))
        conn.execute('''INSERT INTO scheduler_mechanic_messages
            (technician_id,appointment_id,sender,message,action,status,is_beta_test)
            VALUES(?,?,?,?,'completed','processed',?)''',
            (check['technician_id'], row['id'], sender, note + ' ' + text, int(beta_test)))
        return {'status': 'confirmed', 'appointment': dict(row)}
