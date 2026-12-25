import unittest
from quote_scope_manifest import manifest
from quote_test_scope import scoped_plan,coverage
from quote_test_planner import plan,timing_family

class ManifestTests(unittest.TestCase):
    def test_explicit_filters_override_generic_service(self):
        value=manifest('CURATAT GALERIE ADMISIE, REVIZIE ULEI + FILTRU ULEI + FILTRU MOTORINA, GARNITURI TERMOFLOT')
        ids={o['id'] for o in value['operations']}
        self.assertTrue({'intake_cleaning','engine_oil','oil_filter','fuel_filter','oil_cooler_seals'}<=ids)
        self.assertFalse(ids&{'air_filter','cabin_filter'})

    def test_transmission_compartments_do_not_inject_engine_service(self):
        value=manifest('schimb distribuție; schimb ulei cutie de viteze; schimb ulei cutie de transfer; schimb ulei diferențial fata; schimb ulei grup spate')
        ids={o['id'] for o in value['operations']}
        self.assertTrue({'timing_unknown','transmission_oil_unknown','transfer_case_oil','differential_oil_front','differential_oil_rear'}<=ids)
        self.assertFalse(ids&{'engine_oil','oil_filter','air_filter','cabin_filter','fuel_filter'})
        self.assertTrue(coverage(value['clauses'][0]['text'],[],[])['missing_requested_parts'])

    def test_inspection_is_not_replacement(self):
        value=manifest('revizie ulei + filtru ulei; verificare discuri frana fata + placute frana fata')
        inspected=[o for o in value['operations'] if o['id'].startswith('brake_')]
        self.assertEqual(len(inspected),2)
        self.assertTrue(all(o['mode']=='inspection' for o in inspected))
        self.assertFalse(any('frana' in p['requested_item'] for p in scoped_plan('verificare discuri frana fata + placute frana fata',[])))

    def test_unrecognized_clause_cannot_disappear(self):
        value=coverage('schimb ulei motor; calibrare aparat necunoscut',[],[])
        self.assertIn('calibrare aparat necunoscut',value['unresolved_clauses'])
        self.assertFalse(value['automatic_offer_ready'])
        self.assertIn('unresolved_clause',{r['intent'] for r in plan('schimb ulei motor; calibrare aparat necunoscut',[])})

    def test_oil_cooler_seal_does_not_add_engine_oil_service(self):
        value=manifest('inlocuire garnituri racitor ulei')
        self.assertIn('oil_cooler_seals',{o['id'] for o in value['operations']})
        self.assertNotIn('engine_oil',{o['id'] for o in value['operations']})

    def test_belt_and_chain_never_choose_one_from_set_title(self):
        rows=[dict(reference='a',description='set lant distributie inlocuire',path=['set lant distributie inlocuire']),dict(reference='b',description='curea distributie inlocuire',path=['curea distributie inlocuire'])]
        value=plan('schimb distributie',rows)
        self.assertEqual(value[0]['status'],'ambiguous')
        self.assertIsNone(timing_family(value))
