"""Synthetic acceptance cases; never relabel the live cohort's missing data."""
from copy import deepcopy
import unittest
import quote_test_lab as lab
from quote_test_quality import batch_goal,per_case,explicit_oe
from test_quote_test_lab import fixture,robot

def case(*,difference=False,unreviewed=False):
    data=fixture();data['parts_policy']='oe_only';result=robot()
    for doc in data['references'].values():
        doc['parts']=[dict(code='000123',manufacturer='OE BMW',name='Synthetic OE',quantity='2',unit='buc')]
        doc['parts'].append(dict(code='AF-9999',manufacturer='AF BRAND',name='Excluded',quantity=3,unit='buc'))
    result.update(parts_policy='oe_only',stage='completed',worker_revision='a'*40)
    result['parts']=[dict(code='000123',manufacturer='OE',name='Synthetic OE',quantity='1' if difference else '2',unit='buc')]
    if unreviewed:result.update(parts=None,scope_confirmed=False)
    return dict(robot=result,data=data,run=dict(state='finished',stale=False),comparison=lab.comparison(data,result))

class QualityTests(unittest.TestCase):
    def test_explicit_oe_namespace_does_not_infer_authenticity_from_brand_or_name(self):
        self.assertTrue(explicit_oe(dict(manufacturer='O.E. BMW',code='000 123')))
        for brand in ('BMW','OE QUALITY','OE CASTROL','AF BRAND'):
            self.assertFalse(explicit_oe(dict(manufacturer=brand,code='000123',name='original OE')))

    def test_oe_comparison_keeps_quantities_and_excludes_aftermarket_namespaces(self):
        cmp=case()['comparison']
        self.assertTrue(cmp['fully_comparable']);self.assertEqual(cmp['status'],'compared')
        self.assertEqual(len(cmp['parts']),1);self.assertEqual(cmp['parts'][0]['manufacturer'],'OE')
        self.assertEqual(cmp['parts'][0]['status'],'same')
        self.assertNotIn('AF-9999',str(cmp))

    def test_unknown_quantities_are_not_a_successful_oe_comparison(self):
        c=case(unreviewed=True);c['robot']['proposed_parts']=[dict(code='000123',manufacturer='OE',vin_cross_reference=True,quantity=None,unit=None)]
        c['comparison']=lab.comparison(c['data'],c['robot'])
        self.assertFalse(c['comparison']['fully_comparable'])
        self.assertEqual(len(c['comparison']['parts']),1)
        self.assertIsNone(c['comparison']['parts'][0]['robot'])
        self.assertFalse(per_case(c)['complete_correct'])

    def test_19_of_20_adjudicated_complete_matches_meet_target(self):
        result=batch_goal([case() for _ in range(19)]+[case(difference=True)])
        self.assertTrue(result['passed']);self.assertEqual(result['parts_accuracy_percent'],95)
        self.assertEqual(result['labour_accuracy_percent'],100)
        self.assertEqual(result['complete_accuracy_percent'],95)

    def test_18_of_20_cannot_be_rounded_up_to_95(self):
        result=batch_goal([case() for _ in range(18)]+[case(difference=True) for _ in range(2)])
        self.assertFalse(result['passed']);self.assertEqual(result['complete_accuracy_percent'],90)

    def test_missing_case_is_not_removed_from_denominator(self):
        result=batch_goal([case() for _ in range(19)]+[case(unreviewed=True)])
        self.assertEqual(result['cases'],20);self.assertEqual(result['validated_cases'],19)
        self.assertIsNone(result['parts_accuracy_percent']);self.assertFalse(result['passed'])

    def test_small_sample_and_preview_do_not_certify_the_target(self):
        self.assertFalse(batch_goal([case() for _ in range(19)])['passed'])
        result=batch_goal([case() for _ in range(20)],preview=True)
        self.assertFalse(result['passed']);self.assertEqual(result['status'],'preview')
        self.assertIsNone(result['complete_accuracy_percent'])

    def test_stale_failed_or_non_real_results_cannot_pass(self):
        for change in ('stale','error','mock'):
            c=case()
            if change=='stale':c['run']['stale']=True
            elif change=='error':c['robot']['error']='read_failed'
            else:c['robot']['worker_revision']='synthetic'
            self.assertFalse(batch_goal([deepcopy(c) for _ in range(20)])['passed'])

    def test_all_labour_only_work_does_not_claim_oe_parts_accuracy(self):
        c=case()
        c['robot']['parts']=[]
        for ref in c['data']['references'].values():ref['parts']=[]
        c['comparison']=lab.comparison(c['data'],c['robot'])
        r=batch_goal([deepcopy(c) for _ in range(20)])
        self.assertEqual(r['parts_applicable_cases'],0);self.assertIsNone(r['parts_accuracy_percent'])
        self.assertFalse(r['passed'])

    def test_extra_oe_parts_are_differences_even_when_all_reference_codes_exist(self):
        c=case();c['robot']['parts'].append(dict(code='000999',manufacturer='OE',quantity=1,unit='buc'))
        c['comparison']=lab.comparison(c['data'],c['robot'])
        self.assertEqual(c['comparison']['differences'],1)
        self.assertFalse(per_case(c)['parts_correct'])

    def test_human_corrections_do_not_become_blind_robot_accuracy(self):
        c=case();c['robot'].update(validation_kind='human_reviewed_catalogue_candidates',frozen_prediction=dict(parts=None,proposed_parts=[dict(code='000123',manufacturer='OE',quantity=None,unit=None)],technical_hours=None))
        quality=per_case(c)
        self.assertTrue(quality['assisted_parts_correct']);self.assertTrue(quality['assisted_labour_correct'])
        self.assertFalse(quality['parts_correct']);self.assertFalse(quality['labour_correct'])
        self.assertFalse(batch_goal([deepcopy(c) for _ in range(20)])['passed'])

    def test_verification_without_changing_the_frozen_prediction_can_count(self):
        c=case();c['robot'].update(validation_kind='human_reviewed_catalogue_candidates',frozen_prediction=dict(parts=deepcopy(c['robot']['parts']),technical_hours=c['robot']['technical_hours']))
        self.assertTrue(per_case(c)['complete_correct'])

    def test_selective_runs_from_different_reader_versions_cannot_certify_95(self):
        cases=[case() for _ in range(20)];cases[0]['robot']['worker_revision']='b'*40
        result=batch_goal(cases)
        self.assertFalse(result['passed']);self.assertIsNone(result['complete_accuracy_percent'])
        self.assertEqual(result['status'],'reader_revision_mismatch')
