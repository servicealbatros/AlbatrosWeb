"""Synthetic continuation families; no remote reads or WhatsApp messages."""
from contextlib import closing
import gc
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import scheduler
from completion_continuations import repair
from mechanic_completion import confirm_check, request_check


class ContinuationCompletionTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.tmp.name) / 'test.db'
        scheduler.init_scheduler_db(self.db)
        self.tech = scheduler.save_technician(self.db, {'name': 'Test', 'skills': {'diagnoza':5}})['id']
        self.day = datetime.now().date().isoformat()
        self.root = scheduler.create_appointment(self.db, dict(technician_id=self.tech,
            start_at=self.day+'T08:30', end_at=self.day+'T09:00', registration='B100TST',
            job_number='APP-100', operations='Lucrare test'))['id']
        self.children = [self.child(i) for i in range(1, 7)]
        self.anchor = self.children[-1]
        self.sender = 'test-mechanic'

    def child(self, offset, **changes):
        values = dict(technician_id=self.tech, registration='B100TST', job_number='APP-100',
            operations='Lucrare test', estimated_hours=0.5, continued_from_id=self.root, status='programat', source='albatros_safe_local',
            start_at=(datetime.now()+timedelta(days=offset)).date().isoformat()+'T08:30',
            end_at=(datetime.now()+timedelta(days=offset)).date().isoformat()+'T09:00',
            updated_at='2020-01-01 00:00:00')
        values.update(changes)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            return conn.execute('INSERT INTO scheduler_appointments ('+','.join(values)+') VALUES ('+
                ','.join('?' for _ in values)+')', tuple(values.values())).lastrowid

    def write(self, sql, args=()):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(sql, args)

    def statuses(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return dict(conn.execute('SELECT id,status FROM scheduler_appointments'))

    def complete(self):
        check = request_check(self.db, self.anchor, self.tech, self.sender, 'APP-100 GATA')['check']
        return confirm_check(self.db, check['id'], self.sender, f"CONFIRM V-{check['id']}", self.tech)

    def test_confirmed_completion_retires_only_unused_slots_and_keeps_history(self):
        self.write("UPDATE scheduler_appointments SET status='neterminat' WHERE id=?", (self.root,))
        same_plate_other_job = self.child(7, continued_from_id=None, job_number='APP-200',
            source='dsm_schedule_readonly', dsm_appointment_id='APP-200')
        other_plate = self.child(8, registration='B200TST')
        result = self.complete()
        state = self.statuses()
        self.assertEqual(result['retired_continuation_ids'], self.children[:-1])
        self.assertEqual(state[self.anchor], 'finalizat')
        self.assertEqual(state[self.root], 'neterminat')
        self.assertTrue(all(state[i]=='anulat' for i in self.children[:-1]))
        self.assertEqual(state[same_plate_other_job], 'programat')
        self.assertEqual(state[other_plate], 'programat')
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM scheduler_completion_retirements').fetchone()[0], 5)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM scheduler_appointments').fetchone()[0], 9)

    def test_gata_without_da_cannot_retire_slots(self):
        request_check(self.db, self.anchor, self.tech, self.sender, 'GATA')
        self.assertTrue(all(v=='programat' for v in self.statuses().values()))
        with self.assertRaises(ValueError):
            repair(self.db, self.anchor, {}, 'master:test')

    def test_reference_uses_todays_continuation_instead_of_last_future_slot(self):
        import app
        moment = datetime.fromisoformat(self.day+'T10:00')
        current = self.children[0]
        self.write('UPDATE scheduler_appointments SET start_at=?,end_at=? WHERE id=?',
                   (self.day+'T08:30',self.day+'T11:00',current))
        with patch.object(app, 'DB_PATH', self.db), patch('vehicle_recheck.review_time', return_value=moment):
            self.assertEqual(app._mechanic_appointment(self.tech, 'APP-100')['id'], current)

    def test_recheck_running_newer_edit_pending_confirmation_and_native_slot_survive(self):
        running, returned, edited, pending, native = self.children[:-1]
        self.write("UPDATE scheduler_appointments SET status='in_lucru' WHERE id=?", (running,))
        self.write('''INSERT INTO vehicle_rechecks(appointment_id,request_key,actor,engineer_name,reason,
            message,previous_appointment_json) VALUES(?,'test','test','Test','Reverificare','test','{}')''', (returned,))
        self.write("UPDATE scheduler_appointments SET updated_at='2099-01-01 00:00:00' WHERE id=?", (edited,))
        request_check(self.db, pending, self.tech, self.sender, 'GATA')
        self.write("UPDATE scheduler_appointments SET dsm_appointment_id='APP-300' WHERE id=?", (native,))
        self.assertEqual(self.complete()['retired_continuation_ids'], [])
        self.assertEqual(self.statuses()[running], 'in_lucru')
        self.assertTrue(all(self.statuses()[i]=='programat' for i in (returned, edited, pending, native)))

    def test_master_repair_previews_and_refuses_a_stale_plan_then_applies_once(self):
        with patch('completion_continuations.retire', return_value={'retired_ids': []}):
            self.complete()
        before = self.statuses()
        preview = repair(self.db, self.anchor, {}, 'master:test')['plan']
        self.assertEqual(self.statuses(), before)
        self.write("UPDATE scheduler_appointments SET start_at=replace(start_at,'08:30','09:30') WHERE id=?", (self.children[0],))
        with self.assertRaises(ValueError):
            repair(self.db, self.anchor, {'apply':True,'expected_plan':preview}, 'master:test')
        self.assertEqual(self.statuses(), before)
        preview = repair(self.db, self.anchor, {}, 'master:test')['plan']
        self.assertEqual(len(repair(self.db, self.anchor, {'apply':True,'expected_plan':preview}, 'master:test')['retired_ids']), 5)
        self.assertEqual(repair(self.db, self.anchor, {}, 'master:test')['plan']['continuations'], [])

    def test_cleanup_failure_rolls_back_completion_and_safety_confirmation(self):
        check = request_check(self.db, self.anchor, self.tech, self.sender, 'GATA')['check']
        with patch('completion_continuations.retire', side_effect=ValueError('conflict')):
            with self.assertRaises(ValueError):
                confirm_check(self.db, check['id'], self.sender, 'DA', self.tech)
        self.assertTrue(all(v=='programat' for v in self.statuses().values()))
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('SELECT status FROM scheduler_completion_checks').fetchone()[0], 'awaiting_confirmation')

    def test_repair_api_requires_master_access_and_explicit_apply_header(self):
        import app
        from fastapi import HTTPException
        from fastapi.testclient import TestClient
        with patch('completion_continuations.retire', return_value={'retired_ids': []}):
            self.complete()
        path = f'/api/dashboard/master/completed-appointments/{self.anchor}/retire-continuations'
        with patch.object(app, 'DB_PATH', self.db), TestClient(app.app) as client:
            with patch.object(app, '_master_access', side_effect=HTTPException(403, 'Denied')):
                self.assertEqual(client.post(path, json={}).status_code, 403)
            with patch.object(app, '_master_access'):
                preview = client.post(path, json={})
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(client.post(path, json={'apply':True,'expected_plan':preview.json()['plan']}).status_code, 403)
                self.assertEqual(client.post(path, json={'apply':'true'}).status_code, 422)
                applied = client.post(path, json={'apply':True,'expected_plan':preview.json()['plan']},
                    headers={'X-Human-Action':'retire-completed-continuations'})
                self.assertEqual(applied.status_code, 200)
                self.assertEqual(len(applied.json()['retired_ids']), 5)
