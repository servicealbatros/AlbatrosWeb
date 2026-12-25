import unittest
from quote_test_fluids import compartments
class FluidTests(unittest.TestCase):
    def test_engine_specification_is_never_used_for_transmission(self):
        value=compartments({'engOil':{'engine_capacity':{'value':5.5}}},{'engine_oil','transfer_case_oil'})
        lookup={r['intent']:r for r in value}
        self.assertEqual(lookup['engine_oil']['status'],'source_options_require_selection')
        self.assertEqual(lookup['transfer_case_oil']['status'],'not_exposed')
        self.assertEqual(lookup['transfer_case_oil']['options'],[])
    def test_ambiguous_source_compartments_remain_separate(self):
        value=compartments({'transmis manuala A':{},'transmis manuala B':{}},{'transmission_oil_unknown'})
        self.assertEqual(value[0]['status'],'ambiguous_compartment')

    def test_native_all_lub_sections_keep_refill_notes_and_ranges(self):
        raw={'allLub':[{'lubricant_id':'automatic-transmission','lubricant_description':'Cutie de viteze automata','types':[{'value':'ATF-3+'}],'capacities':[{'description':'Scurgere si reumplere','value':None,'note':{'id':'130'}}]},
            {'lubricant_id':'differential','lubricant_description':'Diferential','capacities':[{'description':'Diferential spate','minimum':.8,'maximum':.9,'range':True,'value':None}]}]}
        lookup={r['intent']:r for r in compartments(raw,{'automatic_transmission_oil','differential_oil_rear','differential_oil_front'})}
        self.assertEqual(lookup['automatic_transmission_oil']['status'],'source_options_require_selection')
        self.assertTrue(lookup['automatic_transmission_oil']['source_notes_require_review'])
        self.assertEqual(lookup['differential_oil_rear']['options'][0]['capacities'][0]['minimum'],.8)
        self.assertEqual(lookup['differential_oil_front']['status'],'not_exposed')
