import unittest
from unittest.mock import AsyncMock
from quote_test_planner import plan,extract,propose_parts,timing_family
from quote_test_scope import scoped_plan,clean_code,coverage


def operation(ref,description):return dict(reference=ref,description=description,path=[description])


class PlannerTests(unittest.IsolatedAsyncioTestCase):
    def test_explicit_front_arm_and_link_pairs_keep_four_native_side_jobs(self):
        ops=[operation('arm-l','Braț de suspensie axa fata stânga înlocuire'),
             operation('arm-r','Braț de suspensie Punte față dreapta înlocuire'),
             operation('link-l','Bieletă antiruliu axa fata stânga înlocuire'),
             operation('link-r','Bieletă antiruliu Punte față dreapta înlocuire')]
        rows=plan('BASCULE FATA + BIELETE BARA STAB',ops)
        self.assertEqual({r['reference'] for r in rows},{'arm-l','arm-r','link-l','link-r'})
        self.assertTrue(all(r['status']=='selected' for r in rows))
        self.assertTrue(all(r['source_pair_request'] for r in rows))

    def test_singular_arm_does_not_guess_both_sides(self):
        rows=plan('brat suspensie fata',[operation('left','Braț suspensie fata stanga înlocuire'),operation('right','Braț suspensie fata dreapta înlocuire')])
        self.assertEqual(len(rows),1);self.assertIsNone(rows[0]['reference'])

    def test_native_pair_job_is_preferred_over_two_single_jobs(self):
        rows=plan('ambele bascule fata',[operation('pair','Braț suspensie fata ambele înlocuire'),
            operation('left','Braț suspensie fata stanga înlocuire'),operation('right','Braț suspensie fata dreapta înlocuire')])
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['reference'],'pair')

    def test_one_missing_side_is_retained_as_a_missing_operation(self):
        rows=plan('bascule fata',[operation('left','Braț suspensie fata stanga înlocuire')])
        self.assertEqual(len(rows),2)
        self.assertEqual(sum(r['status']=='selected' for r in rows),1)
        self.assertEqual(sum(r['status']=='not_found' for r in rows),1)

    def test_native_toothed_belt_is_a_timing_operation_not_an_accessory_belt(self):
        value=plan('schimb distributie',[operation('timing','Set de curea dințată înlocuire'),operation('drive','Curea agregate înlocuire')])
        self.assertEqual(value[0]['reference'],'timing')
        self.assertEqual(timing_family(value),'belt')
        value=plan('schimb distributie',[operation('timing','Curea dințată înlocuire'),operation('idler','Rolă de ghidare pentru cureaua dințată înlocuire')])
        self.assertEqual(value[0]['reference'],'timing')

    def test_timing_inspection_does_not_turn_into_a_replacement_norm(self):
        value=plan('verificare distributie',[operation('replace','Curea dințată înlocuire')])
        timing=next(v for v in value if v['intent']=='timing_unknown')
        self.assertNotEqual(timing['reference'],'replace')
        self.assertIsNone(timing_family(value))

    async def test_source_aliases_must_return_identical_work_ids_before_selection(self):
        ops=[operation('a','Filtrul spațiului de habitaclu înlocuire'),operation('b','Filtrul spațiului de habitaclu înlocuire')]
        async def read(_id,_file,_vin,reference,**kwargs):
            return dict(operation=next(o for o in ops if o['reference']==reference),variants=[dict(work_id=5,technical_hours=.2,hours_status='available',qualifiers='Standard')])
        result=await extract(read,'private','TEST','filtru habitaclu',ops)
        self.assertEqual(result['technical_hours'],.2)
        self.assertEqual(result['operation_plan'][0]['equivalent_source_aliases'],['a','b'])

    def test_oil_filter_request_does_not_expand_to_all_filters_or_a_plug(self):
        legacy=[dict(requested_item=name,search=name,kind='SYNTHETIC') for name in
                ('filtru ulei','filtru aer','filtru combustibil','filtru habitaclu','bușon baie ulei')]
        selected=scoped_plan('ULEI + FILTRU ULEI',legacy)
        self.assertEqual([p['requested_item'] for p in selected],['filtru ulei','ulei motor'])
        status=coverage('ULEI + FILTRU ULEI',selected,[dict(requested_item='filtru ulei')])
        self.assertIn('ulei motor',status['missing_requested_parts'])
        self.assertFalse(status['automatic_offer_ready'])

    def test_explicit_spark_plugs_are_a_parts_request_too(self):
        rows=scoped_plan('revizie ulei filtre si bujii originale',[])
        self.assertIn('bujii',[r['requested_item'] for r in rows])
        self.assertNotIn('bujii incandescente',[r['requested_item'] for r in rows])

    def test_native_interior_filter_alias_is_kept_within_cabin_scope(self):
        rows=scoped_plan('filtru habitaclu',[])
        self.assertEqual(len(rows),1)
        self.assertIn('filtru spatiu interior',rows[0]['catalogue_aliases'])

    def test_stock_badge_is_not_part_of_the_sku_and_leading_zero_is_preserved(self):
        self.assertEqual(clean_code('- Stoc AD 03C 012 7400 A'),'03C 012 7400 A')
        self.assertEqual(clean_code('000123-AD'),'000123-AD')

    def test_unspecified_distribution_is_not_implicitly_a_belt(self):
        rows=plan('DISTRIBUTIE si revizie',[operation('chain','Lanț de distribuție demontare și montare')])
        self.assertNotIn('timing_belt',[r['intent'] for r in rows])
        self.assertEqual(timing_family(rows),'chain')
        ambiguous=plan('distributie',[operation('chain','Lanț de distribuție înlocuire'),operation('belt','Curea de distribuție înlocuire')])
        self.assertIsNone(timing_family(ambiguous))

    def test_native_timing_resolution_unlocks_the_matching_parts_family(self):
        query='schimb distributie; distribuție pe curea'
        self.assertEqual(scoped_plan(query,[]),[])
        rows=scoped_plan(query,[],resolved_timing_family='belt')
        self.assertEqual([r['requested_item'] for r in rows],['kit distribuție pe curea'])
        import re
        self.assertRegex('SET CURELE DINTATE',rows[0]['kind'])
        self.assertIsNone(re.search(rows[0]['kind'],'CUREA DINTATA'))
        self.assertEqual(scoped_plan(query,[],resolved_timing_family='invoice_hint'),[])

    def test_complete_source_timing_set_is_not_lost_among_subcomponent_rows(self):
        rows=plan('distributie',[operation('upper','Lanț de distribuție sus înlocuire'),
            operation('lower','Lanț de distribuție jos înlocuire'),
            operation('tensioner','Întinzător lanț de distribuție înlocuire'),
            operation('set','Set lanțuri de distribuție înlocuire')])
        self.assertEqual(next(r for r in rows if r['intent']=='timing_unknown')['reference'],'set')

    async def test_one_failed_detail_keeps_other_independent_norms(self):
        ops=[operation('oil','Ulei de motor înlocuire'),operation('filter','Filtru de ulei înlocuire')]
        read=AsyncMock(side_effect=[RuntimeError('PRIVATE'),dict(technical_hours=.3,variants=[])])
        value=await extract(read,'private-identity','SYNTHETIC','schimb ulei si filtru ulei',ops)
        self.assertEqual(len(value['operation_details']),1)
        self.assertEqual(len(value['technical_detail_failures']),1)
        self.assertNotIn('PRIVATE',str(value))

    def test_independent_proposal_is_concrete_and_does_not_certify_default_quantities(self):
        candidates=[dict(part_code='OTHER',brand='BOSCH',requested_item='filtru ulei',quantity=1),
                    dict(part_code='CHOSEN',brand='MANN-FILTER',requested_item='filtru ulei',quantity=1)]
        proposal=propose_parts(candidates,'schimb filtru ulei')
        self.assertEqual(len(proposal),1);self.assertEqual(proposal[0]['code'],'CHOSEN')
        self.assertFalse(proposal[0]['quantity_confirmed']);self.assertFalse(proposal[0]['unit_confirmed'])
        self.assertTrue(proposal[0]['application_review_required'])

    def test_native_brand_punctuation_does_not_change_predefined_preference(self):
        rows=[dict(part_code='OTHER',brand='BOSCH',requested_item='filtru ulei'),dict(part_code='CHOSEN',brand='MANNFILTER',requested_item='filtru ulei')]
        self.assertEqual(propose_parts(rows,'filtru ulei')[0]['code'],'CHOSEN')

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

    async def test_native_combined_oil_and_filter_is_read_once_not_summed(self):
        ops=[operation('oil','Ulei de motor înlocuire'),operation('filter','Filtru de ulei înlocuire'),operation('combined','Ulei de motor și filtru înlocuire')]
        read=AsyncMock(return_value=dict(operation=ops[-1],technical_hours=.33,variants=[dict(work_id=77,technical_hours=.33,hours_status='available',qualifiers=None)]))
        result=await extract(read,'private','SYNTHETIC','schimb ulei + filtru ulei',ops)
        self.assertEqual(read.await_count,1)
        self.assertEqual(result['technical_hours'],.33)
        self.assertEqual(len(result['labour_calculation']['duplicate_works_omitted']),1)

    async def test_native_oil_combination_does_not_cover_an_additional_filter(self):
        ops=[operation('combined','Ulei de motor și filtru înlocuire'),operation('air','Filtru de aer înlocuire')]
        async def read(_id,_file,_vin,reference,**kwargs):
            op=next(o for o in ops if o['reference']==reference)
            return dict(operation=op,variants=[dict(work_id=reference,technical_hours=.33,hours_status='available',qualifiers=None)])
        result=await extract(read,'private','SYNTHETIC','schimb ulei + filtru ulei + filtru aer',ops)
        self.assertIsNone(result['technical_hours'])

    async def test_multiple_source_times_are_not_blindly_summed(self):
        ops=[operation('oil','Ulei de motor înlocuire'),operation('filter','Filtru de ulei înlocuire')]
        read=AsyncMock(side_effect=[dict(technical_hours=.2,variants=[]),dict(technical_hours=.3,variants=[])])
        value=await extract(read,'private-identity','SYNTHETIC','schimb ulei si filtru ulei',ops)
        self.assertGreaterEqual(len(value['operation_details']),1)
        self.assertIsNone(value['technical_hours'])
        self.assertEqual(value['total_status'],'overlap_and_scope_review_required')
