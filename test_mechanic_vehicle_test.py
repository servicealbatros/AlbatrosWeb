from contextlib import closing
from datetime import datetime, timedelta
import gc
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import app
import scheduler
import mechanic_vehicle_test as tests


class StaffLiveTestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.temp.name)/'test.db'
        self.log = Path(self.temp.name)/'conversation.jsonl'
        scheduler.init_scheduler_db(self.db)
        self.tech = scheduler.save_technician(self.db, dict(name='STAFF FIXTURE', phone='0700100003', skills={'revizie':5}))
        day = (datetime.now()+timedelta(days=1)).date().isoformat()
        self.booking = scheduler.create_appointment(self.db, dict(technician_id=self.tech['id'], registration='B700TST',
            vehicle='Volkswagen Passat B8, 2018', job_number='B700TST / APP-700', operations='Revizie ulei și filtre',
            start_at=day+'T08:30', end_at=day+'T09:30'))
        self.key = 'fixture-vehicle-info-test'
        self.sender = AsyncMock(return_value={'messages':[{'id':'meta-fixture'}], 'delivery_status':'accepted_by_meta'})

    async def send(self):
        return await tests.send(self.db, self.tech['id'], self.booking['id'], self.key, self.sender)

    async def test_one_explicit_message_is_deduplicated_and_never_communicates_official_schedule(self):
        before = scheduler.get_appointment(self.db, self.booking['id'])
        first = await self.send()
        second = await self.send()
        self.assertEqual(first['status'], 'accepted_by_meta')
        self.assertTrue(second['duplicate'])
        self.sender.assert_awaited_once()
        plan = self.sender.await_args.args[0]
        self.assertIn('TEST', plan['message'])
        self.assertIn('Detalii APP-700', plan['message'])
        self.assertNotIn('Passat', plan['message'])  # Adrian must actually ask the robot.
        self.assertEqual(before, scheduler.get_appointment(self.db, self.booking['id']))
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertFalse(conn.execute("SELECT 1 FROM sqlite_master WHERE name='scheduler_mechanic_schedule_deliveries'").fetchone())

    async def test_failed_or_uncertain_send_is_not_retried_automatically(self):
        self.sender.side_effect = RuntimeError('uncertain transport')
        self.assertEqual((await self.send())['status'], 'send_unconfirmed')
        self.assertTrue((await self.send())['duplicate'])
        self.sender.assert_awaited_once()

    async def test_wrong_recipient_or_completed_job_is_not_sent(self):
        with self.assertRaises(ValueError):
            await tests.send(self.db, self.tech['id']+99, self.booking['id'], self.key, self.sender)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE scheduler_appointments SET status='finalizat'")
        with self.assertRaises(ValueError):
            await self.send()
        self.sender.assert_not_awaited()

    async def test_reply_context_is_scoped_to_message_and_technician(self):
        await self.send()
        context = tests.reply_context(self.db, self.tech['id'], 'meta-fixture')
        self.assertEqual(context['id'], self.booking['id'])
        self.assertIsNone(tests.reply_context(self.db, self.tech['id']+1, 'meta-fixture'))
        self.assertIsNone(tests.reply_context(self.db, self.tech['id'], 'other-message'))

    async def test_conversation_contains_only_real_logged_events_not_generated_answers(self):
        await self.send()
        empty = tests.conversation(self.db, self.log, self.tech['id'], self.key, {})
        self.assertEqual(empty['messages'], [])
        self.assertFalse(empty['vehicle_answer_received'])
        now = datetime.now().isoformat(timespec='seconds')
        case = 'mechanic-info:'+str(self.tech['id'])
        base = dict(timestamp=now, case_id=case, phone='40700100003')
        rows = [dict(base, direction='robot', text='TEST Detalii APP-700'),
                dict(base, direction='mechanic', text='Ce mașină este APP-700?'),
                dict(base, direction='robot', text='Volkswagen Passat\nProgramare: APP-700'),
                dict(base, phone='40700100004', direction='mechanic', text='PRIVATE OTHER STAFF'),
                dict(base, case_id='other-case', direction='robot', text='PRIVATE OTHER CASE')]
        self.log.write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
        result = tests.conversation(self.db, self.log, self.tech['id'], self.key, {'meta-fixture':{'status':'delivered'}})
        self.assertEqual(result['delivery_status'], 'delivered')
        self.assertTrue(result['reply_received'])
        self.assertTrue(result['vehicle_answer_received'])
        self.assertEqual(len(result['messages']), 3)
        self.assertNotIn('PRIVATE', json.dumps(result))
        self.assertNotIn('recipient', result)

    async def test_unrelated_vehicle_answer_does_not_complete_selected_test(self):
        await self.send()
        base = dict(timestamp=datetime.now().isoformat(timespec='seconds'), case_id='mechanic-info:'+str(self.tech['id']), phone='40700100003')
        self.log.write_text('\n'.join(json.dumps(r) for r in [dict(base, direction='mechanic', text='Detalii APP-999'),
            dict(base, direction='robot', text='Other vehicle\nProgramare: APP-999')]), encoding='utf-8')
        self.assertFalse(tests.conversation(self.db, self.log, self.tech['id'], self.key, {})['vehicle_answer_received'])

    async def test_native_whatsapp_reply_without_retyping_reference_uses_selected_test(self):
        await self.send()
        with patch.object(app, 'DB_PATH', self.db), patch.object(app, '_technician_for_sender', return_value=self.tech), \
             patch.object(app, '_is_beta_test_phone', return_value=False), patch.object(app, '_log_conversation'), \
             patch.object(app, 'send_whatsapp_text', AsyncMock()) as send:
            self.assertTrue(await app._route_mechanic_message('40700100003', 'Ce mașină este?', reply_to='meta-fixture'))
        self.assertIn('Volkswagen Passat', send.await_args.args[1])
        self.assertEqual(scheduler.get_appointment(self.db, self.booking['id'])['status'], 'programat')


if __name__ == '__main__':
    unittest.main()
