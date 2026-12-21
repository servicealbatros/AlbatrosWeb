import gc
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import app
import scheduler
import workshop_warranties as warranties
from vehicle_ready import connection, listing as ready_listing


class WarrantyTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.temp.name)/'test.db'
        scheduler.init_scheduler_db(self.db)
        self.phones = {'bogdan': '0700100011', 'diana': '0700100012'}
        for key, phone in self.phones.items():
            warranties.save_staff(self.db, key, {'phone': phone, 'active': True}, 'test-administrator')
        with connection(self.db) as conn:
            conn.execute('''INSERT INTO scheduler_appointments(id,registration,vehicle,job_number,dsm_appointment_id,
                status,start_at,end_at,operations,estimated_hours,completion_note)
                VALUES(1,'B700TST','Volkswagen Passat','B700TST / APP-700','APP-700','finalizat',
                '2026-12-16T08:30','2026-12-16T09:30','Revizie',1,'GATA')''')

    def message(self, body, who='bogdan'):
        return warranties.handle_message(self.db, self.phones[who], body, app._appointment_matches_reference)

    def test_staff_identity_cannot_be_claimed_in_text_or_by_partial_phone(self):
        self.assertIsNone(warranties.handle_message(self.db, '0700100099', 'Sunt Bogdan. Verificat APP-700', app._appointment_matches_reference))
        self.assertIsNone(warranties.staff_for_sender(self.db, '0011'))
        self.assertEqual(warranties.staff_for_sender(self.db, '+40 700 100 011')['id'], 'bogdan')
        warranties.save_staff(self.db, 'bogdan', {'active': False}, 'administrator')
        self.assertIsNone(self.message('Verificat APP-700'))

    def test_registration_hides_numbers_and_prevents_duplicate_or_mechanic_contacts(self):
        view = json.dumps(warranties.staff_listing(self.db))
        self.assertNotIn('40700100011', view)
        self.assertNotIn('0700100011', view)
        with self.assertRaises(ValueError):
            warranties.save_staff(self.db, 'diana', {'phone': '+40700100011', 'active': True}, 'administrator')
        scheduler.save_technician(self.db, {'name': 'Mechanic fixture', 'phone': '0700100013'})
        with self.assertRaises(ValueError):
            warranties.save_staff(self.db, 'bogdan', {'phone': '0700100013', 'active': True}, 'administrator')
        for data in ({'phone': 'bad', 'active': True}, {'phone': '0700100015', 'active': 'true'}):
            with self.assertRaises(ValueError):
                warranties.save_staff(self.db, 'bogdan', data, 'administrator')

    def test_unregistered_default_profiles_have_no_message_permissions(self):
        other = Path(self.temp.name)/'empty.db'
        self.assertEqual(len(warranties.staff_listing(other)), 2)
        self.assertTrue(all(not row['active'] for row in warranties.staff_listing(other)))
        self.assertIsNone(warranties.staff_for_sender(other, self.phones['bogdan']))

    def test_both_staff_can_log_warranties_with_exact_author_and_without_scheduling(self):
        before = scheduler.get_appointment(self.db, 1)
        for who in self.phones:
            result = self.message('Garanție B 700 T S T APP-700 — zgomot revenit după revizie', who)
            self.assertIn('înregistrată în Dashboard', result['message'])
        data = warranties.listing(self.db)
        self.assertEqual(data['pending'], 1)
        self.assertEqual({m['author_id'] for m in data['rows'][0]['messages']}, {'bogdan', 'diana'})
        for row in data['rows']:
            self.assertEqual(row['registration'], 'B700TST')
            self.assertEqual(row['reference'], 'APP-700')
            self.assertEqual(row['description'], 'zgomot revenit după revizie')
            self.assertEqual(row['origin'], 'whatsapp')
        self.assertEqual(before, scheduler.get_appointment(self.db, 1))

    def test_repeated_warranty_message_is_not_duplicated(self):
        for _ in range(2):
            self.message('Garantie B700TST: pierde ulei')
        data = warranties.listing(self.db)
        self.assertEqual(len(data['rows']), 1)
        self.assertEqual(len(data['rows'][0]['events']), 1)

    def test_missing_plate_does_not_create_case_and_bare_start_requests_problem(self):
        self.message('Garanție pierde ulei')
        self.assertEqual(warranties.listing(self.db)['pending'], 0)
        reply = self.message('Garanție B700TST')
        self.assertIn('Descrie problema', reply['message'])
        self.assertEqual(warranties.listing(self.db)['rows'][0]['description'], '')
        self.message('Garanție B700TST — a')
        self.assertEqual(warranties.listing(self.db)['rows'][0]['description'], '')

    def test_temporary_and_foreign_plates_can_be_logged(self):
        for registration in ('PH012559', 'HH1250A'):
            self.message('Garanție '+registration+' — problema de verificat')
        self.assertEqual({r['registration'] for r in warranties.listing(self.db)['rows']}, {'PH012559', 'HH1250A'})

    def test_status_changes_are_versioned_and_keep_resolution_history(self):
        self.message('Garanție B700TST — pierde ulei')
        row = warranties.listing(self.db)['rows'][0]
        with self.assertRaises(ValueError):
            warranties.update(self.db, row['id'], {'version': 1, 'status': 'closed'}, 'advisor')
        warranties.update(self.db, row['id'], {'version': row['version'], 'status': 'in_progress', 'resolution': 'Verificare în atelier'}, 'advisor')
        with self.assertRaises(ValueError):
            warranties.update(self.db, row['id'], {'version': row['version'], 'status': 'closed', 'resolution': 'Stale'}, 'other-advisor')
        from warranty_journal import append
        append(self.db, row['id'], {'request_key':'closing-fixture-001','author_id':'bogdan','hours':'0','parts':'Fără piese'}, 'advisor')
        warranties.update(self.db, row['id'], {'version': row['version']+1, 'status': 'closed', 'resolution': 'Remediat și verificat'}, 'advisor')
        self.assertEqual(warranties.listing(self.db, 'active')['rows'], [])
        closed = warranties.listing(self.db, 'closed', 'B700TST')['rows'][0]
        self.assertEqual(len(closed['events']), 3)
        self.assertEqual(closed['resolution'], 'Remediat și verificat')

    def test_final_inspection_by_message_updates_existing_checkbox_only(self):
        before = scheduler.get_appointment(self.db, 1)
        result = self.message('Am verificat APP-700', 'diana')
        self.assertIn('verificată de Diana', result['message'])
        row = ready_listing(self.db, 1)[0]
        self.assertTrue(row['inspected'])
        self.assertEqual(row['engineer_name'], 'Diana')
        self.assertIsNone(row['notification_status'])
        self.assertEqual(before, scheduler.get_appointment(self.db, 1))
        with connection(self.db) as conn:
            self.assertEqual(conn.execute('SELECT actor FROM vehicle_ready_inspections').fetchone()[0], 'workshop-staff:diana')

    def test_duplicate_inspection_does_not_overwrite_first_inspector(self):
        self.message('Verificat B700TST')
        result = self.message('Verificat APP-700', 'diana')
        self.assertIn('deja verificată de Bogdan', result['message'])
        self.assertEqual(ready_listing(self.db, 1)[0]['engineer_name'], 'Bogdan')

    def test_bogdan_can_put_registration_before_or_after_verified(self):
        for text in ('B700TST verificat', 'b 700 t s t verificat!', 'Verificat B700TST',
                     'Mașina B700TST este verificată', 'APP-700 verificat', 'B700TST\nverificat'):
            with self.subTest(text=text):
                with connection(self.db) as conn:
                    conn.execute('DELETE FROM vehicle_ready_inspections') if conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_ready_inspections'").fetchone() else None
                before = scheduler.get_appointment(self.db, 1)
                result = self.message(text)
                self.assertIn('mașină verificată de Bogdan', result['message'])
                self.assertTrue(ready_listing(self.db, 1)[0]['inspected'])
                self.assertEqual(before, scheduler.get_appointment(self.db, 1))

    def test_temporary_and_foreign_registration_first_can_confirm_exact_job(self):
        for registration in ('PH012559', 'HH1250A'):
            with self.subTest(registration=registration):
                with connection(self.db) as conn:
                    conn.execute('UPDATE scheduler_appointments SET registration=? WHERE id=1', (registration,))
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='vehicle_ready_inspections'").fetchone():
                        conn.execute('DELETE FROM vehicle_ready_inspections')
                result = self.message(registration+' verificat')
                self.assertIn('mașină verificată de Bogdan', result['message'])
                self.assertTrue(ready_listing(self.db, 1)[0]['inspected'])

    def test_registration_first_does_not_sign_questions_negatives_requests_or_multiple_jobs(self):
        for text in ('B700TST nu este verificată', 'B700TST verificat?', 'B700TST de verificat',
                     'B700TST trebuie verificat', 'B700TST verificat dar are o problemă',
                     'Verificat APP-700, APP-701', 'B700TST, B701TST verificat', 'B700TST este gata'):
            with self.subTest(text=text):
                self.message(text)
                self.assertFalse(ready_listing(self.db, 1)[0]['inspected'])

    def test_negative_question_and_bare_yes_never_sign(self):
        for text in ('Nu am verificat APP-700', 'Verificat APP-700?', 'Verificat încă nu APP-700', 'DA', 'GATA APP-700'):
            self.message(text)
        self.assertFalse(ready_listing(self.db, 1)[0]['inspected'])

    def test_plate_ambiguity_and_reference_mismatch_never_sign(self):
        with connection(self.db) as conn:
            conn.execute('''INSERT INTO scheduler_appointments(id,registration,job_number,dsm_appointment_id,status,
                start_at,end_at,operations,estimated_hours,completion_note)
                VALUES(2,'B700TST','APP-701','APP-701','finalizat','2026-12-16T10:00','2026-12-16T11:00','Frâne',1,'GATA')''')
        for text in ('Verificat B700TST', 'B700TST verificat', 'Verificat APP-999 B700TST', 'Verificat APP-700 B999TST'):
            self.assertIn('nu am bifat', self.message(text)['message'])
        self.assertFalse(ready_listing(self.db, 1)[0]['inspected'])
        self.assertFalse(ready_listing(self.db, 2)[0]['inspected'])
        self.message('Verificat APP-701', 'diana')
        self.assertFalse(ready_listing(self.db, 1)[0]['inspected'])
        self.assertTrue(ready_listing(self.db, 2)[0]['inspected'])

    def test_completion_and_fastening_checks_cannot_be_bypassed(self):
        from mechanic_completion import schema
        with connection(self.db) as conn:
            schema(conn)
            conn.execute('''INSERT INTO scheduler_completion_checks(appointment_id,technician_id,sender,
                source_message_id,fingerprint,status) VALUES(1,1,'fixture',1,'fixture','awaiting_confirmation')''')
        self.assertIn('strângerilor', self.message('Verificat APP-700')['message'])
        self.assertEqual(ready_listing(self.db, 1), [])
        with connection(self.db) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM vehicle_ready_inspections').fetchone()[0], 0)
            conn.execute("UPDATE scheduler_appointments SET status='programat' WHERE id=1")
        self.assertIn('nu am bifat', self.message('Verificat APP-700')['message'])

    def test_changed_job_invalidates_prior_final_check(self):
        self.message('Verificat APP-700')
        with connection(self.db) as conn:
            conn.execute("UPDATE scheduler_appointments SET completion_note='Alta intervenție' WHERE id=1")
        self.assertFalse(ready_listing(self.db, 1)[0]['inspected'])

    async def test_real_staff_router_acknowledges_staff_without_customer_intake_or_client_send(self):
        for body in ('Garanție B700TST — pierde ulei', 'B700TST verificat', 'Verificat APP-700', 'Nu am înțeles'):
            with patch.object(app, 'DB_PATH', self.db), patch.object(app, '_log_conversation'), \
                 patch.object(app, '_route_mechanic_message', AsyncMock()) as mechanic, \
                 patch.object(app, '_get_or_create_case') as customer, \
                 patch.object(app, 'send_whatsapp_text', AsyncMock()) as send:
                await app._route_buffered_message(self.phones['bogdan'], body)
            mechanic.assert_not_awaited()
            customer.assert_not_called()
            send.assert_awaited_once()
            self.assertEqual(send.await_args.args[0], self.phones['bogdan'])
