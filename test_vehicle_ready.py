import sqlite3
import gc
from datetime import datetime, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from tempfile import TemporaryDirectory
from pathlib import Path
from scheduler import init_scheduler_db
from vehicle_ready import listing, send, connection, verify, dsm_contact, today_window, needs_notification, cancel_notification


class ReadyTests(IsolatedAsyncioTestCase):
    def setUp(self):
        clock = patch('vehicle_ready.today_window', return_value=('2026-12-16','2026-12-15 22:00:00','2026-12-16 22:00:00'))
        clock.start()
        self.addCleanup(clock.stop)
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

    async def test_client_present_cancellation_clears_queue_without_signing_or_sending(self):
        data = {'client_present': True, 'updated_at': self.row['updated_at']}
        cancel_notification(self.db, 1, data, 'advisor-fixture')
        row = listing(self.db)[0]
        self.assertFalse(needs_notification(row))
        self.assertFalse(row['inspected'])
        self.assertEqual(row['notification_status'], 'cancelled')
        self.assertEqual(row['cancellation_reason'], 'client_present')
        self.assertEqual(row['notification_actor'], 'advisor-fixture')
        self.assertTrue(row['notification_at'])
        self.assertIsNone(row['delivery_status'])
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT message,meta_id FROM vehicle_ready_messages').fetchone(), ('', None))
        # Cancelling a notification must not prevent a later final engineering check.
        verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test',
                          'updated_at': self.row['updated_at']}, 'engineer')
        self.assertTrue(listing(self.db)[0]['inspected'])
        self.assertFalse(needs_notification(listing(self.db)[0]))
        with self.assertRaises(ValueError):
            await send(self.db, 1, self.data, 'advisor', self.sender, str)
        with self.assertRaises(ValueError):
            cancel_notification(self.db, 1, data, 'other-advisor')
        self.assertEqual(listing(self.db)[0]['notification_actor'], 'advisor-fixture')
        self.sender.assert_not_awaited()

    async def test_cancellation_requires_boolean_current_exact_job_and_unprocessed_message(self):
        data = {'client_present': True, 'updated_at': self.row['updated_at']}
        for value in [False, 'true', 1, None]:
            with self.assertRaises(ValueError):
                cancel_notification(self.db, 1, {**data, 'client_present': value}, 'advisor')
        for ident, version in [(1, 'stale'), (2, data['updated_at']), (999, data['updated_at'])]:
            with self.assertRaises(ValueError):
                cancel_notification(self.db, ident, {**data, 'updated_at': version}, 'advisor')
        verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test',
                          'updated_at': self.row['updated_at']}, 'engineer')
        await send(self.db, 1, self.data, 'advisor', self.sender, str)
        for status, delivery in [('sent', 'delivered'), ('sent', 'failed'), ('sending', None), ('needs_review', None)]:
            with connection(self.db) as c:
                c.execute('UPDATE vehicle_ready_messages SET status=?,delivery_status=?', (status, delivery))
            with self.assertRaises(ValueError):
                cancel_notification(self.db, 1, data, 'other-advisor')
            self.assertEqual(listing(self.db)[0]['notification_status'], status)
        self.sender.assert_awaited_once()

    async def test_pending_count_clears_after_send_but_retains_delivery_issues_and_history(self):
        self.assertEqual(sum(needs_notification(row) for row in listing(self.db)), 1)
        verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test',
                          'updated_at': self.row['updated_at']}, 'engineer')
        self.assertEqual(sum(needs_notification(row) for row in listing(self.db)), 1)
        await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.assertEqual(sum(needs_notification(row) for row in listing(self.db)), 0)
        self.assertEqual(listing(self.db)[0]['notification_status'], 'sent')
        for state, delivery, expected in [('sent','delivered',False), ('sent','read',False),
                ('sent','accepted_by_meta',False), ('sent','failed',True), ('needs_review',None,True),
                ('sending',None,True)]:
            with self.subTest(state=state,delivery=delivery), connection(self.db) as c:
                c.execute('UPDATE vehicle_ready_messages SET status=?,delivery_status=? WHERE appointment_id=1', (state,delivery))
            self.assertEqual(needs_notification(listing(self.db)[0]), expected)
        self.sender.assert_awaited_once()

    async def test_completed_message_history_cannot_hide_an_older_pending_vehicle(self):
        with connection(self.db) as c:
            for ident in range(3, 108):
                c.execute('''INSERT INTO scheduler_appointments
                    (id,start_at,end_at,status,registration,operations,estimated_hours,completion_note)
                    VALUES(?,'2026-12-16T08:30','2026-12-16T09:30','finalizat','B99TST','Revizie',1,'GATA')''', (ident,))
                c.execute("INSERT INTO vehicle_ready_messages(appointment_id,actor,message,status,delivery_status) VALUES(?,'fixture','Gata','sent','delivered')", (ident,))
        rows = listing(self.db)
        self.assertEqual(len(rows), 106)
        self.assertEqual([row['id'] for row in rows if needs_notification(row)], [1])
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

    async def test_missing_imported_phone_can_be_completed_without_losing_inspection(self):
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET phone='' WHERE id=1")
        row = listing(self.db)[0]
        self.assertIn('Mașina dumneavoastră cu numărul de înmatriculare B01TST este pregătită pentru ridicare.', row['message'])
        verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test', 'updated_at': row['updated_at']}, 'engineer')
        await send(self.db, 1, {**self.data, 'phone': '0700000001'}, 'advisor', self.sender, str)
        self.assertEqual(self.sender.await_args.args[0], '0700000001')
        row = listing(self.db)[0]
        self.assertTrue(row['inspected'])
        self.assertEqual(row['phone'], '0700000001')

    async def test_contact_read_requires_exact_native_vehicle_relationship(self):
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET dsm_native_appointment_id='42' WHERE id=1")
        appointment = {'carNumber': 'B01TST', 'clientId': '12', 'clientPhone': '0700000001', 'estimateId': ''}
        with patch('dsm_booking_reconciliation.read_appointment', AsyncMock(return_value=appointment)):
            self.assertEqual((await dsm_contact(self.db, 1))['phone'], '40700000001')
        with patch('dsm_booking_reconciliation.read_appointment', AsyncMock(return_value={**appointment, 'carNumber': 'B99OTHER'})), patch('dsm_pre_reception.call', AsyncMock()) as fetch:
            with self.assertRaises(ValueError):
                await dsm_contact(self.db, 1)
            fetch.assert_not_awaited()
        with patch('dsm_booking_reconciliation.read_appointment', AsyncMock(return_value={**appointment, 'clientPhone': ''})), patch('dsm_pre_reception.call', AsyncMock(return_value={'mobile':[{'val':'0700000001'},{'val':'0700000002'}]})):
            with self.assertRaises(ValueError):
                await dsm_contact(self.db, 1)

    async def test_contact_refresh_preserves_legacy_engineer_verification(self):
        from vehicle_ready import fingerprint, refresh_contacts
        verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test', 'updated_at': self.row['updated_at']}, 'engineer')
        with connection(self.db) as c:
            c.row_factory = sqlite3.Row
            old = c.execute('SELECT * FROM scheduler_appointments WHERE id=1').fetchone()
            c.execute('UPDATE vehicle_ready_inspections SET fingerprint=? WHERE appointment_id=1',(fingerprint(old,legacy=True),))
        async def enrich(rows):
            for row in rows:
                row.update(phone='40700000002',customer_name='Client test',contact_resolution='verified')
            return []
        with patch('dsm_schedule_contacts.enrich',enrich):
            result = await refresh_contacts(self.db)
        self.assertEqual(result['updated'],1)
        self.assertTrue(listing(self.db)[0]['inspected'])
        self.assertEqual(listing(self.db)[0]['phone'],'40700000002')
        self.sender.assert_not_awaited()

    async def test_old_vehicles_stay_hidden_even_if_synced_or_checked_today(self):
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET end_at='2026-10-10T09:30',updated_at='2026-12-16 10:00:00' WHERE id=1")
        self.assertEqual(listing(self.db), [])
        with connection(self.db) as c:
            c.execute("INSERT INTO scheduler_mechanic_messages(technician_id,appointment_id,sender,message,action,created_at) VALUES(1,1,'test','GATA','completed','2026-12-16 08:00:00')")
        self.assertEqual([r['id'] for r in listing(self.db)], [1])
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_mechanic_messages SET created_at='2026-12-15 08:00:00'")
            c.execute("UPDATE scheduler_appointments SET end_at='2026-12-16T09:30' WHERE id=1")
        self.assertEqual(listing(self.db), [])

    async def test_calendar_selection_opens_only_the_exact_old_completed_vehicle(self):
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET end_at='2026-12-14T09:30' WHERE id=1")
        self.assertEqual(listing(self.db), [])
        rows = listing(self.db, 1)
        self.assertEqual([r['id'] for r in rows], [1])
        self.assertEqual(rows[0]['registration'], 'B01TST')
        self.assertEqual(listing(self.db, 2), [])  # Billing closure alone is not a mechanic's GATA.
        self.assertEqual(listing(self.db, 999), [])
        self.sender.assert_not_awaited()
        with self.assertRaisesRegex(ValueError, 'inginerul'):
            await send(self.db, 1, self.data, 'advisor', self.sender, str)
        verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test',
                          'updated_at': rows[0]['updated_at']}, 'engineer')
        self.assertTrue(listing(self.db, 1)[0]['inspected'])
        await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.sender.assert_awaited_once()
        with self.assertRaises(ValueError):
            await send(self.db, 1, self.data, 'advisor', self.sender, str)
        self.assertEqual(listing(self.db), [])

    async def test_selected_job_still_requires_completion_and_excludes_capacity_exercises(self):
        for field, value in [('status','programat'), ('source','yard_capacity_exercise'), ('completion_note','')]:
            with self.subTest(field=field), connection(self.db) as c:
                c.execute("UPDATE scheduler_appointments SET status='finalizat',source='local',completion_note='GATA' WHERE id=1")
                c.execute('UPDATE scheduler_appointments SET '+field+'=? WHERE id=1', (value,))
            self.assertEqual(listing(self.db, 1), [])
            with self.assertRaises(ValueError):
                verify(self.db, 1, {'verified': True, 'engineer_name': 'Inginer test',
                                  'updated_at': self.row['updated_at']}, 'engineer')
        self.sender.assert_not_awaited()

    async def test_today_uses_bucharest_day_including_local_midnight(self):
        self.assertEqual(today_window(datetime(2026,12,15,22,30,tzinfo=timezone.utc)),
                         ('2026-12-16','2026-12-15 22:00:00','2026-12-16 22:00:00'))
        with connection(self.db) as c:
            c.execute("INSERT INTO scheduler_mechanic_messages(technician_id,appointment_id,sender,message,action,created_at) VALUES(1,1,'test','GATA','completed','2026-12-15 22:30:00')")
        self.assertEqual([r['id'] for r in listing(self.db)], [1])
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_mechanic_messages SET created_at='2026-12-16 22:00:00'")
        self.assertEqual(listing(self.db), [])
