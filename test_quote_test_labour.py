import unittest
from quote_test_labour import calculate
def row(ref,work,hours=1,qualifiers=None):return dict(operation={'reference':ref},variants=[dict(work_id=work,technical_hours=hours,hours_status='available',qualifiers=qualifiers)])
def op(ref):return dict(intent=ref,status='selected',reference=ref)
class LabourTests(unittest.TestCase):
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
