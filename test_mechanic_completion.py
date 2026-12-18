"""Synthetic mechanic replies; no real WhatsApp sends or live schedule changes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gc
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import app
import scheduler
from mechanic_completion import confirm_check, confirmation_id, pending_for_sender, request_check
from vehicle_ready import listing, today_window


class CompletionTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.tmp.name) / 'test.db'
        scheduler.init_scheduler_db(self.db)
        self.sender = '40700100031'
        self.tech = scheduler.save_technician(self.db, {'name':'Mecanic test','phone':self.sender,'skills':{'frane':5}})
        self.day = today_window()[0]
        self.booking = scheduler.create_appointment(self.db, dict(technician_id=self.tech['id'],
            start_at=self.day+'T08:30',end_at=self.day+'T09:30',registration='B100TST',
            job_number='APP-3101',operations='Discuri și plăcuțe'))
        self.send = AsyncMock()
        for item in (patch.object(app,'DB_PATH',self.db), patch.object(app,'_is_beta_test_phone',return_value=False),
                     patch.object(app,'send_whatsapp_text',self.send), patch.object(app,'_log_mechanic_message_for_request')):
            item.start()
            self.addCleanup(item.stop)

    def read(self, sql, args=()):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql, args).fetchall()

    def write(self, sql, args=()):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(sql, args)

    async def ask(self, message='APP-3101 GATA'):
        self.assertTrue(await app._route_mechanic_message(self.sender, message))
        return pending_for_sender(self.db, self.sender, self.tech['id'])[0]

    async def test_gata_is_not_ready_until_both_checks_are_explicitly_confirmed(self):
        check = await self.ask('B100TST GATA')
        prompt = self.send.await_args.args[1]
        self.assertIn('strângerea roților', prompt)
        self.assertIn('pieselor și prinderilor', prompt)
        self.assertEqual(self.send.await_args.args[0], self.sender)
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')
        self.assertEqual(listing(self.db), [])
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"), [(0,)])
        rows = scheduler.list_appointments(self.db,self.day,self.day+'T23:59')
        self.assertEqual(rows[0]['completion_check_pending'],1)
        with patch.object(app,'_route_new_vehicle_intake',AsyncMock()) as intake:
            await app._route_buffered_message(self.sender, f"CONFIRM V-{check['id']}")
            intake.assert_not_awaited()
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'finalizat')
        self.assertEqual([row['id'] for row in listing(self.db)], [self.booking['id']])
        self.assertFalse(listing(self.db)[0]['inspected'])
        self.assertEqual(self.read('SELECT status,wheels_checked,worked_parts_checked FROM scheduler_completion_checks'), [('confirmed',1,1)])
        audit = self.read('SELECT sender,technician_id,confirmed_at,confirmation_message FROM scheduler_completion_checks')[0]
        self.assertEqual(audit[:2], (self.sender,self.tech['id']))
        self.assertTrue(audit[2])
        self.assertEqual(audit[3], f"CONFIRM V-{check['id']}")
        self.assertFalse(scheduler.list_appointments(self.db,self.day,self.day+'T23:59')[0]['completion_check_pending'])
        self.assertEqual(self.send.await_count,2)

    async def test_vague_negative_partial_or_combined_replies_cannot_complete(self):
        check = await self.ask()
        for body in ('NU','Nu am verificat','Am verificat roțile',
                     f"NU CONFIRM V-{check['id']}", f"CONFIRM V-{check['id']} nu am verificat piesele"):
            self.assertTrue(await app._route_mechanic_message(self.sender,body))
            self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"), [(0,)])

    async def test_gata_retries_reuse_prompt_and_confirmation_is_idempotent(self):
        check = await self.ask()
        again = await self.ask()
        self.assertEqual(again['id'], check['id'])
        self.assertEqual(self.read('SELECT COUNT(*) FROM scheduler_completion_checks'), [(1,)])
        for _ in range(2):
            await app._route_mechanic_message(self.sender,f"CONFIRM V-{check['id']}")
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"), [(1,)])

    async def test_da_confirms_single_question_and_preserves_exact_reply_in_audit(self):
        check = await self.ask()
        self.assertIn('răspunde DA', self.send.await_args.args[1])
        self.assertTrue(await app._route_mechanic_message(self.sender,'Da!'))
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'finalizat')
        self.assertEqual(self.read('SELECT id,wheels_checked,worked_parts_checked,confirmation_message FROM scheduler_completion_checks'),
                         [(check['id'],1,1,'Da!')])
        self.assertEqual([row['id'] for row in listing(self.db)],[self.booking['id']])

    async def test_da_cannot_confirm_expired_or_changed_job(self):
        await self.ask()
        self.write("UPDATE scheduler_completion_checks SET created_at=datetime('now','-31 minutes')")
        await app._route_mechanic_message(self.sender,'DA')
        self.assertEqual(self.read('SELECT status FROM scheduler_completion_checks'),[('expired',)])
        await self.ask()
        self.write("UPDATE scheduler_appointments SET operations='Altă lucrare' WHERE id=?",(self.booking['id'],))
        await app._route_mechanic_message(self.sender,'DA')
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"),[(0,)])

    async def test_parallel_da_replies_complete_once(self):
        await self.ask()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:confirm_check(self.db,None,self.sender,'DA',self.tech['id']),range(2)))
        self.assertEqual(sorted(row['status'] for row in results),['already_processed','confirmed'])
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"),[(1,)])

    async def test_da_from_another_sender_or_without_question_cannot_complete(self):
        self.assertTrue(await app._route_mechanic_message(self.sender,'DA'))
        await self.ask()
        other=scheduler.save_technician(self.db,{'name':'Alt mecanic','phone':'40700100035','skills':{'frane':5}})
        self.assertTrue(await app._route_mechanic_message(other['phone'],'DA'))
        self.assertFalse(await app._route_mechanic_message('40700100036','DA'))
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')

    async def test_unrecognised_staff_reply_repeats_work_question_without_customer_intake(self):
        await self.ask()
        with patch('pre_reception.text',AsyncMock(return_value=False)) as reception, \
             patch.object(app,'_route_new_vehicle_intake',AsyncMock()) as intake, \
             patch.object(app,'_get_or_create_case') as customer_case:
            for body in ('dă','nu înțeleg','???','am strâns roțile dar piesele?'):
                await app._route_buffered_message(self.sender,body)
                text=self.send.await_args.args[1]
                self.assertIn('B100TST',text)
                self.assertIn('răspunde DA',text)
                self.assertNotIn('mai fost',text)
                self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')
            await app._route_buffered_message(self.sender,'DA')
            reception.assert_not_awaited()
            intake.assert_not_awaited()
            customer_case.assert_not_called()
        # The accented 'dă' already uses the existing safe re-prompt path;
        # the other three unknown replies are retained for adviser review.
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='clarification' AND status='needs_review'"),[(3,)])
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'finalizat')

    async def test_unrecognised_staff_message_without_question_requests_job_instead_of_client_details(self):
        with patch('pre_reception.text',AsyncMock()) as reception, \
             patch.object(app,'_route_new_vehicle_intake',AsyncMock()) as intake, \
             patch.object(app,'_get_or_create_case') as customer_case:
            for body in ('salut','DA','nu înțeleg'):
                await app._route_buffered_message(self.sender,body)
                self.assertIn('codul APP/devizului',self.send.await_args.args[1])
                self.assertNotIn('mai fost',self.send.await_args.args[1])
            reception.assert_not_awaited()
            intake.assert_not_awaited()
            customer_case.assert_not_called()
        self.assertEqual(listing(self.db),[])

    async def test_repeated_da_after_completion_stays_in_staff_flow(self):
        await self.ask()
        await app._route_buffered_message(self.sender,'DA')
        with patch('pre_reception.text',AsyncMock()) as reception, \
             patch.object(app,'_route_new_vehicle_intake',AsyncMock()) as intake:
            await app._route_buffered_message(self.sender,'DA')
            reception.assert_not_awaited()
            intake.assert_not_awaited()
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"),[(1,)])

    async def test_beta_sender_unrecognised_reply_keeps_its_pending_work_context(self):
        beta_sender='40700100037'
        with patch.object(app,'_is_beta_test_phone',side_effect=lambda sender:sender==beta_sender), \
             patch('pre_reception.text',AsyncMock()) as reception, \
             patch.object(app,'_route_new_vehicle_intake',AsyncMock()) as intake:
            await app._route_buffered_message(beta_sender,'APP-3101 GATA')
            await app._route_buffered_message(beta_sender,'???')
            self.assertIn('B100TST',self.send.await_args.args[1])
            self.assertIn('răspunde DA',self.send.await_args.args[1])
            reception.assert_not_awaited()
            intake.assert_not_awaited()
        self.assertEqual(listing(self.db),[])

    async def test_ordinary_customer_still_reaches_customer_intake(self):
        with patch('pre_reception.text',AsyncMock(return_value=False)), \
             patch.object(app,'_route_new_vehicle_intake',AsyncMock(return_value=True)) as intake, \
             patch.object(app,'_get_or_create_case',return_value='customer-test-case'), \
             patch.object(app,'_log_conversation'):
            await app._route_buffered_message('40700100038','Bună ziua')
            intake.assert_awaited_once_with('40700100038','Bună ziua')
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='clarification'"),[(0,)])

    async def test_other_sender_or_unregistered_customer_cannot_confirm(self):
        check = await self.ask()
        other = scheduler.save_technician(self.db, {'name':'Alt mecanic','phone':'40700100032','skills':{'frane':5}})
        self.assertTrue(await app._route_mechanic_message(other['phone'],f"CONFIRM V-{check['id']}"))
        self.assertFalse(await app._route_mechanic_message('40700100033',f"CONFIRM V-{check['id']}"))
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')
        self.assertEqual(self.read('SELECT status FROM scheduler_completion_checks'), [('awaiting_confirmation',)])

    async def test_same_mechanic_can_confirm_only_the_selected_job(self):
        other = scheduler.create_appointment(self.db, {**self.booking,'id':None,'start_at':self.day+'T10:00',
            'end_at':self.day+'T11:00','job_number':'PHDEV-3102','registration':'B200TST'})
        self.send.return_value={'messages':[{'id':'question-first'}]}
        first = await self.ask()
        self.send.return_value={'messages':[{'id':'question-second'}]}
        await app._route_mechanic_message(self.sender,'PHDEV-3102 GATA')
        checks = pending_for_sender(self.db,self.sender,self.tech['id'])
        self.assertEqual(len(checks),2)
        await app._route_buffered_message(self.sender,'DA',reply_to='question-first')
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'finalizat')
        self.assertEqual(scheduler.get_appointment(self.db,other['id'])['status'],'programat')
        self.assertNotIn('CONFIRM V-',self.send.await_args.args[1])
        await app._route_buffered_message(self.sender,'DA')
        self.assertEqual(scheduler.get_appointment(self.db,other['id'])['status'],'programat')
        await app._route_buffered_message(self.sender,'DA',reply_to='question-second')
        self.assertEqual(scheduler.get_appointment(self.db,other['id'])['status'],'finalizat')

    async def test_repeated_da_does_not_advance_from_latest_question_to_another_car(self):
        other=scheduler.create_appointment(self.db,{**self.booking,'id':None,'start_at':self.day+'T10:00',
            'end_at':self.day+'T11:00','job_number':'APP-3103','registration':'B300TST'})
        await self.ask()
        await app._route_mechanic_message(self.sender,'APP-3103 GATA')
        for _ in range(2):
            await app._route_buffered_message(self.sender,'DA')
        self.assertEqual(scheduler.get_appointment(self.db,other['id'])['status'],'finalizat')
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"),[(1,)])

    async def test_unknown_or_mixed_quote_cannot_fall_back_to_single_pending_car(self):
        self.send.return_value={'messages':[{'id':'own-question'}]}
        await self.ask()
        for reply_to in ('another-senders-question','unrelated-message','__ambiguous__'):
            await app._route_buffered_message(self.sender,'DA',reply_to=reply_to)
            self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')
            self.assertNotIn('CONFIRM V-',self.send.await_args.args[1])

    async def test_old_multiple_questions_without_prompt_links_request_car_without_versions(self):
        request_check(self.db,self.booking['id'],self.tech['id'],self.sender,'GATA')
        other=scheduler.create_appointment(self.db,{**self.booking,'id':None,'start_at':self.day+'T10:00',
            'end_at':self.day+'T11:00','job_number':'APP-3103','registration':'B300TST'})
        request_check(self.db,other['id'],self.tech['id'],self.sender,'GATA')
        await app._route_buffered_message(self.sender,'DA')
        self.assertIn('Răspunde',self.send.await_args.args[1])
        self.assertNotIn('CONFIRM V-',self.send.await_args.args[1])
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"),[(0,)])

    async def test_da_without_staff_context_can_quote_a_customer_message(self):
        beta_sender='40700100039'
        with patch.object(app,'_is_beta_test_phone',side_effect=lambda sender:sender==beta_sender):
            self.assertFalse(await app._route_mechanic_message(beta_sender,'DA',reply_to='customer-question'))

    async def test_expired_confirmation_requires_a_new_question(self):
        check = await self.ask()
        self.write("UPDATE scheduler_completion_checks SET created_at=datetime('now','-31 minutes')")
        await app._route_mechanic_message(self.sender,f"CONFIRM V-{check['id']}")
        self.assertEqual(self.read('SELECT status FROM scheduler_completion_checks'), [('expired',)])
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'programat')
        replacement = await self.ask()
        self.assertNotEqual(replacement['id'],check['id'])

    async def test_work_or_assignment_changes_invalidate_confirmation(self):
        for column, value in [('operations','Altă lucrare'),('technician_id',999),('status','anulat'),('start_at',self.day+'T08:45')]:
            with self.subTest(column=column):
                self.write("UPDATE scheduler_appointments SET status='programat',technician_id=?,operations='Discuri și plăcuțe',start_at=? WHERE id=?",
                           (self.tech['id'],self.day+'T08:30',self.booking['id']))
                check = await self.ask()
                self.write(f'UPDATE scheduler_appointments SET {column}=? WHERE id=?',(value,self.booking['id']))
                await app._route_mechanic_message(self.sender,f"CONFIRM V-{check['id']}")
                self.assertNotEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'finalizat')
                self.assertEqual(self.read('SELECT status FROM scheduler_completion_checks WHERE id=?',(check['id'],)), [('stale',)])

    async def test_delay_and_client_notifications_clear_only_after_confirmation(self):
        app._record_mechanic_message(self.tech['id'],self.sender,'Lipsă piese',self.booking['id'],'delay','awaiting_duration')
        self.write("INSERT INTO scheduler_notifications(appointment_id,message,status) VALUES(?,'Decalare','pending_review')",(self.booking['id'],))
        check = await self.ask()
        self.assertIsNotNone(app._pending_mechanic_delay(self.tech['id'],self.sender))
        self.assertEqual(self.read('SELECT status FROM scheduler_notifications'),[('pending_review',)])
        await app._route_mechanic_message(self.sender,f"CONFIRM V-{check['id']}")
        self.assertIsNone(app._pending_mechanic_delay(self.tech['id'],self.sender))
        self.assertEqual(self.read('SELECT status,auto_send_after FROM scheduler_notifications'),[('superseded',None)])

    async def test_parallel_confirmations_have_one_completion_event(self):
        check = await self.ask()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _:confirm_check(self.db,check['id'],self.sender,
                f"CONFIRM V-{check['id']}",self.tech['id']),range(2)))
        self.assertEqual(sorted(row['status'] for row in results),['already_processed','confirmed'])
        self.assertEqual(self.read("SELECT COUNT(*) FROM scheduler_mechanic_messages WHERE action='completed'"),[(1,)])

    async def test_prompt_delivery_failure_preserves_pending_and_no_ready_event(self):
        self.send.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):
            await self.ask()
        self.assertEqual(listing(self.db),[])
        self.send.side_effect=None
        check=await self.ask()
        self.assertEqual(self.read('SELECT COUNT(*) FROM scheduler_completion_checks'),[(1,)])
        self.assertIn('răspunde DA',self.send.await_args.args[1])
        self.assertNotIn('CONFIRM V-',self.send.await_args.args[1])

    async def test_negative_ready_message_does_not_request_completion(self):
        await app._route_mechanic_message(self.sender,'APP-3101 nu e gata')
        self.assertEqual(self.read('SELECT COUNT(*) FROM scheduler_completion_checks'),[(0,)])
        self.assertEqual(listing(self.db),[])

    async def test_administrative_closure_cannot_bypass_requested_checks(self):
        check = await self.ask()
        # A separate billing/closure integration may mark the booking finalizat.
        self.write("UPDATE scheduler_appointments SET status='finalizat',completion_note='Închis administrativ' WHERE id=?",
                   (self.booking['id'],))
        self.assertEqual(listing(self.db),[])
        self.assertTrue(scheduler.list_appointments(self.db,self.day,self.day+'T23:59')[0]['completion_check_pending'])
        await app._route_mechanic_message(self.sender,f"CONFIRM V-{check['id']}")
        self.assertEqual(listing(self.db),[])
        replacement = await self.ask()
        self.assertNotEqual(replacement['id'],check['id'])
        await app._route_mechanic_message(self.sender,f"CONFIRM V-{replacement['id']}")
        self.assertEqual([row['id'] for row in listing(self.db)],[self.booking['id']])

    async def test_cancelled_and_exercise_bookings_cannot_request_or_confirm(self):
        for column, value in [('status','anulat'),('source','yard_capacity_exercise')]:
            self.write("UPDATE scheduler_appointments SET status='programat',source='local' WHERE id=?",(self.booking['id'],))
            self.write(f'UPDATE scheduler_appointments SET {column}=? WHERE id=?',(value,self.booking['id']))
            with self.assertRaises(ValueError):
                request_check(self.db,self.booking['id'],self.tech['id'],self.sender,'GATA')
        self.assertEqual(self.read('SELECT COUNT(*) FROM scheduler_completion_checks'),[(0,)])

    async def test_authorized_beta_sender_keeps_same_check_requirement(self):
        beta_sender='40700100034'
        with patch.object(app,'_is_beta_test_phone',side_effect=lambda sender:sender==beta_sender):
            self.assertTrue(await app._route_mechanic_message(beta_sender,'APP-3101 GATA'))
            check=pending_for_sender(self.db,beta_sender)[0]
            self.assertEqual(listing(self.db),[])
            self.assertTrue(await app._route_mechanic_message(beta_sender,f"CONFIRM V-{check['id']}"))
        self.assertEqual(self.read("SELECT is_beta_test FROM scheduler_mechanic_messages WHERE action='completed'"),[(1,)])
        self.assertEqual(scheduler.get_appointment(self.db,self.booking['id'])['status'],'finalizat')

    def test_confirmation_parser_requires_full_affirmative_code(self):
        self.assertEqual(confirmation_id('CONFIRM V-123'),123)
        self.assertEqual(confirmation_id('Confirm verificările V123.'),123)
        for text in ('da','nu confirm V-123','GATA CONFIRM V-123','CONFIRM V-123 dar nu am verificat','CONFIRM V-99999999999999999999999'):
            self.assertIsNone(confirmation_id(text))
