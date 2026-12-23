import unittest
import sqlite3
import tempfile
import json
from contextlib import closing
from pathlib import Path
from scheduler_source_audit import build, include_linked_local, history


class SourceAuditTests(unittest.TestCase):
    def native(self, ident='10', **changes):
        return dict(dsm_appointment_id='APP-'+ident,dsm_native_appointment_id=ident,
                    mechanic='First',registration='B100TST',dsm_resource_id='7',
                    start_at='2026-12-22T08:30',end_at='2026-12-22T10:00',**changes)

    def local(self, **changes):
        result=dict(id=1,dsm_appointment_id='APP-10',dsm_native_appointment_id='10',
                    technician_id=1,start_at='2026-12-22T08:30',end_at='2026-12-22T10:00',
                    source='dsm_schedule_readonly',registration='B100TST',status='programat')
        result.update(changes)
        return result

    def audit(self, native, local):
        return build('2026-12-22',native,local,[{'id':1,'name':'FIRST'},{'id':2,'name':'Second'}])

    def test_exact_native_booking_agrees_and_sensitive_fields_are_omitted(self):
        result=self.audit([self.native()],[self.local(phone='private',vin='private',customer_name='private')])
        self.assertEqual(result['local_differences'],[])
        self.assertNotIn('private',str(result))

    def test_local_continuation_does_not_become_a_native_dsm_conflict(self):
        result=self.audit([self.native()],[self.local(id=2,dsm_appointment_id=None,
                          dsm_native_appointment_id=None,source='albatros_safe_local',continued_from_id=1)])
        self.assertEqual(result['native_overlaps'],[])
        self.assertEqual(result['local_differences'][0]['kind'],'local_continuation')

    def test_local_assignment_difference_does_not_change_native_evidence(self):
        result=self.audit([self.native()],[self.local(technician_id=2)])
        difference=result['local_differences'][0]
        self.assertEqual(difference['kind'],'local_assignment_differs')
        self.assertEqual(difference['local']['mechanic'],'Second')
        self.assertEqual(difference['native']['mechanic'],'First')

    def test_same_plate_on_an_unrelated_booking_is_not_merged(self):
        result=self.audit([self.native('20')],[self.local()])
        self.assertEqual(result['local_differences'][0]['kind'],'not_in_native_day')

    def test_cancelled_local_identity_is_reported_even_if_native_times_agree(self):
        result=self.audit([self.native()],[self.local(status='anulat')])
        self.assertEqual(result['local_differences'][0]['kind'],'locally_cancelled_native_booking')

    def test_readback_includes_cancelled_exact_identity_without_restoring_it(self):
        with tempfile.TemporaryDirectory() as root:
            db=Path(root)/'test.db'
            fields='id,registration,job_number,start_at,end_at,status,source,continued_from_id,technician_id,dsm_appointment_id,dsm_native_appointment_id'.split(',')
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute('CREATE TABLE scheduler_appointments ('+','.join(fields)+')')
                row=self.local(status='anulat')
                conn.execute('INSERT INTO scheduler_appointments VALUES ('+','.join('?' for _ in fields)+')',[row.get(k) for k in fields])
            rows=include_linked_local(db,[],[self.native()])
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['status'],'anulat')
            with closing(sqlite3.connect(db)) as conn:
                self.assertEqual(conn.execute('SELECT status FROM scheduler_appointments').fetchone()[0],'anulat')

    def test_only_same_resource_overlapping_intervals_are_native_conflicts(self):
        one=self.native()
        touching={**self.native('20'),'start_at':'2026-12-22T10:00','end_at':'2026-12-22T11:00'}
        other={**self.native('30'),'dsm_resource_id':'8'}
        self.assertEqual(self.audit([one,touching,other],[])['native_overlaps'],[])
        self.assertEqual(len(self.audit([one,self.native('40')],[])['native_overlaps']),1)

    def test_sent_allocation_and_delay_evidence_are_read_only_and_omit_private_data(self):
        with tempfile.TemporaryDirectory() as root:
            db=Path(root)/'test.db'
            fields='id,registration,job_number,start_at,end_at,status,source,continued_from_id,technician_id,dsm_appointment_id,dsm_native_appointment_id'.split(',')
            row=self.local(start_at='2026-12-23T09:30',end_at='2026-12-23T11:00',job_number='APP-10')
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute('CREATE TABLE scheduler_appointments ('+','.join(fields)+')')
                conn.execute('INSERT INTO scheduler_appointments VALUES ('+','.join('?' for _ in fields)+')',[row.get(k) for k in fields])
                conn.execute('CREATE TABLE scheduler_technicians(id,name)')
                conn.execute("INSERT INTO scheduler_technicians VALUES(1,'First')")
                conn.execute('CREATE TABLE scheduler_communicated_appointments(appointment_id,technician_id,start_at,end_at,recorded_at)')
                conn.execute("INSERT INTO scheduler_communicated_appointments VALUES(1,1,'2026-12-23T08:30','2026-12-23T10:00','2026-12-22 17:00:00')")
                conn.execute('CREATE TABLE scheduler_dsm_import_changes(id,appointment_id,reason,before_json,after_json,changed_at)')
                conn.execute('INSERT INTO scheduler_dsm_import_changes VALUES(1,1,?,?,?,?)', ('explicit_dsm_schedule_update',
                    json.dumps({'start_at':'2026-12-23T08:30','phone':'PRIVATE','vin':'PRIVATE'}),
                    json.dumps({'start_at':'2026-12-23T09:30','customer_name':'PRIVATE'}),'2026-12-23 06:00:00'))
                conn.execute('CREATE TABLE scheduler_notifications(id,appointment_id,message,status,created_at)')
                conn.execute("INSERT INTO scheduler_notifications VALUES(1,1,?,'superseded','2026-12-22 15:00:00')",(
                    'PRIVATE programarea pentru PRIVATE, stabilită inițial pentru 23.12.2026 la 08:30, se mută la 23.12.2026 la 09:30. PRIVATE',))
                before=conn.iterdump()
                before='\n'.join(before)
            result=history(db,'2026-12-23',[],[row])
            self.assertTrue(result['communicated_allocations'][0]['allocation_changed'])
            self.assertEqual(result['communicated_allocations'][0]['recorded_at'],'2026-12-22 17:00:00')
            self.assertEqual(result['delay_moves'][0]['from_start_at'],'2026-12-23T08:30')
            self.assertEqual(result['delay_moves'][0]['to_start_at'],'2026-12-23T09:30')
            self.assertEqual(result['native_import_changes'][0]['reason'],'explicit_dsm_schedule_update')
            self.assertFalse(result['historical_dsm_snapshot_available'])
            self.assertNotIn('PRIVATE',str(result))
            with closing(sqlite3.connect(db)) as conn:
                self.assertEqual('\n'.join(conn.iterdump()),before)

    def test_missing_history_is_explicit_and_never_invented_from_current_dsm(self):
        with tempfile.TemporaryDirectory() as root:
            db=Path(root)/'test.db'
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute('CREATE TABLE scheduler_technicians(id,name)')
            result=history(db,'2026-12-23',[],[])
            self.assertEqual(result['communicated_allocations'],[])
            self.assertEqual(result['native_import_changes'],[])
            self.assertEqual(result['delay_moves'],[])
            self.assertFalse(result['historical_dsm_snapshot_available'])


if __name__=='__main__':
    unittest.main()
