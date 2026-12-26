"""Diagnostic percentages must not turn candidates into validated quotations."""
from copy import deepcopy
from unittest import TestCase
from quote_test_coverage import coverage
from test_quote_test_lab import fixture,robot


class CoverageTests(TestCase):
    def test_source_access_barrier_is_unavailable_not_zero_or_a_regression(self):
        for extra in ({'stage':'source_unavailable'},{'skipped_provider_reads':True}):
            r=dict(robot(),status='error',error='provider_access_blocked',**extra)
            result=self.report(result=r,run={'state':'error'})
            self.assertEqual(result['state'],'unavailable')
            self.assertIsNone(result['references']['advisor']['found_percent'])
            self.assertIsNone(result['references']['advisor']['found'])

    def test_native_quantities_are_diagnostic_and_do_not_confirm_applicability(self):
        r=robot();r['parts']=None;r['part_candidates']=[dict(part_code='001-A',brand='BRAND',quantity='2.00',unit='piece',quantity_confirmed=True,unit_confirmed=True)]
        a=self.report(result=r)['references']['advisor']
        self.assertEqual((a['quantity_read'],a['quantity_matches'],a['confirmed']),(1,1,0))
        r['part_candidates'].append(dict(r['part_candidates'][0],quantity='4'))
        self.assertEqual(self.report(result=r)['references']['advisor']['quantity_read'],0)

    def report(self,data=None,result=None,run=None):
        return coverage(data or fixture(),result if result is not None else robot(),run or {'state':'finished'})

    def test_exact_code_is_distinct_from_verified_quantity_and_applicability(self):
        r=robot();r['parts']=None;r['proposed_parts']=[dict(code='001 A',manufacturer='BRAND',quantity=2,unit='buc')]
        a=self.report(result=r)['references']['advisor']
        self.assertEqual((a['total'],a['found'],a['confirmed']),(1,1,0))
        self.assertEqual((a['found_percent'],a['confirmed_percent']),(100,0))

    def test_missing_reference_parts_are_not_hidden_and_extra_candidates_do_not_inflate(self):
        d=fixture();d['references']['advisor']['parts'].append(dict(code='B',manufacturer='BRAND',quantity=1,unit='buc'))
        r=robot();r['part_candidates']=[dict(part_code='EXTRA',brand='BRAND')]*4
        a=self.report(d,r)['references']['advisor']
        self.assertEqual((a['found'],a['total'],a['missing'],a['found_percent']),(1,2,1,50))
        self.assertEqual(a['parts'][1]['status'],'missing')

    def test_duplicates_aggregate_quantity_but_preserve_leading_zero_and_brand(self):
        d=fixture();d['references']['advisor']['parts'][0]['quantity']=1
        d['references']['advisor']['parts']*=2
        self.assertEqual(self.report(d)['references']['advisor']['confirmed'],1)
        for field,value in [('code','1A'),('manufacturer','OTHER'),('unit','set'),('quantity',3)]:
            r=robot();r['parts'][0][field]=value
            self.assertEqual(self.report(result=r)['references']['advisor']['confirmed'],0)

    def test_unavailable_stale_or_wrong_vehicle_has_no_percent_instead_of_zero(self):
        for r,run in [(None,{}),(robot(),{'state':'running'}),(robot(),{'state':'finished','stale':True}),
                      (dict(robot(),vin='OTHER'),{'state':'finished'})]:
            c=coverage(fixture(),r,run)['references']['advisor']
            self.assertIsNone(c['found_percent']);self.assertIsNone(c['missing'])

    def test_unverified_reference_and_empty_labour_only_lists_do_not_show_100(self):
        d=fixture();d['references']['advisor']['verified']=False
        self.assertIsNone(self.report(d)['references']['advisor']['found_percent'])
        d=fixture();d['references']['advisor']['parts']=[]
        self.assertIsNone(self.report(d)['references']['advisor']['found_percent'])

    def test_oe_policy_excludes_aftermarket_without_equating_brands(self):
        d=fixture();d['parts_policy']='oe_only'
        d['references']['advisor']['parts']=[dict(code='123456',manufacturer='OE BMW',quantity=1,unit='buc'),dict(code='B',manufacturer='BRAND',quantity=1,unit='buc')]
        r=robot();r['parts']=None;r['part_candidates']=[dict(part_code='123456',brand='OE')]
        a=self.report(d,r)['references']['advisor']
        self.assertEqual((a['total'],a['excluded'],a['found'],a['confirmed']),(1,1,1,0))

    def test_human_corrections_never_improve_original_prediction(self):
        r=robot();r['validation_kind']='human_reviewed_catalogue_candidates';r['frozen_prediction']=dict(parts=None,proposed_parts=[],technical_hours=None)
        a=self.report(result=r)['references']['advisor']
        self.assertEqual(a['confirmed'],0);self.assertIsNone(a['labour']['robot_hours'])
        r['frozen_prediction']=deepcopy(robot())
        self.assertEqual(self.report(result=r)['references']['advisor']['confirmed'],1)

    def test_invoice_additions_have_separate_denominator_and_hours_need_shared_scope(self):
        d=fixture();d['references']['invoice']['parts'].append(dict(code='B',manufacturer='BRAND',quantity=1,unit='buc'))
        d['references']['invoice']['scope_confirmed']=False
        c=self.report(d)
        self.assertEqual(c['references']['advisor']['found_percent'],100)
        self.assertEqual(c['references']['invoice']['found_percent'],50)
        self.assertIsNone(c['references']['invoice']['labour']['delta'])
        self.assertEqual(c['references']['advisor']['labour']['delta'],'0.0')

    def test_failed_partial_read_retains_diagnostic_but_marks_incomplete(self):
        c=self.report(result=dict(robot(),status='error',stage='parts_catalogue'),run={'state':'error'})
        self.assertEqual(c['state'],'partial');self.assertEqual(c['references']['advisor']['found'],1)

    def test_missing_reference_code_stays_in_denominator(self):
        d=fixture();d['references']['advisor']['parts'].append(dict(code='',manufacturer='',quantity=1,unit='buc'))
        a=self.report(d)['references']['advisor']
        self.assertEqual((a['total'],a['found'],a['found_percent']),(2,1,50))
        self.assertEqual(a['parts'][1]['status'],'reference_unusable')
