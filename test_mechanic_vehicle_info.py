from contextlib import closing
from datetime import datetime, timedelta
import gc
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import app
import scheduler
import dsm_schedule_vehicles as vehicles
import mechanic_vehicle_info as info


class NativeVehicleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.detail = dict(carId='31', carNumber='B700TST', code='APP-700')
        self.car = dict(car_id='31', car_auto_number='B700TST', car_body_series='WBA00000000000001',
                        car_brand__name='Volkswagen', car_model__name='Passat B8', car_manufacture_year='2018', car_engine='2.0 TDI')

    async def test_exact_native_vehicle_label_without_contact_reads(self):
        with patch('dsm_booking_reconciliation.read_appointment', AsyncMock(return_value=self.detail)), \
             patch('dsm_pre_reception.call', AsyncMock(return_value=self.car)) as read:
            result = await vehicles.read_vehicle('700', 'B 700 TST', 'APP-700')
        self.assertEqual(result['vehicle'], 'Volkswagen Passat B8, 2018, 2.0 TDI')
        read.assert_awaited_once_with('/special/car/get_car', {'car_id': '31'})
        self.assertNotIn('vin', result)
        self.assertNotIn('phone', result)

    async def test_wrong_appointment_or_car_identity_never_supplies_model(self):
        variants = [({'code': 'APP-999'}, {}), ({'carNumber': 'B999TST'}, {}), ({'carId': '1'}, {}),
                    ({}, {'car_id': '99'}), ({}, {'car_auto_number': 'B999TST'}),
                    ({'carVin': 'WBA00000000000002'}, {})]
        for detail, car in variants:
            with self.subTest(detail=detail, car=car), \
                 patch('dsm_booking_reconciliation.read_appointment', AsyncMock(return_value={**self.detail, **detail})), \
                 patch('dsm_pre_reception.call', AsyncMock(return_value={**self.car, **car})), self.assertRaises(ValueError):
                await vehicles.read_vehicle('700', 'B700TST', 'APP-700')

    async def test_missing_make_model_and_read_failures_are_reported_truthfully(self):
        with self.assertRaises(ValueError):
            vehicles.label({'car_brand__name': 'BMW'})
        rows = [dict(dsm_native_appointment_id='700', dsm_appointment_id='APP-700', registration='B700TST', vehicle='')]
        with patch.object(vehicles, 'read_vehicle', AsyncMock(side_effect=RuntimeError('offline'))):
            warnings = await vehicles.enrich(rows)
        self.assertEqual(rows[0]['vehicle'], '')
        self.assertEqual(warnings, [{'appointment': 'APP-700', 'vehicle_status': 'unconfirmed'}])

    async def test_multiday_slices_read_one_native_identity(self):
        rows = [dict(dsm_native_appointment_id='700', dsm_appointment_id='APP-700@'+day, registration='B700TST', vehicle='')
                for day in ('2026-12-21', '2026-12-22')]
        with patch.object(vehicles, 'read_vehicle', AsyncMock(return_value={'vehicle': 'BMW Seria 3'})) as read:
            self.assertEqual(await vehicles.enrich(rows), [])
        read.assert_awaited_once()
        self.assertTrue(all(row['vehicle'] == 'BMW Seria 3' for row in rows))

    async def test_missing_or_incomplete_chassis_does_not_confirm_engine_or_year(self):
        for value in ('', None, 'incomplet', '0'*17, 'WBA0000000000000I'):
            car = {**self.car, 'car_body_series': value}
            with self.subTest(value=value):
                # All-zero placeholders must also remain unconfirmed.
                text = vehicles.label(car)
                self.assertIn('Volkswagen Passat B8', text)
                self.assertIn('de verificat', text)
                self.assertNotIn('2018', text)
                self.assertNotIn('2.0 TDI', text)

    async def test_refresh_replaces_cached_identity_and_never_returns_chassis(self):
        rows = [dict(dsm_native_appointment_id='700', dsm_appointment_id='APP-700',
                     registration='B700TST', vehicle='Old model, 2006, OLDENGINE')]
        with patch('dsm_booking_reconciliation.read_appointment', AsyncMock(return_value=self.detail)), \
             patch('dsm_pre_reception.call', AsyncMock(return_value={**self.car, 'car_body_series': ''})):
            await vehicles.enrich(rows, refresh=True)
        self.assertIn('de verificat', rows[0]['vehicle'])
        self.assertNotIn('OLDENGINE', rows[0]['vehicle'])
        self.assertFalse(rows[0]['vin_present'])
        self.assertEqual(rows[0]['vehicle_status'], 'missing_chassis')
        self.assertNotIn('car_body_series', rows[0])

    async def test_failed_fresh_lookup_does_not_reuse_stale_engine(self):
        rows = [dict(dsm_native_appointment_id='700', dsm_appointment_id='APP-700',
                     registration='B700TST', vehicle='Old model, OLDENGINE')]
        with patch.object(vehicles, 'read_vehicle', AsyncMock(side_effect=RuntimeError('offline'))):
            warnings = await vehicles.enrich(rows, refresh=True)
        self.assertEqual(rows[0]['vehicle_status'], 'unconfirmed')
        self.assertNotIn('OLDENGINE', rows[0]['vehicle'])
        self.assertTrue(warnings)


class MechanicVehicleInfoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.temp.name)/'test.db'
        scheduler.init_scheduler_db(self.db)
        self.tech = scheduler.save_technician(self.db, {'name': 'STAFF FIXTURE', 'phone': '0700100003', 'skills': {'revizie': 5, 'frane': 5}})
        self.day = (datetime.now()+timedelta(days=1)).date().isoformat()
        self.booking = scheduler.create_appointment(self.db, dict(technician_id=self.tech['id'], registration='B700TST',
            vehicle='', job_number='B700TST / APP-700', operations='Revizie ulei și filtre',
            start_at=self.day+'T08:30', end_at=self.day+'T09:30'))
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE scheduler_appointments SET dsm_native_appointment_id='700',dsm_appointment_id='APP-700',customer_name='PRIVATE OWNER',phone='0700100999' WHERE id=?", (self.booking['id'],))
        for mock in (patch.object(app, 'DB_PATH', self.db), patch.object(app, '_is_beta_test_phone', return_value=False),
                     patch.object(app, '_log_conversation'), patch.object(vehicles, 'read_vehicle', AsyncMock(return_value={'vehicle': 'Volkswagen Passat B8, 2018, 2.0 TDI'}))):
            mock.start()
            self.addCleanup(mock.stop)

    def current(self):
        return scheduler.get_appointment(self.db, self.booking['id'])

    async def test_tomorrow_vehicle_query_enriches_only_label_and_exposes_no_customer_data(self):
        before = self.current()
        reply = await info.answer(self.db, self.tech['id'], 'Ce mașină este B700TST mâine?', None, app._appointment_matches_reference)
        self.assertIn('Volkswagen Passat B8', reply)
        self.assertIn('2018', reply)
        self.assertIn('Revizie ulei și filtre', reply)
        self.assertIn('08:30', reply)
        self.assertNotIn('PRIVATE OWNER', reply)
        self.assertNotIn('0700100999', reply)
        after = self.current()
        self.assertEqual(after.pop('vehicle'), 'Volkswagen Passat B8, 2018, 2.0 TDI')
        before.pop('vehicle')
        self.assertEqual(before, after)

    async def test_preview_reads_identity_without_persisting(self):
        rows = [self.current()]
        await vehicles.enrich_appointments(self.db, rows, persist=False)
        self.assertIn('Passat', rows[0]['vehicle'])
        self.assertIsNone(self.current()['vehicle'])

    async def test_automatic_continuation_reads_parent_vehicle_without_moving_blocks(self):
        child = scheduler.create_appointment(self.db, dict(technician_id=self.tech['id'], registration='B700TST',
            job_number='B700TST / APP-700', operations='Revizie ulei și filtre', start_at=self.day+'T10:00', end_at=self.day+'T11:00'))
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('UPDATE scheduler_appointments SET continued_from_id=? WHERE id=?', (self.booking['id'], child['id']))
        rows = [scheduler.get_appointment(self.db, child['id'])]
        await vehicles.enrich_appointments(self.db, rows)
        self.assertIn('Passat', rows[0]['vehicle'])
        stored = scheduler.get_appointment(self.db, child['id'])
        self.assertEqual(stored['start_at'], self.day+'T10:00')
        self.assertEqual(stored['continued_from_id'], self.booking['id'])
        candidates = info.candidates(self.db, self.tech['id'], 'APP-700', 'APP-700', app._appointment_matches_reference)
        self.assertEqual(len(candidates), 1)

    async def test_concurrent_car_edit_is_not_overwritten(self):
        async def change(*args):
            with closing(sqlite3.connect(self.db)) as conn, conn:
                conn.execute("UPDATE scheduler_appointments SET registration='B999TST' WHERE id=?", (self.booking['id'],))
            return {'vehicle': 'Old vehicle label'}
        with patch.object(vehicles, 'read_vehicle', AsyncMock(side_effect=change)):
            rows = [self.current()]
            await vehicles.enrich_appointments(self.db, rows)
        self.assertEqual(self.current()['registration'], 'B999TST')
        self.assertIsNone(self.current()['vehicle'])

    async def test_known_staff_bare_plate_gets_information_without_customer_intake_or_claim(self):
        with patch.object(app, '_technician_for_sender', return_value=self.tech), \
             patch.object(app, 'send_whatsapp_text', AsyncMock()) as send, \
             patch.object(app, '_claim_mechanic_booking', AsyncMock()) as claim:
            self.assertTrue(await app._route_mechanic_message('40700100003', 'B700TST'))
        claim.assert_not_awaited()
        send.assert_awaited_once()
        self.assertEqual(send.await_args.args[0], '40700100003')
        self.assertIn('Volkswagen Passat B8', send.await_args.args[1])
        self.assertEqual(self.current()['status'], 'programat')

    async def test_customer_cannot_trigger_staff_information_lookup(self):
        with patch.object(app, '_technician_for_sender', return_value=None), \
             patch.object(info, 'answer', AsyncMock()) as lookup:
            self.assertFalse(await app._route_mechanic_message('40700100004', 'Ce mașină este APP-700?'))
        lookup.assert_not_awaited()

    async def test_explicit_question_during_pending_completion_does_not_finish_or_consume_command(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO scheduler_mechanic_messages(technician_id,sender,message,action,status) VALUES(?,?,'GATA','command_missing_reference','awaiting_reference')", (self.tech['id'], '40700100003'))
        with patch.object(app, '_technician_for_sender', return_value=self.tech), \
             patch.object(app, 'send_whatsapp_text', AsyncMock()) as send:
            self.assertTrue(await app._route_mechanic_message('40700100003', 'Ce mașină este APP-700?'))
        self.assertIn('Passat', send.await_args.args[1])
        self.assertEqual(self.current()['status'], 'programat')
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('SELECT status FROM scheduler_mechanic_messages').fetchone()[0], 'awaiting_reference')

    async def test_ambiguous_plate_requests_exact_app_without_guessing(self):
        scheduler.create_appointment(self.db, dict(technician_id=self.tech['id'], registration='B700TST',
            job_number='APP-701', operations='Frâne', start_at=self.day+'T10:30', end_at=self.day+'T11:30'))
        reply = await info.answer(self.db, self.tech['id'], 'B700TST', None, app._appointment_matches_reference)
        self.assertIn('mai multe programări', reply)
        self.assertIn('APP-700', reply)
        self.assertIn('APP-701', reply)
        self.assertIsNone(self.current()['vehicle'])

    async def test_evening_program_contains_model_in_both_freeform_and_template(self):
        rows = [self.current()]
        await vehicles.enrich_appointments(self.db, rows)
        message = app._technician_schedule_message(self.tech, rows, datetime.fromisoformat(self.day))
        template = app._technician_schedule_template_payload(rows)
        self.assertIn('Volkswagen Passat B8', message)
        self.assertIn('Volkswagen Passat B8', template)
        self.assertIn('Detalii', message)
        self.assertNotIn('\n', template)

    async def test_all_mechanics_refresh_existing_labels_without_moving_their_jobs(self):
        second = scheduler.save_technician(self.db, {'name': 'SECOND STAFF', 'phone': '0700100005', 'skills': {'revizie': 5}})
        booking = scheduler.create_appointment(self.db, dict(technician_id=second['id'], registration='B701TST',
            vehicle='Wrong cached model', job_number='APP-701', operations='Revizie',
            start_at=self.day+'T08:30', end_at=self.day+'T09:30'))
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE scheduler_appointments SET dsm_native_appointment_id='701',dsm_appointment_id='APP-701' WHERE id=?", (booking['id'],))
        for tech_id, booking_id, reference in ((self.tech['id'], self.booking['id'], 'APP-700'), (second['id'], booking['id'], 'APP-701')):
            before = scheduler.get_appointment(self.db, booking_id)
            reply = await info.answer(self.db, tech_id, 'Detalii '+reference, reference, app._appointment_matches_reference)
            self.assertIn('Volkswagen Passat B8', reply)
            after = scheduler.get_appointment(self.db, booking_id)
            self.assertEqual(before['technician_id'], after['technician_id'])
            self.assertEqual(before['start_at'], after['start_at'])

    def test_long_program_keeps_all_vehicle_identities_within_whatsapp_template_limit(self):
        rows = [dict(id=i, registration=f'B{i}TST', job_number=f'B{i}TST / APP-{i}',
                     vehicle='Volkswagen Passat B8, 2018, 2.0 TDI', operations='Lucrare detaliată '*80,
                     start_at=self.day+'T08:30', end_at=self.day+'T09:00') for i in range(700, 717)]
        text = app._technician_schedule_template_payload(rows)
        self.assertLessEqual(len(text), 1024)
        for row in rows:
            self.assertIn(row['registration'], text)
            self.assertIn('APP-'+str(row['id']), text)
        self.assertEqual(text.count('Volkswagen'), 17)

    def test_query_syntax_includes_foreign_and_temporary_numbers_without_matching_commands(self):
        for text in ('B700TST', 'PH 68 Y R S', 'HH1250A', 'PH012559', 'APP-700', 'Detalii APP-700', 'Ce model este PH012559?'):
            self.assertTrue(info.is_query(text), text)
        self.assertTrue(info.has_plate('Ce mașină este PH 68 Y R S?', 'PH68YRS'))
        self.assertFalse(info.has_plate('B700TSTA', 'B700TST'))
        self.assertFalse(info.is_query('APP-700 întârziere 2 ore'))


if __name__ == '__main__':
    unittest.main()
