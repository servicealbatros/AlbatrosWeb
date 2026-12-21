from datetime import date
import gc
from pathlib import Path
import tempfile
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import app
import warranty_journal as journal
import workshop_warranties as warranties
from vehicle_ready import connection


class WarrantyJournalTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.temp.name)/'warranty.db'
        for key, phone in [('bogdan', '0700100011'), ('diana', '0700100012')]:
            warranties.save_staff(self.db, key, {'phone': phone, 'active': True}, 'test-administrator')
        clock = patch.object(journal, 'today', return_value=date(2027, 1, 3))
        clock.start(); self.addCleanup(clock.stop)
        self.phones = {'bogdan': '0700100011', 'diana': '0700100012'}

    def send(self, body, who='bogdan', source=None):
        return warranties.handle_message(self.db, self.phones[who], body, app._appointment_matches_reference, source_id=source or uuid4().hex)

    def row(self):
        return warranties.listing(self.db)['rows'][0]

    def test_registration_first_opens_conversation_then_records_problem_hours_and_parts(self):
        self.assertIn('Descrie problema', self.send('B700TST garanție')['message'])
        self.assertEqual(self.row()['description'], '')
        self.assertIn('Câte ore', self.send('Revenire zgomot după schimbarea pompei')['message'])
        self.assertIn('Ce piese', self.send('2,5 ore')['message'])
        self.assertIn('Date complete', self.send('Piese: garnitură x1; colier x2')['message'])
        row = self.row()
        self.assertEqual(row['worked_minutes'], 150)
        self.assertEqual(len(row['messages']), 4)
        self.assertTrue(row['has_parts'])
        self.assertTrue(row['has_hours'])
        self.assertTrue(all(m['reply'] for m in row['messages']))
        self.assertEqual(row['messages'][-1]['parts'], 'garnitură x1; colier x2')

    def test_bare_hours_only_when_asked_and_explicit_no_parts(self):
        self.send('Garanție B700TST — zgomot revenit')
        self.assertIn('Ce piese', self.send('2')['message'])
        self.send('Fără piese')
        self.assertEqual(self.row()['worked_minutes'], 120)
        self.assertEqual(self.row()['messages'][-1]['parts'], 'Fără piese')

    def test_one_message_can_supply_problem_hours_and_parts(self):
        result = self.send('B700TST garanție — Nu funcționează pompa; Ore: 1,5; Piese: garnitură x1')
        row = self.row()
        self.assertEqual(row['description'], 'Nu funcționează pompa')
        self.assertEqual(row['worked_minutes'], 90)
        self.assertEqual(row['messages'][0]['parts'], 'garnitură x1')
        self.assertIn('Date complete', result['message'])

    def test_part_codes_and_component_checks_are_not_mistaken_for_other_cars_or_final_inspections(self):
        self.send('B700TST garanție — zgomot')
        self.send('2 ore')
        self.send('Piese: AB12CDE x1, APP-123 x2; alternator verificat')
        row = self.row()
        self.assertEqual(row['worked_minutes'], 120)
        self.assertIn('AB12CDE', row['messages'][-1]['parts'])
        self.assertIn('alternator verificat', row['messages'][-1]['parts'])
        self.assertEqual(warranties.listing(self.db)['total'], 1)

    def test_both_staff_complete_the_same_case_and_keep_each_author(self):
        self.send('B700TST garanție — zgomot revenit')
        self.send('B700TST garanție', 'diana')
        self.send('90 min; Piese: garnitură x1', 'diana')
        data = warranties.listing(self.db)
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['rows'][0]['author_id'], 'bogdan')
        self.assertEqual({m['author_id'] for m in data['rows'][0]['messages']}, {'bogdan', 'diana'})
        self.assertEqual(data['rows'][0]['worked_minutes'], 90)

    def test_webhook_retry_does_not_duplicate_time_after_context_changes(self):
        self.send('B700TST garanție — zgomot')
        first = self.send('Ore: 2; Piese: garnitură x1', source='same-inbound-message')
        self.send('B701TST garanție — altă intervenție')
        repeated = self.send('Ore: 2; Piese: garnitură x1', source='same-inbound-message')
        self.assertEqual(first, repeated)
        rows = warranties.listing(self.db)['rows']
        self.assertEqual(sum(r['worked_minutes'] for r in rows), 120)
        self.assertEqual(next(r for r in rows if r['registration']=='B701TST')['worked_minutes'], 0)
        with self.assertRaises(ValueError):
            self.send('Ore: 3', source='same-inbound-message')

    def test_distinct_messages_add_time_and_cumulative_totals_are_not_added_twice(self):
        self.send('B700TST garanție — zgomot')
        self.send('2 ore')
        self.send('Încă 30 minute')
        result = self.send('Total 3 ore')
        self.assertIn('nu am adăugat totalul', result['message'])
        self.assertEqual(self.row()['worked_minutes'], 150)
        self.assertTrue(self.row()['messages'][-1]['needs_review'])

    def test_duration_precision_units_and_invalid_values(self):
        for text, expected in [('1h30min',90), ('97 minute',97), ('1 oră și 1 minut',61), ('0,1 ore',6), ('Ore: 2,5',150), ('2ore',120), ('Nu merge pompa; Ore: 2,5',150)]:
            self.assertEqual(journal.duration(text), expected, text)
        for text in ('-2 ore', '2-3 ore', 'cam 2 ore', 'între 2 și 3 ore', 'voi lucra 2 ore', '25 ore', '2 ore și 1 oră', 'Nu am lucrat 2 ore', 'Mai avem 2 ore de lucrat', 'Urmează 2 ore'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                journal.duration(text)
        for value in ('NaN','Infinity','-1','1.333'):
            with self.assertRaises(ValueError):
                journal.minutes_from_hours(value)

    def test_monthly_report_uses_actual_work_date_and_includes_closed_warranties(self):
        self.send('B700TST garanție — zgomot')
        self.send('2 ore; Piese: garnitură x1; Data: 31.12.2026')
        self.send('Data: 2027-01-02; încă 30 minute; Piese: Fără piese')
        row = self.row()
        warranties.update(self.db, row['id'], {'version':row['version'],'status':'closed','resolution':'Remediat'}, 'advisor')
        december = warranties.listing(self.db, 'active', month='2026-12')
        january = warranties.listing(self.db, 'closed', month='2027-01')
        self.assertEqual(december['rows'], [])
        self.assertEqual(december['monthly']['worked_minutes'], 120)
        self.assertEqual(january['monthly']['worked_minutes'], 30)
        self.assertEqual(january['rows'][0]['worked_minutes'], 150)
        self.assertEqual(january['rows'][0]['month_minutes'], 30)

    def test_ambiguous_time_is_preserved_as_message_without_counting(self):
        self.send('B700TST garanție — zgomot')
        self.send('cam 2 ore; Piese: pompă x1')
        row = self.row()
        self.assertEqual(row['worked_minutes'], 0)
        self.assertIn('cam 2 ore', row['messages'][-1]['body'])
        self.assertTrue(row['messages'][-1]['needs_review'])
        self.assertEqual(warranties.listing(self.db)['monthly']['needs_review'], 1)

    def test_unrelated_or_ambiguous_car_is_not_added_to_focused_case(self):
        self.send('B700TST garanție — zgomot')
        self.assertIn('Nu există o garanție', self.send('B701TST 2 ore')['message'])
        self.send('B700TST și B701TST garanție 2 ore')
        self.send('APP-700, APP-701 2 ore')
        self.assertEqual(self.row()['worked_minutes'], 0)
        self.assertEqual(len(self.row()['messages']), 1)

    def test_multiple_cases_need_explicit_warranty_id(self):
        self.send('B700TST garanție — zgomot')
        self.send('Garanție nouă B700TST — pierde ulei')
        reply = self.send('B700TST garanție 2 ore')
        self.assertIn('mai multe garanții', reply['message'])
        self.send('Garanție #1 — 1 oră; Piese: Fără piese')
        rows = warranties.listing(self.db)['rows']
        self.assertEqual(sum(r['worked_minutes'] for r in rows), 60)
        self.assertEqual(next(r for r in rows if r['id']==1)['worked_minutes'], 60)

    def test_focus_expiry_and_other_staff_cannot_inherit_case(self):
        self.send('B700TST garanție — zgomot')
        self.send('2 ore', 'diana')
        with connection(self.db) as conn:
            conn.execute("UPDATE warranty_journal_focus SET expires_at='2000-01-01 00:00:00'")
        self.send('2 ore')
        self.assertEqual(self.row()['worked_minutes'], 0)

    def test_new_case_without_car_and_invalid_case_number_do_not_inherit_previous_case(self):
        self.send('B700TST garanție — zgomot')
        self.assertIn('scrie și numărul', self.send('Garanție nouă — 2 ore')['message'])
        self.assertIn('nu este valid', self.send('Garanție #999999999999999999999999 — 2 ore')['message'])
        self.assertEqual(self.row()['worked_minutes'], 0)
        self.assertEqual(len(self.row()['messages']), 1)

    def test_dashboard_entries_are_idempotent_and_corrections_keep_audit(self):
        self.send('B700TST garanție — zgomot')
        data = {'author_id':'bogdan','message':'Schimbat garnitură','hours':'2,5','parts':'garnitură x1',
                'work_date':'2026-12-31','request_key':'manual-entry-key-001'}
        first = journal.append(self.db, 1, data, 'advisor')
        self.assertEqual(journal.append(self.db, 1, data, 'advisor'), first)
        self.assertEqual(self.row()['worked_minutes'], 150)
        with self.assertRaises(ValueError):
            journal.append(self.db, 1, {**data,'hours':'3'}, 'advisor')
        with self.assertRaises(ValueError):
            journal.void(self.db, 2, first['id'], 'Wrong case', 'advisor')
        journal.void(self.db, 1, first['id'], 'Durata a fost introdusă greșit', 'advisor')
        journal.void(self.db, 1, first['id'], 'Retry', 'advisor')
        self.assertEqual(self.row()['worked_minutes'], 0)
        self.assertTrue(self.row()['messages'][-1]['voided'])
        self.assertEqual(warranties.listing(self.db, month='2026-12')['monthly']['worked_minutes'], 0)
        self.assertEqual(self.row()['messages'][-1]['void_reason'], 'Durata a fost introdusă greșit')

    def test_future_or_invalid_dates_and_missing_message_identity_do_not_count(self):
        self.send('B700TST garanție — zgomot')
        self.send('2 ore; Data: 04.01.2027')
        self.send('2 ore; Data: 31.02.2026')
        warranties.handle_message(self.db, self.phones['bogdan'], '2 ore', app._appointment_matches_reference)
        self.assertEqual(self.row()['worked_minutes'], 0)
        with self.assertRaises(ValueError):
            warranties.listing(self.db, month='2026-13')

    async def test_real_staff_payload_retains_meta_id_and_customer_stays_buffered(self):
        def payload(sender, text, ident):
            return {'entry':[{'changes':[{'field':'messages','value':{'messages':[{'from':sender,'type':'text','id':ident,'text':{'body':text}}]}}]}]}
        with patch.object(app,'DB_PATH',self.db), patch.object(app,'send_whatsapp_text',AsyncMock()) as send, \
             patch.object(app,'_log_conversation'), patch.object(app,'queue_whatsapp_text',AsyncMock()) as queue:
            await app.process_whatsapp_payload(payload(self.phones['bogdan'],'B700TST garanție — zgomot','meta-start'))
            await app.process_whatsapp_payload(payload(self.phones['bogdan'],'2 ore','meta-hours'))
            await app.process_whatsapp_payload(payload(self.phones['bogdan'],'2 ore','meta-hours'))
            self.assertEqual(self.row()['worked_minutes'],120)
            self.assertTrue(all(call.args[0]==self.phones['bogdan'] for call in send.await_args_list))
            queue.assert_not_awaited()
            await app.process_whatsapp_payload(payload('0700100099','B700TST','customer-message'))
            queue.assert_awaited_once_with('0700100099','B700TST')
