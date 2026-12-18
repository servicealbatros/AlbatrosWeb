"""Reconcile native appointment identity and daily slices inside one import transaction."""
import json
from datetime import datetime

MANAGED = {'dsm_schedule_readonly', 'dsm_readonly_import', 'mechanic_takeover', 'local_schedule_override'}


def base(code):
    return str(code or '').split('@', 1)[0]


def stamp(value):
    return datetime.fromisoformat(str(value)).isoformat(timespec='minutes')


def covers_day(row, day):
    opening = datetime.fromisoformat(day+'T08:30')
    closing = datetime.fromisoformat(day+'T17:00')
    return max(datetime.fromisoformat(row.get('original_start_at') or row['start_at']),opening) < min(
        datetime.fromisoformat(row.get('original_end_at') or row['end_at']),closing)


def initialize(conn, rows, dates):
    columns = {r[1] for r in conn.execute('PRAGMA table_info(scheduler_appointments)')}
    if 'dsm_source_snapshot_json' not in columns:
        conn.execute('ALTER TABLE scheduler_appointments ADD COLUMN dsm_source_snapshot_json TEXT')
    conn.execute('''CREATE TABLE IF NOT EXISTS scheduler_dsm_import_changes (
        id INTEGER PRIMARY KEY, appointment_id INTEGER NOT NULL, reason TEXT NOT NULL,
        before_json TEXT NOT NULL, after_json TEXT NOT NULL,
        changed_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
    desired = {str(r.get('dsm_appointment_id') or '') for r in rows}
    if '' in desired or len(desired) != len(rows):
        raise ValueError('Snapshot DSM incomplet sau cu programări duplicate.')
    originals = {}
    for row in rows:
        if stamp(row['end_at']) <= stamp(row['start_at']):
            raise ValueError('Interval DSM invalid; importul a fost oprit.')
        if dates is not None and str(row['start_at'])[:10] not in dates:
            raise ValueError('Snapshotul DSM conține o zi în afara intervalului citit.')
        identity = base(row['dsm_appointment_id'])
        original = (stamp(row.get('original_start_at') or row['start_at']),
                    stamp(row.get('original_end_at') or row['end_at']),str(row.get('dsm_resource_id') or ''))
        if identity in originals and originals[identity] != original:
            raise ValueError('Programarea DSM s-a modificat în timpul citirii; reia importul.')
        originals[identity] = original
    return dict(desired=desired, roots={base(k) for k in desired},
                native={str(r.get('dsm_native_appointment_id')) for r in rows if str(r.get('dsm_native_appointment_id') or '').isdigit()},
                kept=set(), retired=[], dates=dates, rows=rows,
                read_dates=set(dates) if dates is not None else {str(r['start_at'])[:10] for r in rows})


def existing(conn, row, state):
    code = str(row['dsm_appointment_id'])
    found = conn.execute('SELECT * FROM scheduler_appointments WHERE dsm_appointment_id=?', (code,)).fetchone()
    if found:
        state['kept'].add(found['id'])
        return dict(found)
    native = str(row.get('dsm_native_appointment_id') or '')
    options = [dict(r) for r in conn.execute('''SELECT * FROM scheduler_appointments
        WHERE dsm_appointment_id IS NOT NULL AND source IN ('dsm_schedule_readonly','dsm_readonly_import','mechanic_takeover','local_schedule_override')''')
        if r['id'] not in state['kept'] and r['dsm_appointment_id'] not in state['desired']
        and not (str(r['start_at'])[:10] not in state['read_dates'] and covers_day(row,str(r['start_at'])[:10]))
        and (base(r['dsm_appointment_id']) == base(code)
             or native.isdigit() and str(r['dsm_native_appointment_id'] or '') == native)]
    if not options:
        return None
    found = min(options, key=lambda r: (str(r['start_at'])[:10] != str(row['start_at'])[:10], r['id']))
    audit(conn, found, {'dsm_appointment_id': code}, 'native_appointment_identity')
    conn.execute('UPDATE scheduler_appointments SET dsm_appointment_id=? WHERE id=?', (code, found['id']))
    state['kept'].add(found['id'])
    return found


def source(row, technician_id):
    return dict(technician_id=technician_id, resource_id=str(row.get('dsm_resource_id') or ''),
                start_at=stamp(row.get('original_start_at') or row['start_at']),
                end_at=stamp(row.get('original_end_at') or row['end_at']),
                operations=str(row.get('operations') or 'Programare DSM'), status=row.get('status') or 'programat')


def follows_native(existing, row, native, protected):
    if existing['status'] == 'finalizat':
        return False
    previous = json.loads(existing.get('dsm_source_snapshot_json') or 'null')
    if existing['status'] == 'anulat':
        return previous is not None and previous != native
    trusted = 'dsm_resource_id' in row
    if previous is not None:
        # Stable DSM data preserves local balancing and a communicated assignment.
        return previous != native if trusted else not protected
    if trusted and existing['source'] in {'dsm_schedule_readonly', 'dsm_readonly_import'}:
        return True
    if trusted and existing['source'] in {'mechanic_takeover', 'local_schedule_override'}:
        # Legacy local takeovers have no original DSM mechanic. Only a proven
        # change of native time/work can override them on the first new import.
        return (stamp(existing.get('dsm_original_start_at') or existing['start_at']) != native['start_at']
                or stamp(existing.get('dsm_original_end_at') or existing['end_at']) != native['end_at']
                or str(existing.get('dsm_original_operations') or existing['operations']) != native['operations'])
    return not protected


def audit(conn, previous, changes, reason):
    keys = ('technician_id','start_at','end_at','status','source','dsm_appointment_id')
    before = {k: previous.get(k) for k in keys}
    after = {**before, **{k: v for k,v in changes.items() if k in keys}}
    if before != after:
        conn.execute('INSERT INTO scheduler_dsm_import_changes(appointment_id,reason,before_json,after_json) VALUES (?,?,?,?)',
                     (previous['id'], reason, json.dumps(before), json.dumps(after)))


def retire(conn, row, reason, state):
    from vehicle_recheck import active as active_recheck
    if active_recheck(conn, row['id']):
        return
    if row['status'] in {'anulat','finalizat'}:
        return
    audit(conn, row, {'status':'anulat'}, reason)
    native = json.loads(row.get('dsm_source_snapshot_json') or '{}')
    native['retired_by_import'] = True
    conn.execute("UPDATE scheduler_appointments SET status='anulat',dsm_source_snapshot_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(native),row['id']))
    state['retired'].append(row['id'])


def retire_children(conn, ident, state):
    for child in conn.execute("SELECT * FROM scheduler_appointments WHERE source='dsm_capacity_split_local' AND continued_from_id=?", (ident,)).fetchall():
        retire(conn, dict(child), 'superseded_local_split_after_dsm_edit', state)


def finish(conn, state):
    for raw in conn.execute('SELECT * FROM scheduler_appointments WHERE dsm_appointment_id IS NOT NULL').fetchall():
        row = dict(raw)
        if row['id'] in state['kept'] or row['source'] not in MANAGED:
            continue
        same = (base(row['dsm_appointment_id']) in state['roots']
                or str(row.get('dsm_native_appointment_id') or '') in state['native'])
        if same and str(row['start_at'])[:10] not in state['read_dates']:
            related = [r for r in state['rows'] if base(r['dsm_appointment_id']) == base(row['dsm_appointment_id'])
                       or str(r.get('dsm_native_appointment_id') or '') == str(row.get('dsm_native_appointment_id') or '') and str(r.get('dsm_native_appointment_id') or '').isdigit()]
            if any(covers_day(r,str(row['start_at'])[:10]) for r in related):
                same = False  # A single-day read must retain other valid daily slices.
        missing = (state['dates'] is not None and str(row['start_at'])[:10] in state['dates']
                   and row['source'] in {'dsm_schedule_readonly','dsm_readonly_import'})
        if same or missing:
            if same and row.get('request_id'):
                targets = [dict(r) for r in conn.execute('SELECT * FROM scheduler_appointments WHERE status NOT IN (?,?)',('anulat','finalizat'))
                           if r['id'] in state['kept'] and (base(r['dsm_appointment_id']) == base(row['dsm_appointment_id'])
                              or str(row.get('dsm_native_appointment_id') or '').isdigit() and str(r['dsm_native_appointment_id'] or '') == str(row['dsm_native_appointment_id']))]
                if any(r['request_id'] not in (None,row['request_id']) for r in targets):
                    raise ValueError('Programarea DSM este legată de cereri diferite; verificare necesară.')
                if targets and not any(r['request_id'] for r in targets):
                    target = min(targets,key=lambda r:(r['start_at'],r['id']))
                    conn.execute('UPDATE scheduler_appointments SET request_id=? WHERE id=?',(row['request_id'],target['id']))
            retire(conn, row, 'superseded_dsm_day_slice' if same else 'absent_from_complete_dsm_snapshot', state)
            retire_children(conn, row['id'], state)
