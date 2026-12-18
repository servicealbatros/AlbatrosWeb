"""Move finished request cards out of the work queue; retain all business records."""
from contextlib import closing
from datetime import datetime
import sqlite3

TERMINAL=frozenset({'anulat','cancelled','canceled','programat','scheduled','rezolvat','resolved','finalizat','completed'})


def status(value):return str(value or '').strip().lower()


def schema(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS request_archive(request_id INTEGER PRIMARY KEY,archived_at TEXT DEFAULT CURRENT_TIMESTAMP)')
    conn.execute('''CREATE TABLE IF NOT EXISTS request_archive_restores(
        request_id INTEGER PRIMARY KEY,status_at_restore TEXT NOT NULL,restored_at TEXT DEFAULT CURRENT_TIMESTAMP)''')


def candidates(conn,before='9999-12-31',*,automatic=False):
    datetime.strptime(before,'%Y-%m-%d')
    schema(conn);conn.row_factory=sqlite3.Row
    rows=conn.execute('''SELECT s.*,r.status_at_restore AS archive_restored_status FROM service_requests s LEFT JOIN request_archive a ON a.request_id=s.id
        LEFT JOIN request_archive_restores r ON r.request_id=s.id
        WHERE a.request_id IS NULL AND (s.created_at<? OR ?=1)
        AND (?=0 OR r.request_id IS NULL OR lower(trim(COALESCE(s.status,'')))!=r.status_at_restore)
        ORDER BY s.id DESC''',(before,int(automatic),int(automatic))).fetchall()
    return [dict(row) for row in rows if status(row['status']) in TERMINAL]


def archive(conn,ids=None,*,before='9999-12-31',automatic=False):
    selected=None if ids is None else {int(i) for i in ids}
    rows=[row for row in candidates(conn,before,automatic=automatic) if selected is None or row['id'] in selected]
    conn.executemany('INSERT OR IGNORE INTO request_archive(request_id) VALUES(?)',[(row['id'],) for row in rows])
    conn.executemany('DELETE FROM request_archive_restores WHERE request_id=?',[(row['id'],) for row in rows])
    return rows


def synchronize(db):
    with closing(sqlite3.connect(db)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        conn.execute('''DELETE FROM request_archive_restores WHERE EXISTS(
            SELECT 1 FROM service_requests s WHERE s.id=request_archive_restores.request_id
            AND lower(trim(COALESCE(s.status,'')))!=request_archive_restores.status_at_restore)''')
        rows=archive(conn,automatic=True)
    return dict(archived_ids=[row['id'] for row in rows],archived=len(rows))


def restore(conn,ident):
    schema(conn)
    row=conn.execute('SELECT status FROM service_requests WHERE id=?',(ident,)).fetchone()
    if not row:raise ValueError('Cererea nu există.')
    conn.execute('DELETE FROM request_archive WHERE request_id=?',(ident,))
    conn.execute('''INSERT INTO request_archive_restores(request_id,status_at_restore) VALUES(?,?)
        ON CONFLICT(request_id) DO UPDATE SET status_at_restore=excluded.status_at_restore,restored_at=CURRENT_TIMESTAMP''',
        (ident,status(row[0])))
