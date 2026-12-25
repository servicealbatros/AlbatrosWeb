import unittest
from quote_test_labour import calculate
def row(ref,work,hours=1,qualifiers=None):return dict(operation={'reference':ref},variants=[dict(work_id=work,technical_hours=hours,hours_status='available',qualifiers=qualifiers)])
def op(ref):return dict(intent=ref,status='selected',reference=ref)
class LabourTests(unittest.TestCase):
    def test_native_standard_is_neutral_but_equipment_is_not(self):
        self.assertEqual(calculate([op('a')],[row('a','1',1.25,'Standard')])['technical_hours'],1.25)
        self.assertIsNone(calculate([op('a')],[row('a','1',1.25,'with air conditioning')])['technical_hours'])

    def test_native_subpositions_are_reconciled_and_overlaps_count_once(self):
        first=row('a','A',1);second=row('b','B',1.4)
        def sub(w,h):return dict(workIdField=w,workTimeField=h,isOnlyForReferenceField=False,isCompositeTimeField=False)
        first['variants'][0]['included_operations']=dict(status='available',items=[sub('wheel',.3),sub('pads',.7)])
        second['variants'][0]['included_operations']=dict(status='available',items=[sub('wheel',.3),sub('discs',1.1)])
        value=calculate([op('a'),op('b')],[first,second])
        self.assertEqual(value['technical_hours'],2.1)
        self.assertEqual(value['duplicate_subpositions_omitted'],['wheel'])
        second['variants'][0]['included_operations']['items'][1]['workTimeField']=5
        self.assertIsNone(calculate([op('a'),op('b')],[first,second])['technical_hours'])

    def test_duplicates_are_not_summed(self):
        v=calculate([op('a'),op('b')],[row('a','1'),row('b','1')])
        self.assertEqual(v['technical_hours'],1)
        self.assertEqual(len(v['duplicate_works_omitted']),1)
    def test_compound_time_requires_native_calculation(self):
        v=calculate([op('a'),op('b')],[row('a','1'),row('b','2',2)])
        self.assertIsNone(v['technical_hours'])
        self.assertFalse(v['arithmetic_sum_used'])
    def test_unresolved_qualifier_or_scope_blocks_total(self):
        self.assertIsNone(calculate([op('a')],[row('a','1',qualifiers=['with air conditioning'])])['technical_hours'])
        self.assertIsNone(calculate([op('a'),dict(intent='other',status='not_found')],[row('a','1')])['technical_hours'])
