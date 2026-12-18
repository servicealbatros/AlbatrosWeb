import gc
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from scheduler import init_scheduler_db
from vehicle_ready import connection
from recheck_slot_repair import fit


class SlotRepairTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.addCleanup(gc.collect)
        self.db=Path(self.tmp.name)/'test.db';init_scheduler_db(self.db)
        with connection(self.db) as c:
            c.execute("INSERT INTO scheduler_technicians(id,name,work_start,work_end) VALUES(77,'TEO','08:30','17:00')")
            c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,operations,estimated_hours)
                VALUES(1,77,'2026-12-17T10:00','2026-12-17T16:00','neterminat','Lucrare',6)''')
            c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,operations,
                estimated_hours,continued_from_id,created_at)
                VALUES(2,77,'2026-12-21T08:30','2026-12-21T17:00','programat','Continuare',8.5,1,'2026-12-18 15:08:31')''')
            c.execute('''INSERT INTO vehicle_rechecks(appointment_id,request_key,actor,engineer_name,reason,message,
                previous_appointment_json) VALUES(1,?,'engineer','Inginer','Zgomot','Reverificare','{}')''',('a'*32,))
        self.native=[dict(dsm_appointment_id='APP-20',mechanic='Teo',start_at='2026-12-21T08:30',end_at='2026-12-21T09:30'),
                     dict(dsm_appointment_id='APP-21',mechanic='Teo',start_at='2026-12-21T09:30',end_at='2026-12-21T16:30')]
        with connection(self.db) as c:
            for ident,start,end in ((20,'2026-12-28T15:30','2026-12-28T16:30'),(21,'2026-12-29T08:30','2026-12-29T15:30')):
                native=self.native[ident-20]
                c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,operations,
                    estimated_hours,source,dsm_appointment_id,dsm_original_start_at,dsm_original_end_at)
                    VALUES(?,77,?,?,'programat','Lucrare DSM',1,'dsm_schedule_readonly',?,?,?)''',
                    (ident,start,end,native['dsm_appointment_id'],native['start_at'],native['end_at']))
                old='21.12.2026 la '+native['start_at'][11:]
                moved=('28.12.2026 la 15:30' if ident==20 else '29.12.2026 la 08:30')
                c.execute('''INSERT INTO scheduler_notifications(appointment_id,message,created_at)
                    VALUES(?,?,'2026-12-18 15:08:31')''',(ident,f'Programarea stabilită inițial pentru {old}, se mută la {moved}.'))
        self.data=dict(date='2026-12-21',minutes=30,apply=False)

    def preview(self):return fit(self.db,2,self.data,self.native,'master:test')
    def apply(self,preview=None,**changes):
        preview=preview or self.preview()
        return fit(self.db,2,{**self.data,'apply':True,'request_key':'b'*32,'expected_plan_hash':preview['plan_hash'],**changes},self.native,'master:test')
    def bookings(self):
        with connection(self.db) as c:return c.execute('SELECT * FROM scheduler_appointments ORDER BY id').fetchall()

    def test_preview_uses_native_busy_time_without_changing_calendar(self):
        before=self.bookings();preview=self.preview()
        self.assertEqual(preview['plan']['start_at'],'2026-12-21T16:30')
        self.assertEqual(preview['plan']['end_at'],'2026-12-21T17:00')
        self.assertEqual([r['appointment_id'] for r in preview['plan']['restored']],[20,21])
        self.assertEqual(before,self.bookings())

    def test_apply_restores_proven_cascade_and_only_reserves_free_half_hour(self):
        result=self.apply()
        self.assertTrue(result['applied'])
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT start_at,end_at,estimated_hours FROM scheduler_appointments WHERE id=2').fetchone(),('2026-12-21T16:30','2026-12-21T17:00',0.5))
            self.assertEqual(c.execute('SELECT start_at,end_at FROM scheduler_appointments WHERE id=20').fetchone(),('2026-12-21T08:30','2026-12-21T09:30'))
            self.assertEqual(c.execute('SELECT start_at,end_at FROM scheduler_appointments WHERE id=21').fetchone(),('2026-12-21T09:30','2026-12-21T16:30'))
            self.assertEqual(c.execute('SELECT COUNT(*) FROM vehicle_recheck_slot_repairs').fetchone()[0],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM scheduler_notifications WHERE status='superseded'").fetchone()[0],2)
            self.assertEqual(c.execute('SELECT scheduled_start_at FROM vehicle_rechecks').fetchone()[0],'2026-12-21T16:30')

    def test_replay_does_not_change_or_notify_again(self):
        preview=self.preview();first=self.apply(preview);before=self.bookings()
        self.assertEqual(self.apply(preview),first);self.assertEqual(self.bookings(),before)
        with connection(self.db) as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM scheduler_notifications').fetchone()[0],2)

    def test_stale_preview_leaves_all_bookings_untouched(self):
        preview=self.preview()
        with connection(self.db) as c:c.execute("UPDATE scheduler_appointments SET end_at='2026-12-21T16:55' WHERE id=2")
        before=self.bookings()
        with self.assertRaisesRegex(ValueError,'Calendarul s-a modificat'):self.apply(preview)
        self.assertEqual(self.bookings(),before)

    def test_unproven_cascade_cannot_be_restored(self):
        with connection(self.db) as c:c.execute('DELETE FROM scheduler_notifications WHERE appointment_id=20')
        before=self.bookings()
        with self.assertRaisesRegex(ValueError,'dovadă exactă'):self.preview()
        self.assertEqual(self.bookings(),before)

    def test_source_disagreement_cannot_override_local_booking(self):
        self.native[0]['start_at']='2026-12-21T08:45'
        with self.assertRaisesRegex(ValueError,'Orele inițiale'):self.preview()

    def test_incomplete_native_snapshot_is_rejected(self):
        self.native.pop()
        with self.assertRaisesRegex(ValueError,'toate programările'):self.preview()

    def test_full_day_keeps_calendar_and_does_not_push_to_another_day(self):
        with connection(self.db) as c:c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,operations,estimated_hours)
            VALUES(30,77,'2026-12-21T16:30','2026-12-21T17:00','programat','Altă mașină',0.5)''')
        before=self.bookings()
        with self.assertRaisesRegex(ValueError,'interval liber'):self.preview()
        self.assertEqual(self.bookings(),before)

    def test_restoring_native_time_cannot_overlap_unrelated_booking(self):
        with connection(self.db) as c:c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,operations,estimated_hours)
            VALUES(30,77,'2026-12-21T13:00','2026-12-21T14:00','programat','Altă mașină',1)''')
        with self.assertRaisesRegex(ValueError,'suprapune'):self.preview()

    def test_local_override_and_closed_rechecks_are_protected(self):
        with connection(self.db) as c:c.execute("UPDATE scheduler_appointments SET source='local_schedule_override' WHERE id=20")
        with self.assertRaisesRegex(ValueError,'modificare locală'):self.preview()
        with connection(self.db) as c:c.execute("UPDATE vehicle_rechecks SET state='completed'")
        with self.assertRaisesRegex(ValueError,'activă'):self.preview()

    def test_no_other_days_or_families_change(self):
        with connection(self.db) as c:c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,operations,estimated_hours,continued_from_id)
            VALUES(40,77,'2026-12-22T08:30','2026-12-22T17:00','programat','Continuare reală',8.5,1)''')
        with connection(self.db) as c:before=c.execute('SELECT * FROM scheduler_appointments WHERE id=40').fetchone()
        self.apply()
        with connection(self.db) as c:self.assertEqual(c.execute('SELECT * FROM scheduler_appointments WHERE id=40').fetchone(),before)


if __name__=='__main__':unittest.main()
