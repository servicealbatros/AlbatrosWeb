"""Synthetic cases and temporary databases. Never the twenty live comparisons."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from unittest import TestCase
import quote_test_lab as lab
from quote_test_worker import allowed
from quote_test_dsm import document


def fixture():
    vin='WVWZZZ1KZ6W000001'
    rows=[dict(code='001-A',manufacturer='BRAND',name='Piesă sintetică',quantity=2,unit='buc')]
    def doc(stage):return dict(id='123',code='TEST-1',source='Synthetic fixture',date='2026-01-01',vin=vin,
        collection='invoice' if stage=='invoice' else 'transaction',verified=True,scope_confirmed=True,
        parts=deepcopy(rows),labors=[dict(name='Operație sintetică',quantity='1.5',unit='h')])
    return dict(vin=vin,registration='B100TST',vehicle='Synthetic vehicle',intake='Înlocuit piesa de test',
        intake_source='Synthetic customer request',customer_type='individual',customer_type_evidence='Synthetic explicit type',
        references={s:doc(s) for s in ('advisor','invoice')})


def robot():
    case=fixture()
    return dict(vin=case['vin'],status='needs_review',history_reuse=False,
        source_evidence=dict(provider='TecRMI via AutoTotal',captured_at='2026-01-01',vehicle_identity_verified=True,
                             parts_reference='synthetic catalogue result',hours_reference='synthetic operation'),
        parts=case['references']['advisor']['parts'],technical_hours='1.5',scope_confirmed=True)


class LaboratoryTests(TestCase):
    def test_rerun_progress_uses_saved_original_on_the_same_frozen_input(self):
        ident=lab.add_case(self.path,self.batch,fixture())
        first,_=lab.begin_run(self.path,ident);lab.activate_run(self.path,first)
        old=robot();old['parts']=None;lab.finish_run(self.path,first,old)
        second,_=lab.begin_run(self.path,ident);lab.activate_run(self.path,second)
        lab.finish_run(self.path,second,robot())
        view=lab.public_case(self.path,ident);progress=view['progress']
        self.assertEqual(progress['previous_run_id'],first)
        self.assertTrue(progress['same_frozen_input'])
        self.assertEqual(progress['previous']['references']['advisor']['confirmed'],0)
        self.assertEqual(progress['current']['references']['advisor']['confirmed'],1)
        third,_=lab.begin_run(self.path,ident);lab.activate_run(self.path,third)
        lab.finish_run(self.path,third,dict(robot(),status='error',error='provider_access_blocked',stage='source_unavailable'))
        fourth,_=lab.begin_run(self.path,ident);lab.activate_run(self.path,fourth)
        lab.finish_run(self.path,fourth,dict(robot(),status='error',error='provider_access_blocked',stage='source_unavailable'))
        view=lab.public_case(self.path,ident)
        self.assertEqual(view['progress']['previous_run_id'],second)
        self.assertIsNone(view['coverage']['references']['advisor']['found_percent'])
        data=fixture();data['intake']='Altfel de solicitare';lab.update_case(self.path,ident,data,1)
        self.assertNotIn('progress',lab.public_case(self.path,ident))

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'quote_test_lab'/'laboratory.sqlite3'
        self.batch=lab.create_batch(self.path)

    def test_blind_projection_does_not_contain_reference_lines_or_prices(self):
        case=fixture();case['customer_name']='PRIVATE NAME';case['customer_phone']='PRIVATE PHONE'
        ident=lab.add_case(self.path,self.batch,case)
        _,value=lab.begin_run(self.path,ident)
        self.assertNotIn('001-A',json.dumps(value));self.assertNotIn('references',value)
        self.assertNotIn('PRIVATE',json.dumps(lab.public_case(self.path,ident)))
        self.assertFalse(value['history_reuse'])

    def test_requires_original_intake_does_not_derive_it_from_invoice(self):
        case=fixture();case['intake']='';ident=lab.add_case(self.path,self.batch,case)
        with self.assertRaises(ValueError):lab.begin_run(self.path,ident)
        self.assertEqual(lab.dashboard(self.path)['metrics']['compared'],0)

    def test_native_identity_is_frozen_without_invalidating_legacy_empty_projection(self):
        value=lab.validate_case(fixture())
        self.assertNotIn('technical_identity',lab.blind_input(dict(id='synthetic',data=value)))
        value['technical_identity']={'source':'DSM /special/car/get_car','year':2015}
        frozen=lab.blind_input(dict(id='synthetic',data=value))
        self.assertEqual(frozen['technical_identity']['year'],2015)

    def test_batch_is_bounded_at_twenty_without_writing_other_files(self):
        sentinel=Path(self.temp.name)/'business.db';sentinel.write_bytes(b'production sentinel')
        for i in range(20):
            value=fixture();value['work_order_id']=str(i+1)
            lab.add_case(self.path,self.batch,value)
        with self.assertRaises(ValueError):lab.add_case(self.path,self.batch,fixture())
        self.assertEqual(sentinel.read_bytes(),b'production sentinel')
        self.assertEqual(lab.dashboard(self.path)['metrics']['cases'],20)

    def test_duplicate_run_and_edits_during_execution_are_rejected(self):
        ident=lab.add_case(self.path,self.batch,fixture());run,_=lab.begin_run(self.path,ident)
        with self.assertRaises(ValueError):lab.begin_run(self.path,ident)
        with self.assertRaises(ValueError):lab.update_case(self.path,ident,fixture(),1)
        self.assertTrue(lab.activate_run(self.path,run))
        self.assertTrue(lab.finish_run(self.path,run,robot()))
        self.assertFalse(lab.finish_run(self.path,run,dict(status='error')))
        self.assertEqual(lab.latest_run(self.path,ident)['state'],'finished')

    def test_wrong_vin_result_and_wrong_fiscal_namespace_never_pass(self):
        case=fixture();case['references']['invoice']['collection']='transaction'
        with self.assertRaises(ValueError):lab.add_case(self.path,self.batch,case)
        ident=lab.add_case(self.path,self.batch,fixture());run,_=lab.begin_run(self.path,ident);lab.activate_run(self.path,run)
        result=robot();result['vin']='WVWZZZ1KZ6W000002';lab.finish_run(self.path,run,result)
        self.assertEqual(lab.public_case(self.path,ident)['state'],'error')

    def test_three_way_comparison_and_invoice_additions(self):
        data=lab.validate_case(fixture());result=robot()
        cmp=lab.comparison(data,result);self.assertTrue(cmp['fully_comparable']);self.assertEqual(cmp['status'],'compared')
        data['references']['invoice']['parts'].append(dict(code='B',manufacturer='BRAND',quantity=1,unit='buc'))
        data['references']['invoice']['labors'][0]['quantity']='2'
        cmp=lab.comparison(data,result)
        self.assertEqual(cmp['reference_additions'],1);self.assertEqual(cmp['hours']['invoice_delta'],'0.5')
        self.assertEqual(cmp['status'],'differences')

    def test_blind_proposal_is_visible_but_never_counted_as_validated_quantity(self):
        data=lab.validate_case(fixture());result=robot();result['parts']=None
        result['proposed_parts']=[dict(code='001-A',manufacturer='BRAND',quantity=2,unit=None)]
        cmp=lab.comparison(data,result)
        self.assertFalse(cmp['fully_comparable']);self.assertIn('robot_parts_missing',cmp['issues'])
        self.assertIsNone(cmp['parts'][0]['robot'])
        self.assertEqual(cmp['parts'][0]['proposal'],dict(quantity=2,unit=None,validated=False))

    def test_unknown_units_or_unverified_scope_are_not_successes(self):
        data=lab.validate_case(fixture());result=robot()
        result['parts'][0]['unit']='ml';self.assertEqual(lab.comparison(data,result)['differences'],2)
        data['references']['invoice']['labors'][0]['unit']='pc'
        cmp=lab.comparison(data,result);self.assertIsNone(cmp['hours']['invoice_delta']);self.assertFalse(cmp['fully_comparable'])
        result['parts']=None
        self.assertIn('robot_parts_missing',lab.comparison(data,result)['issues'])

    def test_intake_edit_invalidates_old_result_but_reference_edit_does_not(self):
        ident=lab.add_case(self.path,self.batch,fixture());run,_=lab.begin_run(self.path,ident);lab.activate_run(self.path,run);lab.finish_run(self.path,run,robot())
        data=fixture();data['references']['invoice']['scope_note']='New note'
        lab.update_case(self.path,ident,data,1);self.assertFalse(lab.public_case(self.path,ident)['run']['stale'])
        data['intake']='Different requested work';lab.update_case(self.path,ident,data,2)
        shown=lab.public_case(self.path,ident);self.assertTrue(shown['run']['stale']);self.assertIsNone(shown['robot'])
        self.assertEqual(lab.dashboard(self.path)['metrics']['compared'],0)

    def test_interrupted_runs_are_explicit_errors(self):
        ident=lab.add_case(self.path,self.batch,fixture());lab.begin_run(self.path,ident)
        lab.recover_interrupted(self.path)
        self.assertEqual(lab.public_case(self.path,ident)['state'],'error')

    def test_public_views_do_not_expose_complete_vin(self):
        ident=lab.add_case(self.path,self.batch,fixture())
        self.assertNotIn(fixture()['vin'],json.dumps(lab.public_case(self.path,ident)))

    def test_duplicate_case_does_not_inflate_the_batch(self):
        lab.add_case(self.path,self.batch,fixture())
        with self.assertRaises(ValueError):lab.add_case(self.path,self.batch,fixture())

    def test_manual_review_uses_catalogue_codes_and_preserves_original_run(self):
        value=fixture();ident=lab.add_case(self.path,self.batch,value)
        run,_=lab.begin_run(self.path,ident);lab.activate_run(self.path,run)
        source=robot();source.update(parts=None,scope_confirmed=False,part_candidates=[dict(part_code='001-A',brand='BRAND',title='Synthetic part')])
        lab.finish_run(self.path,run,source)
        lab.review_run(self.path,ident,run,dict(evidence='Synthetic applicability evidence',scope_confirmed=True,
            parts=[dict(index=0,quantity=2,unit='buc')]))
        self.assertTrue(lab.public_case(self.path,ident)['comparison']['fully_comparable'])
        self.assertEqual(lab.public_case(self.path,ident)['robot']['validation_kind'],'human_reviewed_catalogue_candidates')
        with lab.connect(self.path) as db:
            raw=json.loads(db.execute('SELECT result_json FROM lab_runs WHERE id=?',(run,)).fetchone()[0])
            self.assertIsNone(raw['parts'])
        with self.assertRaises(ValueError):lab.review_run(self.path,ident,run,dict(evidence='x',parts=[dict(index=9,quantity=1,unit='buc')]))

    def test_variant_choice_does_not_choose_maximum_time(self):
        ident=lab.add_case(self.path,self.batch,fixture());run,_=lab.begin_run(self.path,ident);lab.activate_run(self.path,run)
        source=robot();source.update(parts=None,technical_hours=None,part_candidates=[dict(part_code='001-A',brand='BRAND')],
            technical_details=dict(variants=[dict(hours_status='available',technical_hours=1.5),dict(hours_status='available',technical_hours=8)]))
        lab.finish_run(self.path,run,source)
        lab.review_run(self.path,ident,run,dict(evidence='Synthetic variant evidence',variant_index=0,
            scope_confirmed=True,parts=[dict(index=0,quantity=2,unit='buc')]))
        self.assertEqual(lab.public_case(self.path,ident)['comparison']['hours']['robot'],'1.5')

    def test_confirmed_empty_parts_are_distinct_from_unavailable_parts(self):
        data=lab.validate_case(fixture());result=robot();result['parts']=[]
        for d in data['references'].values():d['parts']=[]
        self.assertTrue(lab.comparison(data,result)['fully_comparable'])
        result['parts']=None
        self.assertFalse(lab.comparison(data,result)['fully_comparable'])

    def test_explicit_no_billed_labour_is_zero_not_missing(self):
        self.assertEqual(lab.total_hours([]),'0')
        self.assertIsNone(lab.total_hours(None))

    def test_supplier_requests_cannot_order_or_mutate(self):
        for path in ('/cart','/orders/create','/checkout','/save','/car/repair/getRepair'):
            self.assertFalse(allowed('DELETE','https://www3.eoriginal.ro'+path))
        self.assertFalse(allowed('POST','https://www3.eoriginal.ro/cart'))
        self.assertFalse(allowed('POST','https://evil.example/search/searchVin'))
        self.assertTrue(allowed('POST','https://www3.eoriginal.ro/search/searchVin'))

    def test_dsm_document_identity_and_units_are_preserved(self):
        payload=dict(transaction=dict(transaction_head__id='1',transaction_head__code='Q1',car_body_series=fixture()['vin']),
            transaction_rows=[dict(transaction_row__type='W',transaction_row__name='Labor',transaction_row__qty__line=2,transaction_row__stock__id__uom='pc')])
        self.assertEqual(document(payload,fixture()['vin'],'1')['labors'][0]['unit'],'pc')
        with self.assertRaises(ValueError):document(payload,fixture()['vin'],'2')
