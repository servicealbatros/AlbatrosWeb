"""Replay customer conversations using temporary state and mocked external IO."""
from contextlib import ExitStack,closing
import gc
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock,patch

import app
import database

PHONE='40700100191'
PLATE='B191TST'
VIN='WBA00000000000191'
WORK='Salut! As putea sa fac o programare pentru 2 sau 3 decembrie pentru inlocuire termostat si antigel?'


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);self.db=root/'test.db'
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.addCleanup(gc.collect)
        for owner,key,value in [(app,'DB_PATH',self.db),(database,'DB_PATH',self.db),
                                (app,'NEW_VEHICLE_STATE_FILE',root/'intake.json'),
                                (app,'CONVERSATION_LOG_FILE',root/'conversation.jsonl')]:
            self.stack.enter_context(patch.object(owner,key,value))
        self.stack.enter_context(patch.dict(app._active_case_by_sender,{},clear=True))
        self.stack.enter_context(patch.dict(app._plate_by_sender,{},clear=True))
        self.stack.enter_context(patch.object(app,'_get_offer_flow_state',return_value={}))
        self.stack.enter_context(patch.object(app,'_accepted_last_sent_request',return_value=None))
        self.stack.enter_context(patch.object(app,'_set_offer_flow_state'))
        self.send=self.stack.enter_context(patch.object(app,'send_whatsapp_text',AsyncMock(return_value={})))
        self.vehicle=dict(confirmed=True,vin=VIN,registration=PLATE,vehicle='Test vehicle',customer_name='Client Exemplu',transactions=[])
        self.lookup=self.stack.enter_context(patch.object(app,'_lookup_vehicle_resilient',AsyncMock(return_value=self.vehicle)))
        self.stack.enter_context(patch.object(app,'create_request',side_effect=database.create_request))
        database.init_db()

    async def say(self,text):
        self.assertTrue(await app._route_new_vehicle_intake(PHONE,text))

    def flow(self):return app._new_vehicle_states()[PHONE]

    def requests(self):
        with closing(sqlite3.connect(self.db)) as c:
            c.row_factory=sqlite3.Row
            return [dict(r) for r in c.execute('SELECT * FROM service_requests ORDER BY id')]

    def replies(self):return [c.args[1] for c in self.send.await_args_list]

    async def test_reported_thermostat_conversation_retains_work_dates_and_never_asks_twice(self):
        await self.say(WORK)
        self.assertEqual(self.flow()['pending_symptom'],WORK)
        await self.say('Da')
        await self.say('B  191 - TST Client Exemplu')
        row,=self.requests()
        self.assertEqual(row['symptom'],WORK)
        self.assertEqual(row['registration'],PLATE)
        self.assertEqual(row['customer_name'],'Client Exemplu')
        self.assertEqual(sum('Ați mai fost' in r for r in self.replies()),1)
        self.assertFalse(any('ce lucrare' in r.lower() for r in self.replies()))
        self.assertNotIn('diagnoză',row['symptom'].lower())
        self.assertIn('2 sau 3 decembrie',row['symptom'])
        self.lookup.assert_awaited_once()

    async def test_plate_and_work_in_first_message_identifies_immediately(self):
        await self.say(PLATE+' schimb termostat si antigel')
        row,=self.requests()
        self.assertIn('termostat',row['symptom']);self.assertIn('antigel',row['symptom'])
        self.assertFalse(any('mai fost' in r or 'talon' in r for r in self.replies()))
        self.lookup.assert_awaited_once()

    async def test_plate_is_enough_to_advance_an_existing_history_question(self):
        await self.say('Bună ziua')
        await self.say(PLATE+' Client Exemplu')
        self.assertEqual(self.flow()['stage'],'vehicle_identified')
        await self.say('Termostatul a ramas blocat pe deschis si masina nu se mai incalzeste')
        row,=self.requests()
        self.assertIn('blocat pe deschis',row['symptom'])
        self.assertEqual(sum('Ați mai fost' in r for r in self.replies()),1)

    async def test_new_customer_talon_preserves_work_and_asks_only_missing_name(self):
        await self.say(WORK)
        await self.say('Nu, este prima vizită')
        await self.say('Si pierde lichid de racire')
        self.lookup.assert_not_awaited()
        with patch('dsm_history_cache.store_vehicle_identity',return_value=True):
            self.assertTrue(await app._remember_talon_vehicle(PHONE,dict(vin=VIN,registration=PLATE,make='Test',model='vehicle')))
        self.assertEqual(self.flow()['stage'],'awaiting_customer_name')
        await self.say('Client Exemplu')
        row,=self.requests()
        self.assertIn(WORK,row['symptom']);self.assertIn('pierde lichid',row['symptom'])
        self.assertEqual(row['phone'],'+'+PHONE)
        self.assertEqual(row['customer_name'],'Client Exemplu')
        self.assertEqual(row['source'],'whatsapp+talon-local')

    async def test_first_visit_with_plate_still_requests_document(self):
        await self.say('Este prima vizita, '+PLATE+' schimb termostat')
        self.assertEqual(self.flow()['stage'],'awaiting_registration_document')
        self.lookup.assert_not_awaited();self.assertEqual(self.requests(),[])

    async def test_unavailable_dsm_keeps_the_work_and_uses_document_path(self):
        self.lookup.side_effect=app.DsmReadOnlyError('temporary test outage')
        await self.say(WORK);await self.say('Da');await self.say(PLATE)
        self.assertEqual(self.flow()['pending_symptom'],WORK)
        self.assertEqual(self.flow()['stage'],'awaiting_registration_document')
        self.assertIn('talon',self.replies()[-1]);self.assertEqual(self.requests(),[])

    async def test_restart_keeps_work_without_repeating_history_or_creating_duplicates(self):
        await self.say(WORK);await self.say('Da')
        app._active_case_by_sender.clear();app._plate_by_sender.clear()
        await self.say(PLATE)
        await self.say('Schimb antigel si termostat')
        row,=self.requests()
        self.assertIn(WORK,row['symptom'])
        self.assertEqual(self.flow()['stage'],'request_created')
        self.assertEqual(sum('Ați mai fost' in r for r in self.replies()),1)

    async def test_generic_categories_cannot_cause_an_endless_question_or_invent_diagnosis(self):
        await self.say(PLATE)
        await self.say('Service')
        await self.say('Nu stiu')
        row,=self.requests()
        self.assertIn('clarificat cu consilierul',row['symptom'])
        self.assertIn('Service',row['symptom']);self.assertIn('Nu stiu',row['symptom'])
        self.assertNotIn(row['customer_name'],{'Service','Nu stiu'})
        self.assertNotIn('diagnoză',row['symptom'].lower())
        self.assertEqual(self.flow()['stage'],'request_created')

    async def test_incomplete_name_reply_keeps_work_and_eventually_routes_to_advisor(self):
        self.vehicle.pop('customer_name')
        await self.say(PLATE+' schimb termostat')
        self.assertEqual(self.flow()['stage'],'awaiting_customer_name')
        await self.say('Nu stiu');await self.say('nu vreau')
        row,=self.requests()
        self.assertIn('termostat',row['symptom']);self.assertIsNone(row['customer_name'])
        self.assertTrue(self.flow()['contact_requires_advisor'])

    async def test_different_vehicle_on_same_number_never_inherits_previous_work(self):
        await self.say(PLATE+' schimb termostat')
        self.lookup.return_value={**self.vehicle,'vin':'WBA00000000000192','registration':'B192TST'}
        await self.say('B192TST schimb amortizoare')
        first,second=self.requests()
        self.assertEqual(first['registration'],PLATE);self.assertEqual(second['registration'],'B192TST')
        self.assertNotEqual(first['session_id'],second['session_id'])
        self.assertNotIn('termostat',second['symptom'])

    async def test_active_beta_identification_is_not_reset_by_polite_greeting(self):
        await self.say(WORK)
        with patch.object(app,'_is_beta_test_phone',return_value=True),patch.object(app,'_route_mechanic_message',AsyncMock(return_value=False)), \
             patch('finding_quote_requests.request_quote',return_value=None),patch('pre_reception.text',AsyncMock(return_value=False)), \
             patch.object(app,'_route_new_vehicle_intake',AsyncMock(return_value=True)),patch.object(app,'_log_conversation'), \
             patch.object(app,'_reset_beta_test_conversation') as reset:
            await app._route_buffered_message(PHONE,'Bună ziua, am mai fost')
            reset.assert_not_called()

    async def test_interrupted_legacy_intake_recovers_original_work_from_exact_case_only(self):
        flow={'stage':'awaiting_registration','case_id':'current-case'}
        app._save_new_vehicle_states({PHONE:flow})
        app.CONVERSATION_LOG_FILE.write_text('\n'.join(json.dumps(r) for r in [
            {'case_id':'another-case','phone':PHONE,'direction':'client','text':'Schimb discuri'},
            {'case_id':'current-case','phone':PHONE,'direction':'client','text':WORK},
            {'case_id':'current-case','phone':PHONE,'direction':'client','text':'Diagnoza'}]),encoding='utf-8')
        await self.say(PLATE)
        row,=self.requests()
        self.assertIn(WORK,row['symptom']);self.assertNotIn('discuri',row['symptom'])
        self.assertNotIn('Diagnoza',row['symptom'])

    async def test_closed_request_is_not_modified_by_a_new_job(self):
        await self.say(PLATE+' schimb termostat')
        with closing(sqlite3.connect(self.db)) as c,c:c.execute("UPDATE service_requests SET status='rezolvat' WHERE id=1")
        await self.say(PLATE+' schimb amortizoare')
        first,second=self.requests()
        self.assertEqual(first['status'],'rezolvat');self.assertNotIn('amortizoare',first['symptom'])
        self.assertNotEqual(first['session_id'],second['session_id'])

    async def test_greeting_after_identification_does_not_repeat_vehicle_choice(self):
        await self.say(PLATE)
        await self.say('Salut, vreau o programare')
        self.assertEqual(self.flow()['stage'],'vehicle_identified')
        self.assertFalse(any('altă mașină' in r for r in self.replies()))

    async def test_unsure_revision_scope_is_forwarded_without_assuming_all_filters(self):
        await self.say(PLATE+' revizie')
        self.assertEqual(self.flow()['stage'],'awaiting_revision_scope')
        await self.say('Nu stiu')
        row,=self.requests()
        self.assertIn('clarifică împreună cu consilierul',row['symptom'])
        self.assertNotIn('combustibil',row['symptom'])

    async def test_name_already_supplied_with_work_is_not_requested_again(self):
        self.vehicle.pop('customer_name')
        await self.say('Ma numesc Client Exemplu, doresc schimb termostat si antigel')
        await self.say('Da');await self.say(PLATE)
        row,=self.requests()
        self.assertEqual(row['customer_name'],'Client Exemplu')
        self.assertFalse(any('ce nume' in r.lower() for r in self.replies()))

    async def test_plate_name_and_work_together_do_not_require_repeating_name(self):
        self.vehicle.pop('customer_name')
        await self.say(PLATE+' Client Exemplu schimb termostat')
        row,=self.requests()
        self.assertEqual(row['customer_name'],'Client Exemplu')

    async def test_unfamiliar_mechanical_description_is_recorded_without_a_vocabulary_loop(self):
        await self.say(PLATE)
        before=len(self.replies())
        await self.say('Actuator wastegate blocat')
        row,=self.requests()
        self.assertEqual(row['symptom'],'Actuator wastegate blocat')
        self.assertEqual(row['customer_name'],'Client Exemplu')
        self.assertFalse(any('ce lucrare' in r.lower() for r in self.replies()[before:]))
        self.assertTrue(self.flow()['work_requires_advisor'])

    async def test_legacy_unfamiliar_description_is_recovered_without_asking_again(self):
        app._save_new_vehicle_states({PHONE:{'stage':'awaiting_registration','case_id':'current-case'}})
        app.CONVERSATION_LOG_FILE.write_text(json.dumps({'case_id':'current-case','direction':'client','text':'Actuator wastegate blocat'}),encoding='utf-8')
        await self.say(PLATE)
        row,=self.requests()
        self.assertEqual(row['symptom'],'Actuator wastegate blocat')
        self.assertFalse(any('ce lucrare' in r.lower() for r in self.replies()))

    async def test_generic_offer_request_does_not_replace_the_missing_work(self):
        await self.say('Vreau o oferta')
        case=self.flow()['case_id']
        app.CONVERSATION_LOG_FILE.write_text(json.dumps({'case_id':case,'direction':'client','text':'Vreau o oferta'}),encoding='utf-8')
        await self.say('Da');await self.say(PLATE)
        self.assertEqual(self.requests(),[])
        await self.say('Actuator wastegate blocat')
        row,=self.requests()
        self.assertIn('Actuator wastegate blocat',row['symptom'])

    def test_registration_spaces_are_shared_by_plate_name_and_work_parsing(self):
        for value in ('B191TST','B 191 TST','B 191 TS T','B-191-T-S-T','b 191 t s t'):
            with self.subTest(value=value):
                self.assertEqual(app._extract_plate(value+' Client Exemplu'),PLATE)
                self.assertEqual(app._intake_contact_name(value+' Client Exemplu'),'Client Exemplu')
                self.assertNotIn('191',app._work_text_without_plate(value+' schimb termostat'))
        self.assertIsNone(app._extract_plate('B191TS Client Exemplu'))
        self.assertIsNone(app._extract_plate('PREB191TSTPOST'))
        for work in ('Inele la injectoare','Saibe injectoare','Etansari injectoare','Problema injectie'):
            self.assertTrue(app._has_concrete_work_request(work))
            self.assertEqual(app._intake_contact_name(work),'')

    def unconfirmed(self):
        return dict(found=True,confirmed=False,transactions=[dict(vin=None)],source='DSM read-only')

    def legacy_request(self):
        case=app._get_or_create_case(PHONE)
        ident=database.create_request(dict(session_id=case,phone='+'+PHONE,registration='B 191 TS T',
                                          customer_name='Client Exemplu',vehicle='Test vehicle',
                                          symptom='Inelele de etansare la injectoare'))
        return ident,case

    async def test_reported_incomplete_dsm_conversation_never_claims_identified_or_reasks_identity(self):
        self.lookup.return_value=self.unconfirmed()
        for text in ['Astept oferta','Da astazi acum o jumatate de ora',PLATE+' Client Exemplu',
                     'Da cu inele la injectoare','Skoda Octavia adineauri am fost la diagnoza',
                     'Vi l-am trimis','B 191 TS T','CLIENT EXEMPLU']:
            await self.say(text)
        self.assertEqual(self.flow()['stage'],'awaiting_registration_document')
        self.assertEqual(self.flow()['dsm_lookup_status'],'incomplete')
        self.assertEqual(self.flow()['registration'],PLATE)
        self.assertEqual(self.flow()['customer_name'],'Client Exemplu')
        self.assertIn('inele la injectoare',self.flow()['pending_symptom'])
        self.assertNotIn('diagnoza',self.flow()['pending_symptom'])
        self.assertEqual(self.requests(),[]);self.lookup.assert_awaited_once()
        self.assertEqual(sum('Ați mai fost' in r for r in self.replies()),1)
        self.assertFalse(any('am identificat' in r.lower() or 'care este numele' in r.lower() for r in self.replies()))
        self.assertIn('Am păstrat numele',self.replies()[-1])

    async def test_pending_document_acknowledgements_do_not_repeat_questions_or_deny_received_photo(self):
        ident,_=self.legacy_request();self.lookup.return_value=self.unconfirmed()
        await self.say('Astept oferta')
        await self.say('Ok')
        self.assertIn('Continuăm identificarea',self.replies()[-1])
        self.assertNotIn('trimiteți',self.replies()[-1])
        with patch.object(app,'_registration_attachment_for_request',return_value=dict(image_path='received-photo')):
            await self.say('V-am trimis talonul')
        self.assertIn('Fotografia este înregistrată',self.replies()[-1])
        self.assertNotIn('nevoie de',self.replies()[-1]);self.assertEqual(self.requests()[0]['id'],ident)

    async def test_bad_confirmed_flag_without_vin_is_not_vehicle_evidence(self):
        self.lookup.return_value=dict(self.unconfirmed(),confirmed=True)
        await self.say(PLATE+' schimb termostat')
        self.assertEqual(self.flow()['stage'],'awaiting_registration_document')
        self.assertEqual(self.requests(),[])

    async def test_repeat_plate_does_not_repeat_failed_lookup_but_corrected_plate_does(self):
        self.lookup.return_value=self.unconfirmed()
        await self.say(PLATE+' schimb termostat')
        await self.say('B 191 T S T')
        self.lookup.assert_awaited_once()
        self.lookup.return_value={**self.vehicle,'registration':'B192TST'}
        await self.say('Corect este B192TST')
        self.assertEqual(self.lookup.await_count,2)
        self.assertEqual(self.requests()[0]['registration'],'B192TST')
        self.assertIn('termostat',self.requests()[0]['symptom'])

    async def test_legacy_request_gets_document_without_a_duplicate_or_losing_work(self):
        ident,case=self.legacy_request();self.lookup.return_value=self.unconfirmed()
        await self.say('Astept oferta')
        self.assertEqual(self.flow()['request_id'],ident)
        self.assertEqual(self.flow()['stage'],'awaiting_registration_document')
        with patch('dsm_history_cache.store_vehicle_identity',return_value=True):
            await app._remember_talon_vehicle(PHONE,dict(vin=VIN,registration=PLATE,make='Test',model='vehicle'))
        row,=self.requests()
        self.assertEqual(row['id'],ident);self.assertEqual(row['session_id'],case)
        self.assertEqual(row['vin'],VIN);self.assertEqual(row['registration'],PLATE)
        self.assertEqual(row['symptom'],'Inelele de etansare la injectoare')
        self.assertEqual(row['customer_name'],'Client Exemplu')

    async def test_a_different_car_cannot_inherit_an_incomplete_legacy_request(self):
        ident,case=self.legacy_request()
        self.lookup.return_value={**self.vehicle,'registration':'B192TST'}
        await self.say('B192TST schimb termostat')
        old,new=self.requests()
        self.assertIsNone(old['vin']);self.assertNotEqual(new['session_id'],case)
        self.assertEqual(old['id'],ident);self.assertNotIn('injectoare',new['symptom'])

    async def test_agent_cannot_claim_identified_after_a_name_only_reply(self):
        ident,case=self.legacy_request()
        with patch.object(app,'chat',AsyncMock(return_value='Multumesc, am identificat masina. Pentru ce lucrare doriti oferta?')), \
             patch.object(app,'lookup_vehicle_async',AsyncMock(return_value=self.unconfirmed())), \
             patch.object(app,'_last_sent_offer_context',return_value=''), \
             patch.object(app,'_latest_offer_context_for_sender',return_value=''):
            await app._send_to_agent(PHONE,case,'Client Exemplu')
        self.assertIn('talon',self.replies()[-1]);self.assertNotIn('am identificat',self.replies()[-1].lower())
        self.assertEqual(self.flow()['stage'],'awaiting_registration_document')
        self.assertEqual(self.flow()['request_id'],ident)
        self.assertEqual(len(self.requests()),1)

    async def test_agent_claim_without_any_verified_request_is_blocked(self):
        case=app._get_or_create_case(PHONE)
        with patch.object(app,'chat',AsyncMock(return_value='Am identificat masina.')), \
             patch.object(app,'lookup_vehicle_async',AsyncMock()) as lookup, \
             patch.object(app,'_last_sent_offer_context',return_value=''), \
             patch.object(app,'_latest_offer_context_for_sender',return_value=''):
            await app._send_to_agent(PHONE,case,'Client Exemplu')
        lookup.assert_not_awaited()
        self.assertIn('talon',self.replies()[-1]);self.assertNotIn('am identificat',self.replies()[-1].lower())

    async def test_live_confirmed_vin_allows_truthful_identification(self):
        ident,case=self.legacy_request()
        with patch.object(app,'chat',AsyncMock(return_value='Am identificat masina.')), \
             patch.object(app,'lookup_vehicle_async',AsyncMock(return_value=self.vehicle)), \
             patch.object(app,'_last_sent_offer_context',return_value=''), \
             patch.object(app,'_latest_offer_context_for_sender',return_value=''), \
             patch.object(app,'_dsm_test_by_plate',return_value=None):
            await app._send_to_agent(PHONE,case,'Client Exemplu')
        self.assertEqual(self.requests()[0]['vin'],VIN)
        self.assertEqual(self.replies()[-1],'Am identificat masina.')

    async def test_a_document_for_a_different_car_does_not_replace_the_current_identity(self):
        self.lookup.return_value=self.unconfirmed()
        await self.say(PLATE+' schimb termostat')
        with patch('dsm_history_cache.store_vehicle_identity') as cache:
            await app._remember_talon_vehicle(PHONE,dict(vin=VIN,registration='B192TST',make='Test',model='vehicle'))
        cache.assert_not_called();self.assertEqual(self.requests(),[])
        self.assertEqual(self.flow()['registration'],PLATE)
        self.assertIn('diferă',self.replies()[-1])

    def test_document_attachment_uses_the_current_case_not_latest_car_on_the_same_phone(self):
        ident,case=self.legacy_request()
        database.create_request(dict(session_id='another-case',phone='+'+PHONE,registration='B192TST',symptom='Alta masina'))
        target=Path(self.tmp.name)/'attachments.json'
        with patch.object(app,'REGISTRATION_ATTACHMENTS_FILE',target),patch.object(app,'_load_registration_attachments',return_value={}):
            attached=app._attach_registration_photo_to_request(PHONE,str(Path(self.tmp.name)/'photo.jpg'))
        self.assertEqual(attached,ident)

    async def test_operator_resume_requires_current_plan_and_never_sends_customer_messages(self):
        from types import SimpleNamespace
        from fastapi import HTTPException
        ident,case=self.legacy_request();self.lookup.return_value=self.unconfirmed()
        def request(body,action=None):
            return SimpleNamespace(headers={'X-Human-Action':action},json=AsyncMock(return_value=body))
        with patch.object(app,'_master_access'):
            plan=await app.resume_vehicle_intake(ident,request(dict(apply=False)))
            self.assertEqual(app._new_vehicle_states(),{})
            with self.assertRaises(HTTPException) as no_action:
                await app.resume_vehicle_intake(ident,request(dict(apply=True,expected_plan_hash=plan['plan_hash'])))
            self.assertEqual(no_action.exception.status_code,403)
            with self.assertRaises(HTTPException) as exc:
                await app.resume_vehicle_intake(ident,request(dict(apply=True,expected_plan_hash='stale'),'resume-vehicle-intake'))
            self.assertEqual(exc.exception.status_code,409)
            result=await app.resume_vehicle_intake(ident,request(dict(apply=True,expected_plan_hash=plan['plan_hash']),'resume-vehicle-intake'))
        self.assertTrue(result['applied']);self.send.assert_not_awaited()
        self.assertEqual(self.flow()['case_id'],case)
        self.assertEqual(self.flow()['request_id'],ident)
        self.assertEqual(self.flow()['stage'],'awaiting_registration_document')

    async def test_operator_resume_never_replaces_another_active_conversation(self):
        from types import SimpleNamespace
        from fastapi import HTTPException
        ident,_=self.legacy_request();self.lookup.return_value=self.unconfirmed()
        app._save_new_vehicle_states({PHONE:dict(case_id='different-case',stage='awaiting_service_history')})
        request=SimpleNamespace(headers={},json=AsyncMock(return_value=dict(apply=False)))
        with patch.object(app,'_master_access'),self.assertRaises(HTTPException) as exc:
            await app.resume_vehicle_intake(ident,request)
        self.assertEqual(exc.exception.status_code,409)
        self.assertEqual(self.flow()['case_id'],'different-case');self.send.assert_not_awaited()


if __name__=='__main__':unittest.main()
