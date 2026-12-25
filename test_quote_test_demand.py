import unittest
from quote_test_demand import demand,manifest
class DemandTests(unittest.TestCase):
    def test_generic_number_cannot_become_a_part_number_or_quantity(self):
        r=dict(itemMpIdField=12,genArtNoField=7,genCritNoField=0,genCritValueField='')
        d=demand([r,r],'123',77)
        self.assertEqual(len(d['categories']),1)
        self.assertIsNone(d['categories'][0]['orderable_part_number'])
        self.assertIsNone(d['categories'][0]['required_quantity'])
        self.assertFalse(d['complete_repair_bom'])
    def test_unconfirmed_variant_does_not_bind_part_selection(self):
        parsed=demand([dict(genArtNoField=7)],'123',77)
        d=dict(operation={'reference':'a'},variants=[dict(work_id=77,qualifiers=['front axle'],native_parts_demand={'parsed':parsed})])
        result=manifest([dict(intent='oil_filter',reference='a')],[d])
        self.assertFalse(result[0]['variant_confirmed'])

    def test_native_gearbox_variant_is_used_consistently_for_time_and_parts_demand(self):
        variants=[dict(work_id=1,qualifiers='cu cutie de viteze automată'),dict(work_id=2,qualifiers='Standard')]
        detail=dict(operation={'reference':'a'},variants=variants)
        result=manifest([dict(intent='timing_chain',reference='a',status='selected')],[detail],vehicle=dict(gearbox='Automatic'))
        self.assertEqual([r['work_id'] for r in result if r['variant_confirmed']],[1])
