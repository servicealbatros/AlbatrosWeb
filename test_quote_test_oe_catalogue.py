import unittest,json
from unittest.mock import AsyncMock
from types import SimpleNamespace
from quote_test_oe_catalogue import select_targets,full_group,positive_timing_family
from quote_test_scope import scoped_plan
from autototal_request_worker import _select_vehicle_type,_decoded_drivetrain,_vin_body_models
from quote_test_labour import select_variant
from quote_test_worker import allowed

def node(g,name,link=1,childs=None):return dict(quickgroupid=str(g),name=name,link=link,childs=childs or [])
def vehicle(i,name,**facts):return dict(typeIdField=i,typeNameField=name,typeDetailsField=[dict(addInfoKeyIdField=int(k),addInfoKeyValueField=str(v)) for k,v in facts.items()])

class LinkedOeTests(unittest.TestCase):
    def test_quick_fluid_reference_does_not_skip_original_service_catalogue(self):
        from quote_test_oe_catalogue import original_catalogue_families
        candidate=dict(requested_item='ulei motor',manufacturer_ref='SYNTHETIC',vin_exact=True,match=1)
        plan=[dict(requested_item='ulei motor'),dict(requested_item='filtru ulei')]
        self.assertEqual(original_catalogue_families(plan,[candidate]),{'engine_oil','oil_filter'})

    def test_explicit_front_and_rear_pad_request_gets_two_axle_specific_targets(self):
        tree=dict(categs=[node(1,'Sistem de franare',0,[node(2,'Placute frana')])])
        query='inloc placute fata spate';plan=scoped_plan(query,[])
        targets,_=select_targets(query,plan,tree,[])
        self.assertEqual(len(targets),2)
        self.assertEqual({(t['front'],t['rear']) for t in targets},{(True,False),(False,True)})
        self.assertTrue(all(t['require_position_context'] for t in targets))

    def test_thermostat_scope_is_not_lost_between_intake_and_native_targets(self):
        from quote_test_scope import family
        query='CORP TERMOSTAT,VERIFICARE SI COMPLETARE ULEI'
        tree=dict(categs=[node(1,'Sistem de racire motor',0,[node(2,'Termostat')])])
        plan=scoped_plan(query,[]);self.assertEqual(family('termostat'),'thermostat')
        targets,_=select_targets(query,plan,tree,[])
        self.assertEqual([r['group_id'] for r in targets],[2])
        self.assertNotIn('engine_oil',{family(p['requested_item']) for p in plan})

    def test_timing_requires_explicit_applicability_not_a_search_group_hit(self):
        evidence=dict(source_catalogue_reference=True,catalogue_context_bound=True,component_name_verified=True)
        chain=dict(evidence,requested_item='kit distribuție pe lanț',native_applicability='FULLY',match=0)
        belt=dict(evidence,requested_item='kit distribuție pe curea',native_applicability='PARTIAL',match=1)
        self.assertEqual(positive_timing_family([chain,belt]),'chain')
        belt['native_applicability']='FULLY'
        self.assertIsNone(positive_timing_family([chain,belt]))
        self.assertIsNone(positive_timing_family([dict(chain,native_applicability='NOT_EXPOSED',match=1)]))
    def test_timing_heading_is_replaced_by_real_linked_leaves(self):
        tree=dict(categs=[node(1,'Curea distributie',0,[node(2,'Curea distributie/ Set'),node(3,'Set curea de distributie')])])
        query='distributie pe curea';plan=scoped_plan(query,[])
        targets,diag=select_targets(query,plan,tree,[dict(requested_item='kit distribuție pe curea',group_id=1,terms=('timing belt',))])
        self.assertEqual({t['group_id'] for t in targets},{2,3})
        self.assertTrue(all(t['component_only'] for t in targets))
        self.assertEqual(diag[0]['status'],'linked_native_categories')

    def test_identical_oil_labels_keep_compartments_separate(self):
        tree=dict(categs=[node(1,'Motor',0,[node(2,'Ungere',0,[node(3,'Uleiuri')])]),node(4,'Cutie de viteze automata',0,[node(5,'Uleiuri')])])
        query='ulei motor';targets,_=select_targets(query,scoped_plan(query,[]),tree,[])
        self.assertEqual([t['group_id'] for t in targets],[3])
        query='ulei cutie automata';targets,_=select_targets(query,scoped_plan(query,[]),tree,[])
        self.assertEqual([t['group_id'] for t in targets],[5])

    def test_an_inspection_does_not_add_repair_fluids(self):
        query='PIERDERI ANTIGEL';targets,_=select_targets(query,scoped_plan(query,[]),dict(categs=[node(3,'Antigel')]),[])
        self.assertEqual(targets,[])

    def test_known_front_drive_and_gearbox_resolve_only_matching_type(self):
        rows=[vehicle(1,'2.0 TDCi',**{'-4':'T7CI','5':110,'6':1997,'-5':'MPS6'}),vehicle(2,'2.0 TDCi 4x4',**{'-4':'T7CI','5':110,'6':1997,'-5':'MMT6'})]
        self.assertEqual(_decoded_drivetrain('LHD FWD'),'4x2')
        chosen=_select_vehicle_type(rows,'S-MAX','T7CI','4x2',2015,110,displacement_cc=1997,gearbox='MPS6 Automatic')
        self.assertEqual(chosen['typeIdField'],1)

    def test_scanning_generations_stays_in_the_vin_declared_body(self):
        rows=[dict(rangeIdField=i,rangeNameField=n) for i,n in enumerate(['PASSAT B7','PASSAT B7 Variant','PASSAT B8','PASSAT B8 Variant'])]
        found=_vin_body_models(rows,'PASSAT Variant (old chassis)')
        self.assertEqual({r['rangeNameField'] for r in found},{'PASSAT B7 Variant','PASSAT B8 Variant'})

    def test_single_native_type_cannot_override_contradictory_facts(self):
        row=vehicle(1,'2.0',**{'-4':'ABCD','5':110,'6':1997,'3':'201001','4':'201412'})
        for kwargs in (dict(year=2016),dict(power_kw=150),dict(displacement_cc=1598)):
            facts=dict(lx_name='',engine='ABCD',drivetrain='',year=2013,power_kw=110,displacement_cc=1997);facts.update(kwargs)
            self.assertIsNone(_select_vehicle_type([row],**facts))

    def test_unknown_decoder_aggregate_id_does_not_replace_a_native_vin_engine_code(self):
        row=vehicle(1,'320 d Mild-Hybrid',**{'-4':'B47 D20 B','5':140,'6':1995,'3':'202003'})
        self.assertIsNotNone(_select_vehicle_type([row],'320d','XD5O','',2021,140,displacement_cc=1995))
        self.assertIsNone(_select_vehicle_type([row],'320d','XD5O','',2019,140,displacement_cc=1995))

    def test_internal_decoder_id_cannot_veto_a_native_matching_dsm_engine_set(self):
        rows=[vehicle(1,'320 d xDrive',**{'-4':'B47 D20 B','5':140,'6':1995,'3':'201801'}),vehicle(2,'318 d',**{'-4':'OTHER','5':110,'6':1995,'3':'201801'})]
        value=_select_vehicle_type(rows,'320dX','XD5O','4x4',2019,140,displacement_cc=1995,engine_candidates='B47D20A/B47D20B')
        self.assertEqual(value['typeIdField'],1)

    def test_native_gearbox_selects_qualified_norm_not_largest_time(self):
        options=[dict(qualifiers='Standard',technical_hours=14.5),dict(qualifiers='cu cutie de viteze automată',technical_hours=15.42)]
        self.assertIsNone(select_variant(options)[0])
        self.assertEqual(select_variant(options,dict(gearbox='Automatic'))[0]['technical_hours'],15.42)
        self.assertIsNone(select_variant(options,dict(gearbox='unknown'))[0])
        options[1]['qualifiers']='cu cutie de viteze automată și aer condiționat'
        self.assertIsNone(select_variant(options,dict(gearbox='Automatic'))[0])

    def test_native_read_allowlist_excludes_reset_and_commercial_writes(self):
        for endpoint in ('get-lcar-subcat','get-lcar-image'):
            self.assertTrue(allowed('POST','https://www3.eoriginal.ro/car/'+endpoint))
        for endpoint in ('get-lcar-reset','save','order','add-cart'):
            self.assertFalse(allowed('POST','https://www3.eoriginal.ro/car/'+endpoint))

class OriginalCategoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_original_category_keeps_distinct_fluid_unit_scopes(self):
        from unittest.mock import patch
        import autototal_request_worker as auto
        responses=[dict(groups=[dict(units=[dict(name='Engine oils',details=[dict(oem='ENGINE-OIL',name='Engine oil')])])]),
            dict(groups=[dict(units=[dict(name='Transmission oils',details=[dict(oem='GEAR-OIL',name='Transmission oil')])])])]
        targets=[dict(requested_item='ulei motor',group_id=1,full_category_id='1',terms=('engine oil',)),
            dict(requested_item='ulei cutie viteze',group_id=1,full_category_id='1',terms=('transmission oil',))]
        with patch('quote_test_oe_catalogue.full_group',AsyncMock(side_effect=responses)) as read:
            rows=await auto._discover_oe_vin_candidates(None,dict(lx_catalog={'one':dict(catalog='1',ssd='native-context')}),
                'SYNTHETIC','ulei motor si ulei cutie',100,targets=targets,reference_only=True)
        self.assertEqual(read.await_count,2)
        self.assertEqual({r['manufacturer_ref'] for r in rows},{'ENGINE-OIL','GEAR-OIL'})

    async def test_engine_oil_after_many_unrelated_units_is_read_within_budget(self):
        units=[dict(unitid=str(i),name='Workshop paper wipe') for i in range(100)]
        units+=[dict(unitid='genuine-oils',name='Engine oils'),dict(unitid='other-market',name='BMW Engine Oil Japan')]
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(side_effect=[
            json.dumps(units),json.dumps(dict(repere=[dict(oem='SOURCE-OIL',name='Engine oil')]))]))
        result=await full_group(native,None,dict(s_id='context'),dict(full_category_id='1',requested_item='ulei motor'),100)
        self.assertEqual(native._evaluate.await_count,2)
        self.assertIn('genuine-oils',native._evaluate.await_args.args[2])
        self.assertEqual(result['read_diagnostics']['available_units'],102)
        self.assertEqual(result['read_diagnostics']['eligible_units'],1)
        self.assertFalse(result['read_diagnostics']['truncated'])
        self.assertEqual(result['read_diagnostics']['unit_scope']['unconfirmed_market_units'],1)

    async def test_no_matching_native_unit_does_not_read_unrelated_parts(self):
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(return_value=json.dumps([
            dict(unitid='glass',name='Window washer fluid')])))
        result=await full_group(native,None,dict(s_id='context'),dict(full_category_id='1',requested_item='ulei motor'),100)
        self.assertEqual(native._evaluate.await_count,1)
        self.assertTrue(result['read_diagnostics']['scope_unconfirmed'])

    async def test_auxiliary_parent_does_not_expand_to_glass_and_care_child_categories(self):
        from quote_test_oe_catalogue import full_targets
        tree=dict(categs=[dict(name='Auxiliary materials, fluids/ColorSystem',categoryid='1',childs=[
            dict(name='Bodywork / Glass repair',categoryid='2'),dict(name='Care products',categoryid='3')])])
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(return_value=json.dumps(tree)))
        rows=await full_targets(native,None,dict(lx_catalog={'one':dict(catalog='1',ssd='context')}),'SYNTHETIC',
            [dict(requested_item='ulei motor')],{'engine_oil'})
        self.assertEqual([r['full_category_id'] for r in rows],['1'])

    async def test_missing_rear_pads_use_only_scoped_english_original_categories(self):
        from quote_test_oe_catalogue import full_targets
        tree=dict(categs=[dict(name='Brakes',childs=[dict(name='Front brake / brake disc',categoryid='1'),
            dict(name='Rear brake / brake pad / wear sensor',categoryid='2')])])
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(return_value=json.dumps(tree)))
        query='placute fata spate';plan=scoped_plan(query,[])
        rows=await full_targets(native,None,dict(lx_catalog={'one':dict(catalog='1',ssd='context')}),
            'SYNTHETIC',plan,{'brake_pads_rear'})
        self.assertEqual([r['full_category_id'] for r in rows],['2'])
        self.assertTrue(rows[0]['rear']);self.assertTrue(rows[0]['require_position_context'])

    async def test_vin_model_types_use_the_verified_native_vin_contract(self):
        from unittest.mock import patch
        import autototal_request_worker as auto
        rows=[vehicle(8,'2.0 TDI',**{'-4':'CODE','5':110})]
        source=dict(link='https://www3.eoriginal.ro/auto/vin/SYNTHETIC',td_catalog=dict(brands=[dict(makeIdField=12)],models=[dict(rangeIdField=34,rangeNameField='Native model')]))
        with patch.object(auto,'_evaluate',AsyncMock(return_value=json.dumps(rows))) as read:
            value=await auto._standard_vin_types(None,source,'Native model',expected_vin='TEST0000000000001')
        self.assertEqual(value,rows)
        expression=read.await_args.args[2]
        self.assertIn('/search/searchVin',expression);self.assertIn('"model": 34',expression);self.assertNotIn('/car/getTypes',expression)

    async def test_native_image_parts_keep_source_match_without_inventing_applicability(self):
        parts=[dict(oem='OE-1',name='BRAT INF',match=0,attributes=None),dict(oem='OE-2',name='BRAT INF',match=1,attributes=[])]
        auto=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(side_effect=[json.dumps([dict(unitid='UNIT',name='Tren față')]),json.dumps(dict(repere=parts,coord=[]))]))
        value=await full_group(auto,None,dict(s_id='PRIVATE_CONTEXT',t_id='0'),dict(full_category_id='12',native_category_path='Tren față'),100)
        self.assertEqual(value['groups'][0]['units'][0]['details'],parts)
        self.assertEqual(auto._evaluate.await_count,2)
        self.assertIn('get-lcar-subcat',auto._evaluate.await_args_list[0].args[2])
        self.assertIn('get-lcar-image',auto._evaluate.await_args_list[1].args[2])
