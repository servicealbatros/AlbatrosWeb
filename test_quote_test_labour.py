import unittest
from quote_test_labour import calculate
def row(ref,work,hours=1,qualifiers=None):return dict(operation={'reference':ref},variants=[dict(work_id=work,technical_hours=hours,hours_status='available',qualifiers=qualifiers)])
def op(ref):return dict(intent=ref,status='selected',reference=ref)
class LabourTests(unittest.TestCase):
    def test_manual_gearbox_can_use_source_base_only_against_explicit_automatic_variant(self):
        from quote_test_labour import select_variant
        base=dict(qualifiers='Standard',technical_hours=2)
        auto=dict(qualifiers='cu cutie de viteze automată',technical_hours=3)
        self.assertEqual(select_variant([base,auto],{'gearbox':'Manual'})[0],base)
        self.assertEqual(select_variant([base,auto],{'gearbox':'Automatic'})[0],auto)
        self.assertIsNone(select_variant([base,auto],{})[0])
        self.assertIsNone(select_variant([base,dict(auto,qualifiers='with air conditioning')],{'gearbox':'Manual'})[0])

    def test_partial_source_union_is_visible_but_not_a_complete_total(self):
        a=row('a','A',2.7);b=row('b','B',2.7);c=row('c','C',.4)
        def sub(w,h):return dict(workIdField=w,workTimeField=h)
        a['variants'][0]['included_operations']=dict(status='available',items=[sub('alignment',1.2),sub('left',1.5)])
        b['variants'][0]['included_operations']=dict(status='available',items=[sub('alignment',1.2),sub('right',1.5)])
        r=calculate([op('a'),op('b'),op('c')],[a,b,c])
        self.assertEqual(r['native_partition_subtotal'],4.2)
        self.assertIsNone(r['technical_hours']);self.assertFalse(r['subtotal_is_full_quote'])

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
