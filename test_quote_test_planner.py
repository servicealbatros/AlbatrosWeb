import unittest
from unittest.mock import AsyncMock
from quote_test_planner import plan,extract,propose_parts


def operation(ref,description):return dict(reference=ref,description=description,path=[description])


class PlannerTests(unittest.IsolatedAsyncioTestCase):
    def test_independent_proposal_is_concrete_and_does_not_certify_default_quantities(self):
        candidates=[dict(part_code='OTHER',brand='BOSCH',requested_item='filtru ulei',quantity=1),
                    dict(part_code='CHOSEN',brand='MANN-FILTER',requested_item='filtru ulei',quantity=1)]
        proposal=propose_parts(candidates,'schimb filtru ulei')
        self.assertEqual(len(proposal),1);self.assertEqual(proposal[0]['code'],'CHOSEN')
        self.assertFalse(proposal[0]['quantity_confirmed']);self.assertFalse(proposal[0]['unit_confirmed'])
        self.assertTrue(proposal[0]['application_review_required'])

    def test_exact_intent_does_not_select_an_alternative_allowance(self):
        ops=[operation('oil','Ulei de motor înlocuire'),operation('filter','Filtru de ulei de motor înlocuire')]
        proposal=plan('schimb ulei motor',ops)
        oil=next(p for p in proposal if p['intent']=='engine_oil')
        self.assertEqual(oil['reference'],'oil')

    def test_ambiguous_source_rows_remain_unselected(self):
        ops=[operation('one','Alternator demontare și montare'),operation('two','Generator înlocuire')]
        proposal=plan('schimb alternator',ops)
        value=next(p for p in proposal if p['intent']=='alternator')
        self.assertEqual(value['status'],'ambiguous');self.assertIsNone(value['reference'])

    def test_oil_filter_never_becomes_flange_or_gearbox_filter(self):
        ops=[operation('flange','Flanșă de filtru de ulei înlocuire'),
             operation('gearbox','Filtru de ulei transmisie înlocuire'),
             operation('correct','Filtru de ulei de motor înlocuire'),
             operation('oil','Ulei de motor înlocuire')]
        rows=plan('ULEI + FILTRU ULEI',ops)
        self.assertEqual(next(p for p in rows if p['intent']=='oil_filter')['reference'],'correct')
        self.assertEqual(next(p for p in rows if p['intent']=='engine_oil')['reference'],'oil')

    async def test_multiple_source_times_are_not_blindly_summed(self):
        ops=[operation('oil','Ulei de motor înlocuire'),operation('filter','Filtru de ulei înlocuire')]
        read=AsyncMock(side_effect=[dict(technical_hours=.2,variants=[]),dict(technical_hours=.3,variants=[])])
        value=await extract(read,'private-identity','SYNTHETIC','schimb ulei si filtru ulei',ops)
        self.assertGreaterEqual(len(value['operation_details']),1)
        self.assertIsNone(value['technical_hours'])
        self.assertEqual(value['total_status'],'overlap_and_scope_review_required')
