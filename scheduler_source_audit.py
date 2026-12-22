"""Compare a freshly read DSM day with local bookings, without changing either."""
from datetime import datetime
from contextlib import closing
import sqlite3


def include_linked_local(db, local, native):
    """Include exact native identities even when locally cancelled or moved away."""
    ids = sorted({str(r.get('dsm_native_appointment_id')) for r in native
                  if str(r.get('dsm_native_appointment_id') or '').isdigit()})
    if not ids:
        return local
    result = {r['id']: r for r in local}
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        for offset in range(0,len(ids),200):
            chunk=ids[offset:offset+200]
            fields='id,registration,job_number,start_at,end_at,status,source,continued_from_id,technician_id,dsm_appointment_id,dsm_native_appointment_id'
            for row in conn.execute('SELECT '+fields+' FROM scheduler_appointments WHERE dsm_native_appointment_id IN ('+','.join('?' for _ in chunk)+')',chunk):
                result.setdefault(row['id'],dict(row))
    return list(result.values())


def build(day, native, local, technicians):
    names = {int(t['id']): t['name'] for t in technicians}
    def public_native(row):
        return dict(code=row['dsm_appointment_id'], native_id=row.get('dsm_native_appointment_id'),
                    mechanic=row.get('mechanic'), registration=row.get('registration'),
                    start_at=row['start_at'], end_at=row['end_at'])
    by_id = {str(r.get('dsm_native_appointment_id')): r for r in native
             if str(r.get('dsm_native_appointment_id') or '').isdigit()}
    by_code = {str(r['dsm_appointment_id']).split('@')[0]: r for r in native}
    differences = []
    for row in local:
        match = by_id.get(str(row.get('dsm_native_appointment_id') or ''))
        match = match or by_code.get(str(row.get('dsm_appointment_id') or '').split('@')[0])
        local_summary = {k: row.get(k) for k in ('id','registration','job_number','start_at','end_at','status','source','continued_from_id','recheck_open')}
        local_summary['mechanic'] = names.get(row.get('technician_id'))
        if match:
            if row.get('status') == 'anulat':
                differences.append(dict(kind='locally_cancelled_native_booking',local=local_summary,native=public_native(match)))
                continue
            same_time = all(datetime.fromisoformat(str(row[k])) == datetime.fromisoformat(str(match[k])) for k in ('start_at','end_at'))
            same_mechanic = str(local_summary['mechanic'] or '').casefold() == str(match.get('mechanic') or '').casefold()
            if same_time and same_mechanic:
                continue
            differences.append(dict(kind='local_assignment_differs', local=local_summary,native=public_native(match)))
        else:
            differences.append(dict(kind='local_continuation' if row.get('continued_from_id') else
                                    'local_recheck' if row.get('recheck_open') else
                                    'local_booking' if not row.get('dsm_appointment_id') else 'not_in_native_day',
                                    local=local_summary))
    overlaps = []
    for i, row in enumerate(native):
        for other in native[i+1:]:
            if (row.get('status') != 'anulat' and other.get('status') != 'anulat'
                    and row.get('dsm_resource_id') and row.get('dsm_resource_id') == other.get('dsm_resource_id')
                    and row['start_at'] < other['end_at'] and other['start_at'] < row['end_at']):
                overlaps.append([public_native(row), public_native(other)])
    return dict(ok=True,date=day,native_appointments=[public_native(r) for r in native],
                native_overlaps=overlaps,local_differences=differences,dsm_read_only=True)
