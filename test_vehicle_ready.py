import sqlite3
import gc
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from tempfile import TemporaryDirectory
from pathlib import Path
from scheduler import init_scheduler_db
from vehicle_ready import listing, send, connection, verify


class ReadyTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.tmp.name) / 'test.db'
        init_scheduler_db(self.db)
        with connection(self.db) as c:
            c.execute('''INSERT INTO scheduler_appointments
                (id,start_at,end_at,status,registration,phone,operations,estimated_hours,completion_note)
                VALUES(1,'2026-12-16T08:30','2026-12-16T09:30','finalizat','B01TST','0700000000','Revizie',1,'GATA')''')
            c.execute('''INSERT INTO scheduler_appointments
                (id,start_at,end_at,status,registration,operations,estimated_hours)
                VALUES(2,'2026-12-16T08:30','2026-12-16T09:30','finalizat','B02TST','Revizie',1)''')
        self.row = listing(self.db)[0]
        self.data = {'vehicle_checked': True, 'message': 'Mașina este gata.', 'updated_at': self.row['updated_at']}
        self.sender = AsyncMock(return_value={'messages': [{'id': 'test-meta'}], 'delivery_status': 'accepted_by_meta'})

    async def test_confirmation_is_mandatory_and_listing_never_sends(self):
        self.assertEqual([r['id'] for r in listing(self.db)], [1])
        for value in [False, 'true', 1, None]:
            with self.assertRaises(ValueError):
                await send(self.db, 1, {**self.data, 'vehicle_checked': value}, 'advisor', self.sender, str)
        self.sender.assert_not_awaited()

    async def test_manual_send_records_verification_and_prevents_duplicates(self):
        verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test', 'updated_at': self.row['updated_at']}, 'engineer')
        result = await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.assertEqual(result['delivery_status'], 'accepted_by_meta')
        with self.assertRaises(ValueError):
            await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.sender.assert_awaited_once()
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT actor,status FROM vehicle_ready_messages').fetchone(), ('advisor', 'sent'))

    async def test_changed_vehicle_status_blocks_send(self):
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET status='in_lucru' WHERE id=1")
        with self.assertRaises(ValueError):
            await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.sender.assert_not_awaited()

    async def test_uncertain_send_does_not_retry_automatically(self):
        verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test', 'updated_at': self.row['updated_at']}, 'engineer')
        self.sender.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.assertEqual(listing(self.db)[0]['notification_status'], 'needs_review')
        with self.assertRaises(ValueError):
            await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.sender.assert_awaited_once()

    async def test_advisor_confirmation_cannot_replace_engineer_check(self):
        self.assertFalse(listing(self.db)[0]['inspected'])
        with self.assertRaisesRegex(ValueError, 'inginerul'):
            await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.sender.assert_not_awaited()

    async def test_inspection_is_visible_can_be_revoked_and_work_changes_invalidate_it(self):
        data = {'verified': True, 'engineer_name': 'Inginer test', 'updated_at': self.row['updated_at']}
        verify(self.db, 1, data, 'engineer')
        row = listing(self.db)[0]
        self.assertTrue(row['inspected'])
        self.assertEqual(row['engineer_name'], 'Inginer test')
        self.assertTrue(row['inspection_at'])
        self.sender.assert_not_awaited()
        verify(self.db, 1, {**data, 'verified': False}, 'engineer')
        self.assertFalse(listing(self.db)[0]['inspected'])
        verify(self.db, 1, data, 'engineer')
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET updated_at='later' WHERE id=1")
        self.assertTrue(listing(self.db)[0]['inspected'])
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET operations='Lucrare nouă' WHERE id=1")
        self.assertFalse(listing(self.db)[0]['inspected'])
        with self.assertRaisesRegex(ValueError, 'inginerul'):
            await send(self.db, 1, {**self.data, 'updated_at': 'later'}, 'advisor', self.sender, str)
        self.sender.assert_not_awaited()

    async def test_engineer_requires_name_and_explicit_boolean(self):
        for data in [{'verified': 'true', 'engineer_name': 'Test'}, {'verified': True, 'engineer_name': ''}]:
            with self.assertRaises(ValueError):
                verify(self.db, 1, {**data, 'updated_at': self.row['updated_at']}, 'engineer')
