"""Synthetic examples; not the requested twenty real DSM comparisons."""
from copy import deepcopy
from unittest import TestCase
from technical_benchmark import compare,eligibility,key,select_cases,summary


def fixture(ident=1):
    vin=f'WVWZZZ1KZ6W{ident:06d}'
    return dict(case_id=f'C{ident:02d}',transaction_id=str(ident),vin=vin,registered_car_vin=vin,
        customer_type='individual',customer_type_evidence='synthetic client type field',
        document_type='2',status='billed',operation_groups=['brakes'],
        parts=[dict(code='01-ABC',manufacturer='BRAND',quantity=2,unit='buc')],labors=[dict(unit='h',quantity=1.5)])


def prediction(case):
    return dict(transaction_id=case['transaction_id'],vin=case['vin'],status='ready',
        source_evidence=dict(provider='TecRMI via AutoTotal',captured_at='2026-01-01T10:00:00Z',
                             operation_references=['synthetic op 1'],vehicle_identity_verified=True,
                             parts_reference='synthetic parts result',hours_reference='synthetic hours result'),
        required_parts=[dict(code='01 ABC',manufacturer='BRAND',quantity=2,unit='pc')],technical_hours=1.5,scope_confirmed=True)


class BenchmarkTests(TestCase):
    def test_exact_case_matches_without_modifying_inputs(self):
        case=fixture();source=prediction(case);before=deepcopy((case,source))
        result=compare(case,source)
        self.assertEqual(result['status'],'compared')
        self.assertEqual(result['hours_delta'],'0.0')
        self.assertEqual((case,source),before)

    def test_missing_person_type_is_not_inferred_from_a_person_name(self):
        case=fixture();case.update(customer_type='unknown',customer_name='Nume Prenume')
        self.assertIn('individual_customer_not_verified',eligibility(case))
        self.assertEqual(select_cases([case],1)['selected'],0)

    def test_mismatched_vin_or_document_cannot_pass(self):
        case=fixture();source=prediction(case);source['vin']=fixture(2)['vin']
        self.assertEqual(compare(case,source)['status'],'not_comparable')
        source=prediction(case);source['transaction_id']='2'
        self.assertEqual(compare(case,source)['status'],'not_comparable')

    def test_missing_source_parts_never_counts_as_success(self):
        case=fixture();source=prediction(case);source['required_parts']=None
        result=compare(case,source)
        self.assertFalse(result['parts_comparable'])
        self.assertEqual(result['parts_status'],'not_exposed')
        self.assertEqual(summary([result])['fully_compared'],0)

    def test_code_normalization_preserves_leading_zeros_and_manufacturer(self):
        self.assertNotEqual(key('01 ABC'),key('1 ABC'))
        case=fixture();source=prediction(case);source['required_parts'][0]['manufacturer']='OTHER'
        result=compare(case,source)
        self.assertEqual(result['parts'][0]['status'],'reference_needs_review')
        self.assertEqual(result['additional_advisor_parts'][0]['status'],'additional_or_alternative_needs_review')

    def test_parts_and_hours_differences_are_reported_separately(self):
        case=fixture();source=prediction(case);source['technical_hours']=2
        source['required_parts'][0]['quantity']=1
        result=compare(case,source)
        self.assertEqual(result['parts'][0]['status'],'quantity_difference')
        self.assertEqual(result['hours_delta'],'-0.5')
        self.assertEqual(result['labour_status'],'hours_difference_to_explain')

    def test_non_hour_units_unknown_scope_and_missing_quantity_are_not_guessed(self):
        case=fixture();source=prediction(case);case['labors'][0]['unit']='pc'
        self.assertFalse(compare(case,source)['labour_comparable'])
        case=fixture();source['scope_confirmed']=False
        self.assertIsNone(compare(case,source)['hours_delta'])
        source['required_parts'][0]['quantity']=None
        self.assertEqual(compare(case,source)['parts'][0]['status'],'quantity_unavailable')

    def test_twenty_cases_are_unique_and_diverse_before_comparison(self):
        rows=[fixture(i) for i in range(1,26)]
        for i,row in enumerate(rows):row['operation_groups']=['brakes' if i<20 else 'engine']
        cohort=select_cases(rows)
        self.assertTrue(cohort['complete'])
        self.assertEqual(len({r['vin'] for r in cohort['cases']}),20)
        self.assertIn('engine',cohort['operation_groups'])

    def test_insufficient_evidence_is_never_filled_to_twenty(self):
        rows=[fixture(1),fixture(1),fixture(2)]
        cohort=select_cases(rows)
        self.assertEqual(cohort['selected'],2)
        self.assertFalse(cohort['complete'])

    def test_part_units_are_not_silently_converted(self):
        case=fixture();source=prediction(case);source['required_parts'][0]['unit']='ml'
        self.assertEqual(compare(case,source)['parts'][0]['status'],'unit_unverified')
        self.assertFalse(compare(case,source)['parts_comparable'])

    def test_source_backing_is_required_for_both_results(self):
        case=fixture();source=prediction(case);source.pop('source_evidence')
        self.assertIn('independent_catalogue_evidence_missing',compare(case,source)['blockers'])
        source=prediction(case);source['source_evidence'].pop('parts_reference')
        self.assertFalse(compare(case,source)['parts_comparable'])
        source=prediction(case);source['source_evidence'].pop('hours_reference')
        self.assertFalse(compare(case,source)['labour_comparable'])
