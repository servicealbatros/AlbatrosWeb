"""Repair one recheck booking and only the native bookings its legacy cascade displaced."""
import hashlib
import json
import re
import sqlite3
from datetime import datetime

from mechanic_schedule_clock import local_time
from vehicle_ready import connection
from vehicle_recheck import active, free_slot, latest_open


def stamp(value):
    return local_time(datetime.fromisoformat(value)).replace(tzinfo=None).isoformat(timespec='minutes')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def fit(db, ident, data, native_rows, actor):
    from dsm_schedule_sync import _fold
    day=datetime.fromisoformat(data.get('date') or '').date()
    if day.isoformat()!=data['date'] or day.weekday()>=5:
        raise ValueError('Alege o zi lucrătoare exactă.')
    if type(data.get('minutes',30)) is not int or data.get('minutes',30) not in (15,30,60):
        raise ValueError('Durata reverificării trebuie să fie 15, 30 sau 60 de minute.')
    if type(data.get('apply',False)) is not bool:
        raise ValueError('Acțiune invalidă.')
    minutes=data.get('minutes',30);apply=data.get('apply',False)
    key=data.get('request_key') or ''
    intent=dict(appointment_id=ident,date=day.isoformat(),minutes=minutes,expected_plan_hash=data.get('expected_plan_hash'))
    if apply and not re.fullmatch('[a-f0-9]{32}',key):
        raise ValueError('Lipsește identificatorul unic al corecției.')
    with connection(db) as conn:
        conn.row_factory=sqlite3.Row
        conn.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
        if apply and conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_recheck_slot_repairs'").fetchone():
            previous=conn.execute('SELECT * FROM vehicle_recheck_slot_repairs WHERE request_key=?',(key,)).fetchone()
            if previous:
                if previous['actor']!=actor or previous['intent_hash']!=digest(intent):
                    raise ValueError('Identificatorul a fost folosit pentru o altă corecție.')
                return json.loads(previous['result_json'])
        row=conn.execute('SELECT * FROM scheduler_appointments WHERE id=?',(ident,)).fetchone()
        check=latest_open(conn,ident) if row else None
        if not check or row['status'] in {'anulat','finalizat'} or row['start_at'][:10]!=day.isoformat():
            raise ValueError('Programarea nu este o reverificare activă în ziua selectată.')
        tech=conn.execute('SELECT * FROM scheduler_technicians WHERE id=? AND active=1',(row['technician_id'],)).fetchone()
        if not tech:raise ValueError('Mecanicul nu este disponibil.')
        native=[r for r in native_rows if _fold(r.get('mechanic') or '')==_fold(tech['name'])]
        codes=[r['dsm_appointment_id'] for r in native]
        if len(set(codes))!=len(codes):raise ValueError('Programări DSM duplicate.')
        repairs=[];busy=[];notification_ids=[]
        # A partial/incorrect source snapshot must not turn displaced bookings into free time.
        cached=conn.execute('''SELECT dsm_appointment_id FROM scheduler_appointments
            WHERE technician_id=? AND source='dsm_schedule_readonly' AND status NOT IN ('anulat','finalizat')
            AND substr(dsm_original_start_at,1,10)=?''',(tech['id'],day.isoformat())).fetchall()
        if any(r['dsm_appointment_id'] not in codes for r in cached):
            raise ValueError('Nu pot confirma toate programările cunoscute în snapshotul DSM curent.')
        for item in native:
            start,end=stamp(item['start_at']),stamp(item['end_at'])
            if start[:10]!=day.isoformat() or end<=start:
                raise ValueError('Snapshot DSM invalid pentru ziua selectată.')
            matches=conn.execute('SELECT * FROM scheduler_appointments WHERE dsm_appointment_id=?',(item['dsm_appointment_id'],)).fetchall()
            if len(matches)!=1:raise ValueError('Identitatea programării DSM nu este unică în calendar.')
            booking=matches[0]
            if booking['id']==ident:continue
            busy.append((datetime.fromisoformat(start),datetime.fromisoformat(end)))
            if booking['technician_id']!=tech['id'] or booking['source']!='dsm_schedule_readonly' or booking['status']!='programat' or active(conn,booking['id']):
                raise ValueError('O programare DSM are o modificare locală ce necesită verificare.')
            if (stamp(booking['start_at']),stamp(booking['end_at']))==(start,end):continue
            if (stamp(booking['dsm_original_start_at']),stamp(booking['dsm_original_end_at']))!=(start,end):
                raise ValueError('Orele inițiale nu coincid cu programarea DSM curentă.')
            old=datetime.fromisoformat(start).strftime('%d.%m.%Y la %H:%M')
            moved=datetime.fromisoformat(booking['start_at']).strftime('%d.%m.%Y la %H:%M')
            evidence=conn.execute('''SELECT id,message,status FROM scheduler_notifications
                WHERE appointment_id=? AND created_at=?''',(booking['id'],row['created_at'])).fetchall()
            exact=[n for n in evidence if f'stabilită inițial pentru {old}' in n['message'] and f'se mută la {moved}' in n['message']]
            if len(exact)!=1:
                raise ValueError('Nu există dovadă exactă că revenirea a decalat această programare.')
            notification_ids.append(exact[0]['id'])
            repairs.append(dict(appointment_id=booking['id'],previous_start_at=booking['start_at'],
                previous_end_at=booking['end_at'],start_at=start,end_at=end,previous_notice_status=exact[0]['status']))
        excluded=(ident,*(r['appointment_id'] for r in repairs))
        other=[r for r in conn.execute("SELECT id,start_at,end_at FROM scheduler_appointments WHERE technician_id=? AND status!='anulat'",(tech['id'],)) if r['id'] not in excluded]
        for repair in repairs:
            if any(stamp(r['start_at'])<repair['end_at'] and stamp(r['end_at'])>repair['start_at'] for r in other):
                raise ValueError('Restabilirea orelor DSM ar suprapune o altă programare. Calendarul a fost păstrat.')
        cursor=datetime.combine(day,datetime.strptime(tech['work_start'] or '08:30','%H:%M').time())
        start,end=free_slot(conn,dict(tech),cursor,exclude=excluded,
                            minutes=minutes,days=1,extra_busy=busy)
        plan=dict(appointment_id=ident,recheck_id=check['id'],date=day.isoformat(),technician_id=tech['id'],
            previous_start_at=row['start_at'],previous_end_at=row['end_at'],
            start_at=start.isoformat(timespec='minutes'),end_at=end.isoformat(timespec='minutes'),
            minutes=minutes,restored=repairs)
        calendar=[tuple(r) for r in conn.execute('''SELECT id,start_at,end_at,status,source,technician_id
            FROM scheduler_appointments WHERE technician_id=? ORDER BY id''',(tech['id'],))]
        plan_hash=digest(dict(plan=plan,calendar=calendar,native=sorted((r['dsm_appointment_id'],stamp(r['start_at']),stamp(r['end_at'])) for r in native)))
        result=dict(ok=True,applied=apply,plan=plan,plan_hash=plan_hash)
        if not apply:return result
        if data.get('expected_plan_hash')!=plan_hash:
            raise ValueError('Calendarul s-a modificat. Reia previzualizarea înainte de corecție.')
        conn.execute('''CREATE TABLE IF NOT EXISTS vehicle_recheck_slot_repairs (
            id INTEGER PRIMARY KEY,request_key TEXT NOT NULL UNIQUE,actor TEXT NOT NULL,intent_hash TEXT NOT NULL,
            result_json TEXT NOT NULL,before_json TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        before=[dict(row)]+[dict(conn.execute('SELECT * FROM scheduler_appointments WHERE id=?',(r['appointment_id'],)).fetchone()) for r in repairs]
        for item in [*repairs,dict(appointment_id=ident,start_at=plan['start_at'],end_at=plan['end_at'])]:
            hours=(datetime.fromisoformat(item['end_at'])-datetime.fromisoformat(item['start_at'])).total_seconds()/3600
            conn.execute('''UPDATE scheduler_appointments SET start_at=?,end_at=?,estimated_hours=?,
                updated_at=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?''',
                (item['start_at'],item['end_at'],hours,item['appointment_id']))
        for notification in notification_ids:
            conn.execute("UPDATE scheduler_notifications SET status='superseded' WHERE id=? AND status IN ('pending_review','needs_review')",(notification,))
        conn.execute('UPDATE vehicle_rechecks SET scheduled_start_at=?,scheduled_end_at=? WHERE id=?',
            (plan['start_at'],plan['end_at'],check['id']))
        conn.execute('''INSERT INTO vehicle_recheck_slot_repairs(request_key,actor,intent_hash,result_json,before_json)
            VALUES(?,?,?,?,?)''',(key,actor,digest(intent),json.dumps(result),json.dumps(before)))
        return result
