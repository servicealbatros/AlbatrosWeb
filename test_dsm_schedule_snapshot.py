import asyncio
import ast
from contextlib import closing
from datetime import date, datetime, timedelta
import gc
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import communicated_schedule
import database
import dsm_schedule_sync as sync
import scheduler


class ScheduleSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.temp.name) / 'calendar.db'
        with patch.object(database,'DB_PATH',self.db):
            database.init_db()
        scheduler.init_scheduler_db(self.db)
        self.first = scheduler.save_technician(self.db, {'name':'Fixture first'})['id']
        self.second = scheduler.save_technician(self.db, {'name':'Fixture second'})['id']

    def row(self, code='APP-20', day='2026-12-16', **changes):
        value = dict(dsm_appointment_id=code,dsm_native_appointment_id='21000',dsm_resource_id='10',
            mechanic='Fixture first', registration='B100TST',start_at=day+'T08:30',end_at=day+'T10:00',
            operations='Diagnoza',status='programat')
        value.update(changes)
        return value

    def rows(self, active=False):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute('SELECT * FROM scheduler_appointments'+(" WHERE status NOT IN ('anulat','finalizat')" if active else '')+' ORDER BY id')]

    def test_native_move_after_schedule_sent_updates_same_booking_without_touching_other_car(self):
        old = self.row()
        other = self.row('APP-21', dsm_native_appointment_id='21001',start_at='2026-12-16T10:00',end_at='2026-12-16T11:00')
        sync.sync_local_schedule(self.db,[old,other])
        before = self.rows()
        communicated_schedule.record_sent(self.db,self.first,before)
        changed = {**old,'mechanic':'Fixture second','dsm_resource_id':'11','start_at':'2026-12-16T09:00','end_at':'2026-12-16T10:30'}
        sync.sync_local_schedule(self.db,[changed,other])
        after = self.rows()
        self.assertEqual(len(after),2)
        self.assertEqual(after[0]['id'],before[0]['id'])
        self.assertEqual(after[0]['technician_id'],self.second)
        self.assertEqual(after[0]['start_at'],'2026-12-16T09:00')
        self.assertEqual(after[1]['technician_id'],self.first)
        self.assertEqual(after[1]['start_at'],before[1]['start_at'])
        with closing(sqlite3.connect(self.db)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='scheduler_mechanic_schedule_deliveries'").fetchone():
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM scheduler_mechanic_schedule_deliveries').fetchone()[0],0)

    def test_same_native_snapshot_preserves_local_balancing_even_after_send(self):
        row = self.row()
        sync.sync_local_schedule(self.db,[row])
        ident = self.rows()[0]['id']
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE scheduler_appointments SET technician_id=?,start_at='2026-12-16T11:00',end_at='2026-12-16T12:30' WHERE id=?",(self.second,ident))
            conn.commit()
        communicated_schedule.record_sent(self.db,self.second,self.rows())
        sync.sync_local_schedule(self.db,[row])
        saved = self.rows()[0]
        self.assertEqual(saved['technician_id'],self.second)
        self.assertEqual(saved['start_at'],'2026-12-16T11:00')

    def test_legacy_sent_native_booking_follows_fresh_dsm_assignment(self):
        legacy = self.row(); legacy.pop('dsm_resource_id')
        sync.sync_local_schedule(self.db,[legacy])
        # A pre-fix record did not persist a native source snapshot.
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('UPDATE scheduler_appointments SET dsm_source_snapshot_json=NULL')
            conn.commit()
        communicated_schedule.record_sent(self.db,self.first,self.rows())
        sync.sync_local_schedule(self.db,[self.row(mechanic='Fixture second',dsm_resource_id='11')])
        self.assertEqual(self.rows()[0]['technician_id'],self.second)

    def test_single_day_expands_and_shrinks_without_duplicate_active_blocks(self):
        sync.sync_local_schedule(self.db,[self.row()])
        original = self.rows()[0]['id']
        multi = dict(original_start_at='2026-12-16T08:30',original_end_at='2026-12-17T10:00')
        sync.sync_local_schedule(self.db,[self.row('APP-20@2026-12-16',end_at='2026-12-16T17:00',**multi),
                                         self.row('APP-20@2026-12-17',day='2026-12-17',**multi)],snapshot_dates={'2026-12-16','2026-12-17'})
        self.assertEqual(len(self.rows(True)),2)
        self.assertEqual(self.rows(True)[0]['id'],original)
        sync.sync_local_schedule(self.db,[self.row()],snapshot_dates={'2026-12-16','2026-12-17'})
        self.assertEqual(len(self.rows(True)),1)
        self.assertEqual(self.rows(True)[0]['dsm_appointment_id'],'APP-20')
        self.assertEqual(self.rows(True)[0]['id'],original)
        self.assertEqual(len(self.rows()),2)  # Superseded slices retain their history.

    def test_move_to_different_day_preserves_booking_id_and_retires_stale_slices(self):
        sync.sync_local_schedule(self.db,[self.row()])
        ident = self.rows()[0]['id']
        sync.sync_local_schedule(self.db,[self.row(day='2026-12-17')],snapshot_dates={'2026-12-16','2026-12-17'})
        self.assertEqual(len(self.rows(True)),1)
        self.assertEqual(self.rows(True)[0]['id'],ident)
        self.assertEqual(self.rows(True)[0]['start_at'],'2026-12-17T08:30')

    def test_single_day_refresh_preserves_other_days_of_multi_day_appointment(self):
        raw = dict(original_start_at='2026-12-16T08:30',original_end_at='2026-12-18T10:00')
        rows = [self.row('APP-20@'+d,day=d,end_at=d+'T17:00',**raw) for d in ['2026-12-16','2026-12-17']]
        sync.sync_local_schedule(self.db,rows,snapshot_dates={'2026-12-16','2026-12-17'})
        sync.sync_local_schedule(self.db,[rows[1]],snapshot_dates={'2026-12-17'})
        self.assertEqual(len(self.rows(True)),2)
        self.assertEqual({r['start_at'][:10] for r in self.rows(True)},{'2026-12-16','2026-12-17'})

    def test_shrinking_to_later_day_preserves_the_request_link(self):
        raw = dict(original_start_at='2026-12-16T08:30',original_end_at='2026-12-17T10:00')
        sync.sync_local_schedule(self.db,[self.row('APP-20@2026-12-16',end_at='2026-12-16T17:00',**raw),
            self.row('APP-20@2026-12-17',day='2026-12-17',**raw)],snapshot_dates={'2026-12-16','2026-12-17'})
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("INSERT INTO service_requests(id,session_id,registration,status,symptom) VALUES (123,'fixture','B100TST','acceptat','Test')")
            conn.execute('UPDATE scheduler_appointments SET request_id=123 WHERE id=?',(self.rows()[0]['id'],))
            conn.commit()
        sync.sync_local_schedule(self.db,[self.row(day='2026-12-17')],snapshot_dates={'2026-12-16','2026-12-17'})
        self.assertEqual(self.rows(True)[0]['request_id'],123)

    def test_single_day_expansion_does_not_move_previous_days_existing_block(self):
        sync.sync_local_schedule(self.db,[self.row()])
        previous = self.rows()[0]['id']
        raw = dict(original_start_at='2026-12-16T08:30',original_end_at='2026-12-17T10:00')
        sync.sync_local_schedule(self.db,[self.row('APP-20@2026-12-17',day='2026-12-17',**raw)],snapshot_dates={'2026-12-17'})
        self.assertEqual(len(self.rows(True)),2)
        self.assertEqual(next(r for r in self.rows(True) if r['id']==previous)['start_at'],'2026-12-16T08:30')

    def test_repeated_import_does_not_resurrect_a_manual_local_cancellation(self):
        row = self.row()
        sync.sync_local_schedule(self.db,[row])
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE scheduler_appointments SET status='anulat'")
            conn.commit()
        sync.sync_local_schedule(self.db,[row])
        self.assertEqual(self.rows(True),[])

    def test_native_appointment_reappearing_after_complete_absence_reuses_its_row(self):
        row = self.row()
        sync.sync_local_schedule(self.db,[row])
        ident = self.rows()[0]['id']
        sync.sync_local_schedule(self.db,[],snapshot_dates={'2026-12-16'})
        sync.sync_local_schedule(self.db,[row],snapshot_dates={'2026-12-16'})
        self.assertEqual(self.rows(True)[0]['id'],ident)

    def test_only_complete_scope_can_retire_missing_native_appointments(self):
        sync.sync_local_schedule(self.db,[self.row(),self.row('APP-21',day='2026-12-20',dsm_native_appointment_id='21001')])
        sync.sync_local_schedule(self.db,[])
        self.assertEqual(len(self.rows(True)),2)
        result = sync.sync_local_schedule(self.db,[],snapshot_dates={'2026-12-16'})
        self.assertEqual(result['retired'],1)
        self.assertEqual(self.rows(True)[0]['start_at'],'2026-12-20T08:30')

    def test_explicit_dsm_edit_retires_old_automatic_splits_but_keeps_manual_work(self):
        row = self.row()
        sync.sync_local_schedule(self.db,[row])
        ident = self.rows()[0]['id']
        with closing(sqlite3.connect(self.db)) as conn:
            for source in ['dsm_capacity_split_local','albatros_safe_local']:
                conn.execute("INSERT INTO scheduler_appointments(start_at,end_at,operations,estimated_hours,source,continued_from_id) VALUES ('2026-12-16T10:00','2026-12-16T11:00','Test',1,?,?)",(source,ident))
            conn.commit()
        sync.sync_local_schedule(self.db,[{**row,'start_at':'2026-12-16T12:00','end_at':'2026-12-16T13:30'}])
        self.assertEqual(len(self.rows(True)),2)
        self.assertEqual(next(r for r in self.rows() if r['source']=='dsm_capacity_split_local')['status'],'anulat')

    def test_invalid_or_duplicate_snapshot_rolls_back_all_changes(self):
        sync.sync_local_schedule(self.db,[self.row()])
        before = self.rows()
        for rows in [[self.row(),self.row()], [self.row(end_at='2026-12-16T08:00')]]:
            with self.assertRaises(ValueError):
                sync.sync_local_schedule(self.db,rows,snapshot_dates={'2026-12-16'})
            self.assertEqual(self.rows(),before)

    def test_partial_day_read_does_not_change_any_booking(self):
        sync.sync_local_schedule(self.db,[self.row()])
        before = self.rows()
        with patch.object(sync,'read_dsm_schedule',AsyncMock(side_effect=[[self.row(day='2026-12-17')],RuntimeError('Read failed')])):
            with self.assertRaises(RuntimeError):
                asyncio.run(sync.import_dsm_range(self.db,date(2026,12,17),date(2026,12,18)))
        self.assertEqual(self.rows(),before)

    def test_range_includes_past_days_of_displayed_week(self):
        with patch.object(sync,'read_dsm_schedule',AsyncMock(return_value=[])) as reader:
            result = asyncio.run(sync.import_dsm_range(self.db,date(2026,12,14),date(2026,12,20)))
        self.assertEqual(result['days_imported'],7)
        self.assertEqual(reader.await_args_list[0].args[0],date(2026,12,14))
        self.assertEqual(reader.await_args_list[-1].args[0],date(2026,12,20))

    def test_selected_week_and_automatic_horizon_start_from_monday(self):
        tree = ast.parse(Path('app.py').read_text(encoding='utf-8-sig'))
        node = next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='_import_dsm_rolling_week')
        environment = dict(datetime=datetime,timedelta=timedelta,DB_PATH=self.db)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),'app.py','exec'),environment)
        with patch.object(sync,'import_dsm_range',AsyncMock(return_value=dict(days_imported=7,captured=0,inserted=0,updated=0))) as reader, \
             patch('dsm_open_orders_readonly.synchronize_yard_orders',AsyncMock(return_value=dict(ok=True))), \
             patch('dsm_billing_sync.reconcile_billed_requests',AsyncMock(return_value={})):
            result = asyncio.run(environment['_import_dsm_rolling_week']('2026-12-07'))
        reader.assert_awaited_once_with(self.db,date(2026,12,7),date(2026,12,13))
        self.assertTrue(result['ok'])
        self.assertEqual(result['date_from'],'2026-12-07')


class FreshCalendarReadTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_calendar_tab_is_reloaded_before_reading_its_events(self):
        manager = MagicMock()
        manager.__aenter__.return_value = MagicMock()
        with patch.object(sync, '_dsm_target', return_value={
                'url':'https://apps.dsmpro.ro/special/appointments/index',
                'webSocketDebuggerUrl':'ws://synthetic-calendar'}), \
             patch.object(sync.websockets, 'connect', return_value=manager), \
             patch.object(sync, '_call', AsyncMock()) as calls, \
             patch.object(sync, '_eval', AsyncMock(return_value='2026-12-22')), \
             patch.object(sync, '_wait_ready', AsyncMock()), \
             patch.object(sync, '_wait_valid_schedule_snapshot', AsyncMock(return_value=[])):
            self.assertEqual(await sync._read_dsm_schedule_existing_tab(date(2026,12,22)), [])
        self.assertTrue(any(c.args[2:] == ('Page.reload', {'ignoreCache': True})
                            for c in calls.await_args_list))


if __name__ == '__main__':
    unittest.main()
