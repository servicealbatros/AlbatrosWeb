import json
import sqlite3
import gc
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch, Mock
from datetime import datetime, timezone
from scheduler import init_scheduler_db
from vehicle_ready import connection, listing, verify, send
from vehicle_recheck import return_to_work, active, history, completion_guard
from mechanic_completion import request_check, confirm_check

class RecheckTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.moment=datetime(2026,12,18,10,0,tzinfo=timezone.utc)
        clock=patch('vehicle_recheck.review_time',return_value=self.moment);clock.start();self.addCleanup(clock.stop)
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.addCleanup(gc.collect)
        self.db=Path(self.tmp.name)/'test.db';init_scheduler_db(self.db)
        with connection(self.db) as c:
            c.execute("INSERT INTO scheduler_technicians(id,name,phone) VALUES(77,'Mecanic test','0700000001')")
            c.execute('''INSERT INTO scheduler_appointments
                (id,technician_id,request_id,start_at,end_at,status,registration,phone,job_number,operations,estimated_hours,completion_note)
                VALUES(1,77,5,'2026-12-16T08:30','2026-12-16T09:30','finalizat','B01TST','0700000002','APP-TEST','Revizie',1,'GATA')''')
        self.row=listing(self.db,1)[0]
        self.data=dict(return_confirmed=True,engineer_name='Inginer test',reason='Zgomot la proba de drum',request_key='a'*32,updated_at=self.row['updated_at'])
        self.sender=AsyncMock(return_value={'messages':[{'id':'mechanic-meta'}],'delivery_status':'delivered'})
    def appointment(self):
        with connection(self.db) as c:
            c.row_factory=sqlite3.Row
            return dict(c.execute('SELECT * FROM scheduler_appointments WHERE id=1').fetchone())
    async def perform(self,**changes):
        return await return_to_work(self.db,1,{**self.data,**changes},'engineer',self.sender,str)
    async def test_old_return_moves_to_review_day_and_targets_mechanic_not_client(self):
        verify(self.db,1,dict(verified=True,engineer_name='Inginer test',updated_at=self.row['updated_at']),'engineer')
        before=self.appointment();result=await self.perform();after=self.appointment()
        self.assertEqual(after['status'],'in_lucru');self.assertEqual(result['notification_status'],'sent')
        for key in ['technician_id','registration','job_number','request_id']:self.assertEqual(before[key],after[key])
        self.assertEqual(after['start_at'],'2026-12-18T12:00');self.assertEqual(after['end_at'],'2026-12-18T12:30');self.assertEqual(after['estimated_hours'],0.5)
        self.assertEqual(result['review_date'],'2026-12-18')
        self.assertIn(self.data['reason'],after['completion_note']);self.assertEqual(listing(self.db,1),[])
        self.sender.assert_awaited_once();self.assertEqual(self.sender.await_args.args[0],'0700000001')
        self.assertEqual(self.sender.await_args.kwargs['kind'],'mechanic_recheck')
        self.assertIn('APP-TEST',self.sender.await_args.args[1]);self.assertIn(self.data['reason'],self.sender.await_args.args[1])
        self.assertIn('18.12.2026',self.sender.await_args.args[1]);self.assertIn('ÎNTÂRZIERE 1h',self.sender.await_args.args[1])
        with connection(self.db) as c:
            c.row_factory=sqlite3.Row
            self.assertTrue(active(c,1));self.assertEqual(c.execute('SELECT verified FROM vehicle_ready_inspections').fetchone()[0],0)
            self.assertEqual(history(c,1)[0]['reason'],self.data['reason'])
            previous=json.loads(c.execute('SELECT previous_appointment_json FROM vehicle_rechecks').fetchone()[0])
            self.assertEqual(previous['start_at'],before['start_at'])
        from scheduler import list_appointments
        today=list_appointments(self.db,'2026-12-18T00:00','2026-12-19T00:00')
        self.assertEqual(len(today),1);self.assertEqual(today[0]['id'],1)
        self.assertTrue(today[0]['recheck_open']);self.assertTrue(today[0]['recheck_awaiting_estimate'])
        self.assertEqual(list_appointments(self.db,'2026-12-16T00:00','2026-12-17T00:00'),[])
    async def test_persistent_key_replay_never_sends_or_returns_vehicle_again(self):
        first=await self.perform();second=await self.perform()
        self.assertEqual(first,second);self.sender.assert_awaited_once()
        with self.assertRaises(ValueError):await self.perform(request_key='b'*32)
        with self.assertRaises(ValueError):await self.perform(reason='Different return')
        self.sender.assert_awaited_once()

    async def test_audit_links_exact_calendar_reason_recipient_and_message_without_phone_exposure(self):
        from vehicle_recheck import audit
        await self.perform();before=self.appointment()
        row=audit(self.db,1)[0]
        self.assertTrue(row['visible_on_review_day']);self.assertTrue(row['reason_in_message'])
        self.assertTrue(row['recipient_matches_mechanic']);self.assertEqual(row['meta_id'],'mechanic-meta')
        self.assertEqual(row['delivery_status'],'delivered')
        self.assertNotIn('0700000001',json.dumps(row));self.assertNotIn('notification_phone',row)
        self.assertEqual(self.appointment(),before);self.sender.assert_awaited_once()
    async def test_required_fields_and_stale_state_do_not_change_anything(self):
        for data in [dict(return_confirmed=False),dict(return_confirmed='true'),dict(engineer_name=''),dict(reason=''),dict(reason='x'*2001),dict(request_key='bad'),dict(updated_at='stale')]:
            with self.subTest(data=data),self.assertRaises(ValueError):await self.perform(**data)
        self.assertEqual(self.appointment()['status'],'finalizat');self.sender.assert_not_awaited()
    async def test_uncertain_customer_send_blocks_return(self):
        with connection(self.db) as c:c.execute("INSERT INTO vehicle_ready_messages(appointment_id,actor,message,status) VALUES(1,'advisor','Client message','sending')")
        with self.assertRaises(ValueError):await self.perform()
        self.assertEqual(self.appointment()['status'],'finalizat');self.sender.assert_not_awaited()
    async def test_missing_contact_still_removes_false_ready_status_and_reports_failure(self):
        with connection(self.db) as c:c.execute("UPDATE scheduler_technicians SET phone='' WHERE id=77")
        result=await self.perform()
        self.assertEqual(self.appointment()['status'],'in_lucru');self.assertEqual(result['notification_status'],'missing_contact')
        self.assertTrue(result['warning']);self.sender.assert_not_awaited()
    async def test_network_uncertainty_is_recorded_and_never_automatically_retried(self):
        self.sender.side_effect=TimeoutError()
        result=await self.perform();again=await self.perform()
        self.assertEqual(result['notification_status'],'needs_review');self.assertTrue(result['warning'])
        self.assertEqual(again,result);self.sender.assert_awaited_once();self.assertEqual(self.appointment()['status'],'in_lucru')
    async def test_previous_customer_message_is_retained_and_new_cycle_requires_both_checks(self):
        with connection(self.db) as c:c.execute("UPDATE scheduler_appointments SET status='in_lucru' WHERE id=1")
        check=request_check(self.db,1,77,'mechanic','B01TST GATA')
        confirm_check(self.db,check['check']['id'],'mechanic',f"CONFIRM V{check['check']['id']}",77)
        old=listing(self.db,1)[0];self.data['updated_at']=old['updated_at']
        verify(self.db,1,dict(verified=True,engineer_name='Inginer test',updated_at=old['updated_at']),'engineer')
        client_sender=AsyncMock(return_value={'messages':[{'id':'old-client-meta'}]})
        await send(self.db,1,dict(vehicle_checked=True,message='Old collection message',updated_at=old['updated_at']),'advisor',client_sender,str)
        await self.perform()
        with connection(self.db) as c:
            c.row_factory=sqlite3.Row
            archived=json.loads(c.execute('SELECT previous_message_json FROM vehicle_rechecks').fetchone()[0])
            self.assertEqual(archived['meta_id'],'old-client-meta');self.assertEqual(c.execute('SELECT COUNT(*) FROM vehicle_ready_messages').fetchone()[0],0)
        self.assertEqual(confirm_check(self.db,check['check']['id'],'mechanic',f"CONFIRM V{check['check']['id']}",77)['status'],'already_processed')
        self.assertEqual(self.appointment()['status'],'in_lucru')
        new=request_check(self.db,1,77,'mechanic','B01TST GATA');self.assertEqual(self.appointment()['status'],'in_lucru')
        confirm_check(self.db,new['check']['id'],'mechanic',f"CONFIRM V{new['check']['id']}",77)
        current=listing(self.db,1)[0];self.assertFalse(current['inspected']);self.assertEqual(current['rechecks'][0]['state'],'completed')
        with self.assertRaises(ValueError):await send(self.db,1,dict(vehicle_checked=True,message='New collection message',updated_at=current['updated_at']),'advisor',client_sender,str)
        client_sender.assert_awaited_once()
        self.assertEqual(current['rechecks'][0]['previous_client_message']['message'],'Old collection message')
    async def test_native_import_and_administrative_resolution_preserve_return(self):
        import dsm_schedule_sync as sync
        native=dict(dsm_appointment_id='APP-TEST',dsm_native_appointment_id='42',dsm_resource_id='77',mechanic='Mecanic test',registration='B01TST',start_at='2026-12-16T08:30',end_at='2026-12-16T09:30',operations='Revizie')
        with connection(self.db) as c:c.execute("UPDATE scheduler_appointments SET dsm_appointment_id='APP-TEST',source='dsm_schedule_readonly' WHERE id=1")
        await self.perform()
        check=request_check(self.db,1,77,'mechanic','B01TST GATA')
        sync.sync_local_schedule(self.db,[{**native,'start_at':'2026-12-16T10:00','end_at':'2026-12-16T11:00'}])
        after=self.appointment();self.assertEqual(after['status'],'in_lucru');self.assertEqual(after['start_at'],'2026-12-18T12:00')
        with connection(self.db) as c:c.execute("UPDATE scheduler_appointments SET status='finalizat' WHERE request_id=?"+completion_guard(c),(5,))
        self.assertEqual(self.appointment()['status'],'in_lucru')
        # A passive DSM refresh must not invalidate the new mechanic question.
        self.assertEqual(confirm_check(self.db,check['check']['id'],'mechanic',f"CONFIRM V{check['check']['id']}",77)['status'],'confirmed')

    async def test_invalid_mechanic_contact_and_whatsapp_preflight_are_explicit(self):
        from fastapi import HTTPException
        def invalid(_):raise HTTPException(400,'Invalid phone')
        result=await return_to_work(self.db,1,self.data,'engineer',self.sender,invalid)
        self.assertEqual(result['notification_status'],'missing_contact');self.sender.assert_not_awaited()

    async def test_approved_window_refusal_never_claims_message_sent(self):
        from fastapi import HTTPException
        self.sender.side_effect=HTTPException(409,'No approved template')
        result=await self.perform()
        self.assertEqual(result['notification_status'],'not_sent');self.assertTrue(result['warning'])
        await self.perform();self.sender.assert_awaited_once()

    async def test_simultaneous_replay_does_not_duplicate_notification(self):
        import asyncio
        entered=asyncio.Event();release=asyncio.Event()
        async def hold(*args,**kwargs):
            entered.set();await release.wait()
            return {'messages':[{'id':'one-meta'}]}
        self.sender.side_effect=hold
        first=asyncio.create_task(self.perform())
        await entered.wait()
        duplicate=await self.perform()
        self.assertEqual(duplicate['notification_status'],'sending')
        release.set();await first;self.sender.assert_awaited_once()

    async def test_same_day_is_kept_and_replay_next_day_does_not_move_it_again(self):
        with connection(self.db) as c:c.execute("UPDATE scheduler_appointments SET start_at='2026-12-18T13:00',end_at='2026-12-18T14:00' WHERE id=1")
        await self.perform()
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,19,10,tzinfo=timezone.utc)):
            await self.perform()
        self.assertEqual(self.appointment()['start_at'],'2026-12-18T13:00');self.sender.assert_awaited_once()

    async def test_weekend_return_keeps_review_date_but_is_scheduled_next_workday(self):
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,18,22,30,tzinfo=timezone.utc)):
            result=await self.perform()
        self.assertEqual(result['review_date'],'2026-12-19')
        self.assertEqual(self.appointment()['start_at'],'2026-12-21T08:30')
        self.assertIn('21.12.2026',self.sender.await_args.args[1])

    async def test_early_friday_return_moves_on_closing_to_monday_once(self):
        from vehicle_recheck import rollover
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,18,13,50,tzinfo=timezone.utc)):
            await self.perform()
        self.assertEqual(self.appointment()['start_at'],'2026-12-18T15:50')
        before_close=rollover(self.db,datetime(2026,12,18,14,59,tzinfo=timezone.utc))
        self.assertEqual(before_close['moved'],[])
        at_close=datetime(2026,12,18,15,0,tzinfo=timezone.utc)
        preview=rollover(self.db,at_close,dry_run=True)
        self.assertEqual(preview['moved'][0]['date'],'2026-12-21')
        self.assertEqual(self.appointment()['start_at'],'2026-12-18T15:50')
        result=rollover(self.db,at_close)
        self.assertEqual(result['moved'][0]['appointment_id'],1)
        self.assertEqual(self.appointment()['start_at'],'2026-12-21T08:30')
        self.assertEqual(self.appointment()['technician_id'],77)
        self.assertEqual(rollover(self.db,at_close)['moved'],[])
        self.sender.assert_awaited_once()
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM scheduler_appointments').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM vehicle_recheck_rollovers').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM scheduler_notifications').fetchone()[0],0)

    async def test_cutoff_applies_every_workday_and_skips_weekend(self):
        from vehicle_recheck import review_interval
        row=dict(start_at='2026-12-01T10:00',end_at='2026-12-01T11:00')
        for day,target in ((14,15),(15,16),(16,17),(17,18),(18,21)):
            for hour,minute,expected in ((15,59,day),(16,0,target),(16,50,target)):
                with self.subTest(day=day,hour=hour,minute=minute):
                    start,end=review_interval(row,datetime(2026,12,day,hour,minute))
                    self.assertEqual(start[:10],f'2026-12-{expected:02d}')
                    self.assertEqual(start[11:],'10:00' if expected==day else '08:30')
                    self.assertEqual(end[11:],'11:00' if expected==day else '09:30')

    async def test_friday_1650_is_directly_monday_and_message_uses_actual_date(self):
        from vehicle_recheck import rollover
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,18,14,50,tzinfo=timezone.utc)):
            result=await self.perform()
        self.assertEqual(result['scheduled_start_at'],'2026-12-21T08:30')
        self.assertEqual(self.appointment()['start_at'],'2026-12-21T08:30')
        self.assertEqual(self.appointment()['technician_id'],77)
        self.assertIn('21.12.2026',self.sender.await_args.args[1])
        self.assertIn(self.data['reason'],self.sender.await_args.args[1])
        self.assertEqual(rollover(self.db,datetime(2026,12,18,15,0,tzinfo=timezone.utc))['moved'],[])
        self.sender.assert_awaited_once()

    async def test_late_weekday_return_catches_up_to_today_without_skipping_tomorrow(self):
        from vehicle_recheck import rollover
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,16,14,50,tzinfo=timezone.utc)):
            await self.perform()
        self.assertEqual(self.appointment()['start_at'],'2026-12-17T08:30')
        result=rollover(self.db,datetime(2026,12,18,7,0,tzinfo=timezone.utc))
        self.assertEqual(result['moved'][0]['date'],'2026-12-18')
        self.sender.assert_awaited_once()

    async def test_legacy_late_return_is_carried_before_closing(self):
        from vehicle_recheck import rollover
        await self.perform()
        with connection(self.db) as c:
            c.execute("UPDATE vehicle_rechecks SET created_at='2026-12-18 14:50:00'")
        result=rollover(self.db,datetime(2026,12,18,14,51,tzinfo=timezone.utc))
        self.assertEqual(result['moved'][0]['date'],'2026-12-21')
        self.assertEqual(rollover(self.db,datetime(2026,12,18,14,52,tzinfo=timezone.utc))['moved'],[])
        self.sender.assert_awaited_once()

    async def test_late_return_reuses_exact_continuation_instead_of_duplicating_monday(self):
        from vehicle_recheck import rollover
        with connection(self.db) as c:
            c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,registration,
                operations,estimated_hours,continued_from_id) VALUES(2,77,'2026-12-21T09:30','2026-12-21T17:00',
                'programat','B01TST','Continuare',7.5,1)''')
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,18,14,50,tzinfo=timezone.utc)):
            result=await self.perform()
        self.assertEqual(result['scheduled_start_at'],'2026-12-21T09:30')
        self.assertEqual(self.appointment()['start_at'],'2026-12-16T08:30')
        with connection(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM scheduler_appointments WHERE start_at LIKE '2026-12-21%'").fetchone()[0],1)
            self.assertTrue(active(c,2))
        check=rollover(self.db,datetime(2026,12,18,14,51,tzinfo=timezone.utc))
        self.assertEqual(check['moved'],[])
        self.assertEqual(check['covered'][0]['appointment_id'],2)
        self.sender.assert_awaited_once()

    async def test_existing_monday_continuation_is_reused_without_duplicate(self):
        from vehicle_recheck import rollover
        await self.perform()
        with connection(self.db) as c:
            c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,registration,
                operations,estimated_hours,continued_from_id) VALUES(2,77,'2026-12-21T08:30','2026-12-21T17:00',
                'programat','B01TST','Continuare',8.5,1)''')
        before=self.appointment()
        result=rollover(self.db,datetime(2026,12,18,16,0,tzinfo=timezone.utc))
        self.assertEqual(result['moved'][0]['appointment_id'],2);self.assertEqual(result['moved'][0]['end_at'],'2026-12-21T09:00')
        self.assertEqual(result['moved'][0]['date'],'2026-12-21');self.assertEqual(self.appointment(),before)

    async def test_closed_recheck_is_not_carried_forward(self):
        from vehicle_recheck import rollover,finish
        await self.perform()
        with connection(self.db) as c:
            finish(c,1)
            c.execute("UPDATE scheduler_appointments SET status='finalizat' WHERE id=1")
        before=self.appointment()
        self.assertEqual(rollover(self.db,datetime(2026,12,18,16,0,tzinfo=timezone.utc))['moved'],[])
        self.assertEqual(self.appointment(),before)

    async def test_same_plate_unrelated_job_is_not_used_as_a_continuation(self):
        from vehicle_recheck import rollover
        await self.perform()
        with connection(self.db) as c:
            c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,registration,
                operations,estimated_hours) VALUES(2,77,'2026-12-21T13:00','2026-12-21T14:00',
                'programat','B01TST','Altă comandă',1)''')
        result=rollover(self.db,datetime(2026,12,18,16,0,tzinfo=timezone.utc))
        self.assertEqual(result['moved'][0]['appointment_id'],1)
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT start_at,end_at FROM scheduler_appointments WHERE id=2').fetchone(),
                             ('2026-12-21T13:00','2026-12-21T14:00'))

    async def test_background_loop_runs_without_a_dashboard_visit(self):
        import app,asyncio
        value=dict(checked_at='test',checked=0,moved=[],covered=[],errors=[])
        with patch.object(app,'DB_PATH',self.db),patch('vehicle_recheck.rollover',return_value=value) as work, \
             patch.object(app.app.state,'vehicle_recheck_rollover_last_run',None,create=True), \
             patch.object(app.asyncio,'sleep',AsyncMock(side_effect=[None,asyncio.CancelledError()])):
            with self.assertRaises(asyncio.CancelledError):await app._vehicle_recheck_rollover_loop()
            work.assert_called_once_with(self.db)
            self.assertEqual(app.app.state.vehicle_recheck_rollover_last_run,value)

    async def test_missed_closing_catches_up_to_monday_and_then_tuesday(self):
        from vehicle_recheck import rollover
        await self.perform()
        first=rollover(self.db,datetime(2026,12,21,5,0,tzinfo=timezone.utc))
        self.assertEqual(first['moved'][0]['date'],'2026-12-21')
        second=rollover(self.db,datetime(2026,12,21,16,0,tzinfo=timezone.utc))
        self.assertEqual(second['moved'][0]['date'],'2026-12-22')
        self.assertEqual(self.appointment()['start_at'],'2026-12-22T08:30')
        self.sender.assert_awaited_once()

    async def test_return_after_friday_closing_is_directly_scheduled_monday(self):
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,18,15,1,tzinfo=timezone.utc)):
            result=await self.perform()
        self.assertEqual(result['review_date'],'2026-12-18')
        self.assertEqual(result['scheduled_start_at'],'2026-12-21T08:30')
        self.assertIn('21.12.2026',self.sender.await_args.args[1])

    async def test_future_booking_is_not_brought_back_without_authorization(self):
        with connection(self.db) as c:c.execute("UPDATE scheduler_appointments SET start_at='2026-12-21T13:00',end_at='2026-12-21T14:00' WHERE id=1")
        await self.perform()
        self.assertEqual(self.appointment()['start_at'],'2026-12-21T13:00')

    def busy(self, start, end, *, ident=20, technician=77):
        with connection(self.db) as c:
            c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,registration,
                operations,estimated_hours) VALUES(?,?,?,?,'programat','ALT99','Lucrare existentă',1)''',
                (ident,technician,start,end))

    def other_bookings(self):
        with connection(self.db) as c:
            return c.execute("SELECT * FROM scheduler_appointments WHERE registration='ALT99' ORDER BY id").fetchall()

    async def test_recheck_uses_half_hour_gap_not_old_full_day_or_another_mechanic(self):
        self.busy('2026-12-18T08:30','2026-12-18T13:00')
        self.busy('2026-12-18T13:30','2026-12-18T17:00',ident=21)
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET end_at='2026-12-16T17:00',estimated_hours=8.5 WHERE id=1")
        before=self.other_bookings()
        result=await self.perform()
        self.assertEqual((result['scheduled_start_at'],result['scheduled_end_at']),('2026-12-18T13:00','2026-12-18T13:30'))
        self.assertEqual(self.other_bookings(),before)
        self.assertEqual(self.appointment()['estimated_hours'],0.5)
        self.assertEqual(self.appointment()['technician_id'],77)
        self.assertIn('13:00–13:30',self.sender.await_args.args[1])

    async def test_late_return_uses_monday_gap_and_skips_too_short_gap(self):
        self.busy('2026-12-21T08:30','2026-12-21T10:00')
        self.busy('2026-12-21T10:20','2026-12-21T11:00',ident=21)
        self.busy('2026-12-21T11:45','2026-12-21T17:00',ident=22)
        before=self.other_bookings()
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,18,14,50,tzinfo=timezone.utc)):
            result=await self.perform()
        self.assertEqual((result['scheduled_start_at'],result['scheduled_end_at']),('2026-12-21T11:00','2026-12-21T11:30'))
        self.assertEqual(self.other_bookings(),before)

    async def test_full_monday_falls_back_to_first_free_workday_without_overlap(self):
        self.busy('2026-12-21T08:30','2026-12-21T17:00')
        before=self.other_bookings()
        with patch('vehicle_recheck.review_time',return_value=datetime(2026,12,18,14,50,tzinfo=timezone.utc)):
            result=await self.perform()
        self.assertEqual(result['scheduled_start_at'],'2026-12-22T08:30')
        self.assertIn('22.12.2026',self.sender.await_args.args[1])
        self.assertEqual(self.other_bookings(),before)

    async def test_no_free_gap_rolls_back_return_and_does_not_notify(self):
        self.busy('2026-12-01T08:30','2027-02-01T17:00')
        before=self.appointment()
        with self.assertRaisesRegex(ValueError,'interval liber'):
            await self.perform()
        self.assertEqual(self.appointment(),before)
        self.sender.assert_not_awaited()
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM vehicle_rechecks').fetchone()[0],0)

    async def test_rollover_fits_free_gap_and_never_resizes_other_jobs(self):
        from vehicle_recheck import rollover
        await self.perform()
        self.busy('2026-12-21T08:30','2026-12-21T14:00')
        self.busy('2026-12-21T14:30','2026-12-21T17:00',ident=21)
        before=self.other_bookings()
        result=rollover(self.db,datetime(2026,12,18,15,0,tzinfo=timezone.utc))
        self.assertEqual(result['moved'][0]['start_at'],'2026-12-21T14:00')
        self.assertEqual(result['moved'][0]['end_at'],'2026-12-21T14:30')
        self.assertEqual(self.other_bookings(),before)
        self.assertEqual(rollover(self.db,datetime(2026,12,18,15,1,tzinfo=timezone.utc))['moved'],[])
        self.sender.assert_awaited_once()

    async def test_mechanic_repair_estimate_uses_several_gaps_without_cascade(self):
        from scheduler import mark_appointment_incomplete
        await self.perform()
        self.busy('2026-12-18T13:00','2026-12-18T14:00')
        self.busy('2026-12-18T15:00','2026-12-18T16:30',ident=21)
        before=self.other_bookings()
        result=mark_appointment_incomplete(self.db,1,2,'Necesită încă două ore')
        self.assertEqual(result['shifted_count'],0);self.assertEqual(result['notifications'],[])
        self.assertEqual(self.other_bookings(),before)
        with connection(self.db) as c:
            children=c.execute("SELECT start_at,end_at,estimated_hours FROM scheduler_appointments WHERE continued_from_id=1 AND status!='anulat' ORDER BY start_at").fetchall()
        self.assertEqual(children,[('2026-12-18T12:30','2026-12-18T13:00',0.5),('2026-12-18T14:00','2026-12-18T15:00',1),('2026-12-18T16:30','2026-12-18T17:00',0.5)])

    async def test_no_room_for_estimate_preserves_calendar_and_current_recheck(self):
        from scheduler import mark_appointment_incomplete
        await self.perform()
        self.busy('2026-12-18T12:30','2027-02-01T17:00')
        before=self.appointment();others=self.other_bookings()
        with self.assertRaisesRegex(ValueError,'suficient timp liber'):
            mark_appointment_incomplete(self.db,1,2,'Necesită remediere')
        self.assertEqual(self.appointment(),before);self.assertEqual(self.other_bookings(),others)
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM scheduler_appointments WHERE continued_from_id=1').fetchone()[0],0)

    async def test_repair_uses_half_hour_chunks_in_irregular_gaps(self):
        from scheduler import mark_appointment_incomplete
        await self.perform()
        self.busy('2026-12-18T13:15','2026-12-18T14:00')
        self.busy('2026-12-18T14:30','2026-12-18T17:00',ident=21)
        result=mark_appointment_incomplete(self.db,1,1,'Remediere')
        self.assertEqual(len(result['continuation_ids']),2)
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT SUM(estimated_hours) FROM scheduler_appointments WHERE continued_from_id=1').fetchone()[0],1)

    async def test_mechanic_reference_selects_next_gap_not_last_future_day(self):
        import app
        from scheduler import mark_appointment_incomplete
        await self.perform()
        self.busy('2026-12-18T13:00','2026-12-18T14:00')
        self.busy('2026-12-18T15:00','2026-12-18T17:00',ident=21)
        result=mark_appointment_incomplete(self.db,1,2,'Remediere')
        with patch.object(app,'DB_PATH',self.db),patch('vehicle_recheck.review_time',return_value=datetime(2026,12,18,11,30,tzinfo=timezone.utc)):
            self.assertEqual(app._mechanic_appointment(77,'APP-TEST')['id'],result['continuation_ids'][1])
        with patch.object(app,'DB_PATH',self.db),patch('vehicle_recheck.review_time',return_value=datetime(2026,12,20,10,0,tzinfo=timezone.utc)):
            self.assertEqual(app._mechanic_appointment(77,'APP-TEST')['id'],result['continuation_ids'][2])

    async def test_existing_repair_estimate_is_not_silently_shortened_by_rollover(self):
        from vehicle_recheck import rollover
        await self.perform()
        with connection(self.db) as c:
            c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,registration,
                operations,estimated_hours,continued_from_id) VALUES(2,77,'2026-12-21T08:30','2026-12-21T17:00',
                'programat','B01TST','Remediere estimată',8.5,1)''')
            c.execute("INSERT INTO scheduler_mechanic_messages(technician_id,appointment_id,sender,message,action,status) VALUES(77,1,'mechanic','Întârziere 2 zile','delay','processed')")
        result=rollover(self.db,datetime(2026,12,18,15,0,tzinfo=timezone.utc))
        self.assertEqual(result['moved'],[]);self.assertEqual(result['covered'][0]['appointment_id'],2)
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT end_at,estimated_hours FROM scheduler_appointments WHERE id=2').fetchone(),('2026-12-21T17:00',8.5))

    async def test_regular_delay_without_engineer_recheck_keeps_existing_behavior(self):
        from scheduler import mark_appointment_incomplete
        self.busy('2026-12-17T10:00','2026-12-17T11:00')
        result=mark_appointment_incomplete(self.db,1,2,'Întârziere obișnuită')
        self.assertEqual(result['shifted_count'],1)
        self.assertNotIn('recheck_slots',result)
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT start_at,end_at FROM scheduler_appointments WHERE id=20').fetchone(),('2026-12-17T10:30','2026-12-17T11:30'))

    async def test_two_returns_book_distinct_free_slots_with_same_mechanic(self):
        import asyncio
        with connection(self.db) as c:
            c.execute('''INSERT INTO scheduler_appointments(id,technician_id,start_at,end_at,status,registration,operations,estimated_hours,completion_note)
                VALUES(2,77,'2026-12-16T10:00','2026-12-16T11:00','finalizat','ALT02','Lucrare',1,'GATA')''')
        second=listing(self.db,2)[0]
        data={**self.data,'request_key':'b'*32,'updated_at':second['updated_at']}
        first,other=await asyncio.gather(self.perform(),return_to_work(self.db,2,data,'engineer',self.sender,str))
        self.assertEqual(first['scheduled_start_at'],'2026-12-18T12:00')
        self.assertEqual(other['scheduled_start_at'],'2026-12-18T12:30')

    async def test_mechanic_delay_targets_todays_return_instead_of_future_same_job(self):
        import app
        from scheduler import list_appointments
        with connection(self.db) as c:
            c.execute("UPDATE scheduler_appointments SET job_number='APP-4321',request_id=NULL WHERE id=1")
            c.execute('''INSERT INTO scheduler_appointments
                (id,technician_id,start_at,end_at,status,registration,phone,job_number,operations,estimated_hours)
                VALUES(2,77,'2026-12-21T10:00','2026-12-21T11:00','programat','B01TST','0700000002','APP-4321','Alt bloc',1)''')
        await self.perform()
        with patch.object(app,'DB_PATH',self.db),patch.object(app,'_is_beta_test_phone',return_value=False), \
             patch.object(app,'send_whatsapp_text',AsyncMock()),patch.object(app,'_log_mechanic_message_for_request',Mock()):
            self.assertEqual(app._mechanic_appointment(77,'APP-4321')['id'],1)
            self.assertTrue(await app._route_mechanic_message('40700000001','APP-4321 ÎNTÂRZIERE 2h'))
        self.assertEqual(self.appointment()['status'],'neterminat')
        today=list_appointments(self.db,'2026-12-18T00:00','2026-12-19T00:00')
        returned=next(a for a in today if a['id']==1)
        self.assertTrue(returned['recheck_open']);self.assertFalse(returned['recheck_awaiting_estimate'])
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT SUM(estimated_hours) FROM scheduler_appointments WHERE continued_from_id=1').fetchone()[0],2)
            child=c.execute('SELECT id,start_at FROM scheduler_appointments WHERE continued_from_id=1').fetchone()
            self.assertTrue(child[1].startswith('2026-12-18'))
            self.assertTrue(active(c,child[0]))
            c.execute("UPDATE scheduler_appointments SET status='finalizat' WHERE request_id IS NULL"+completion_guard(c))
            self.assertEqual(c.execute('SELECT status FROM scheduler_appointments WHERE id=?',(child[0],)).fetchone()[0],'programat')
        continuation=next(a for a in list_appointments(self.db,'2026-12-18T00:00','2026-12-19T00:00') if a['id']==child[0])
        self.assertTrue(continuation['recheck_open']);self.assertFalse(continuation['recheck_awaiting_estimate'])
        new=request_check(self.db,child[0],77,'mechanic','APP-4321 GATA')
        confirm_check(self.db,new['check']['id'],'mechanic',f"CONFIRM V{new['check']['id']}",77)
        current=listing(self.db,child[0])[0]
        self.assertFalse(current['inspected']);self.assertEqual(current['rechecks'][0]['state'],'completed')
        with connection(self.db) as c:self.assertFalse(active(c,1))

if __name__=='__main__':
    import unittest
    unittest.main()
