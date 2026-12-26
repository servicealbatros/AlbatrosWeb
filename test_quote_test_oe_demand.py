import json,unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from quote_test_oe_demand import associated_plan,confirmed_categories,resolve_labels
from quote_test_scope import allowed_part
from quote_test_oe_catalogue import select_targets,full_group
import autototal_request_worker as auto

def manifest(confirmed=True,criterion=0):
    return [dict(intent='engine_oil',operation_reference='NATIVE-WORK',work_id=12,variant_confirmed=confirmed,
        categories=[dict(generic_article_id=135,criterion_id=criterion,criterion_value='',
            source='/car/repair/getProd',work_id=12,type_id='1')])]

class Demands(unittest.TestCase):
    def test_same_sensor_category_keeps_distinct_front_and_rear_work_demands(self):
        works=[]
        for i,axle in enumerate(['front','rear'],1):
            work=manifest()[0];work.update(intent='brake_pads_'+axle,work_id=i,operation_reference='WORK-'+str(i))
            works.append(work)
        rows,_=associated_plan(works,{135:'Contact avertizare, uzura placute frana'},[])
        self.assertEqual(len(rows),2)
        tree=dict(categs=[dict(name='Sistem franare',link=0,childs=[dict(name='Placute frana',link=1,quickgroupid=1)])])
        targets,_=select_targets('placute fata spate',rows,tree,[])
        self.assertEqual({(r['front'],r['rear']) for r in targets},{(True,False),(False,True)})

    def test_only_confirmed_native_work_demands_can_expand_scope(self):
        labels={135:'Inel etansare, surub drena ulei'}
        self.assertEqual(associated_plan(manifest(False),labels,[])[0],[])
        rows,pending=associated_plan(manifest(),labels,[])
        self.assertEqual(len(rows),1);self.assertEqual(pending,[])
        self.assertNotIn('orderable_part_number',rows[0])
        self.assertTrue(allowed_part(rows[0]['requested_item'],'schimb ulei motor',rows))
        self.assertFalse(allowed_part(rows[0]['requested_item'],'diagnoza',[]))
        forged=[dict(rows[0],source_component_demand=dict(source='invoice',variant_confirmed=True))]
        self.assertFalse(allowed_part(rows[0]['requested_item'],'diagnoza',forged))

    def test_source_criteria_are_not_erased_to_force_a_part_selection(self):
        rows,pending=associated_plan(manifest(criterion=100),{135:'Inel etansare, surub drena ulei'},[])
        self.assertEqual(rows,[]);self.assertEqual(pending[0]['reason'],'source_criterion_unconfirmed')

    def test_native_generic_number_is_not_a_valid_oe_request_by_itself(self):
        self.assertEqual(associated_plan(manifest(),{},[])[0],[])
        self.assertEqual(associated_plan(manifest(),{135:'Categorie necunoscuta'},[])[0],[])

    def test_source_backed_seal_targets_stay_in_engine_oil_compartment(self):
        rows,_=associated_plan(manifest(),{135:'Inel etansare, surub drena ulei'},[])
        tree=dict(categs=[dict(name='Motor',link=0,childs=[dict(name='Ungere',link=0,childs=[dict(name='Surub de golire ulei',link=1,quickgroupid=1)])]),
            dict(name='Cutie de viteze',link=0,childs=[dict(name='Surub de golire ulei',link=1,quickgroupid=2)])])
        targets,_=select_targets('schimb ulei motor',rows,tree,[])
        self.assertEqual([r['group_id'] for r in targets],[1])
        self.assertEqual(targets[0]['source_component_demand']['generic_article_id'],135)

class Reads(unittest.IsolatedAsyncioTestCase):
    async def test_source_forbidden_stops_quick_diagram_reads_in_the_lab(self):
        reads=[]
        targets=[dict(requested_item='filtru ulei',group_id=i,terms=('oil filter',)) for i in [1,2]]
        with patch.object(auto,'_evaluate',AsyncMock(side_effect=RuntimeError('HTTP status 403'))) as request:
            found=await auto._discover_oe_vin_candidates(None,dict(lx_catalog={'one':dict(catalog='1',ssd='native-context')}),
                'SYNTHETIC','filtru ulei',100,targets=targets,reference_only=True,read_diagnostics=reads)
        self.assertEqual(found,[])
        self.assertEqual(request.await_count,1)
        self.assertEqual(reads[0]['category'],'read_forbidden_or_throttled')

    async def test_source_forbidden_stops_original_diagrams_and_keeps_previous_units(self):
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(side_effect=[
            json.dumps([dict(unitid='a'),dict(unitid='b'),dict(unitid='c')]),
            json.dumps(dict(repere=[dict(oem='OE-A')])),RuntimeError('HTTP status 403')]))
        with patch('quote_test_oe_catalogue.asyncio.sleep',new_callable=AsyncMock):
            result=await full_group(native,None,dict(s_id='context'),dict(full_category_id='1'),100)
        self.assertEqual(native._evaluate.await_count,3)
        self.assertEqual(result['groups'][0]['units'][0]['details'][0]['oem'],'OE-A')
        self.assertEqual(result['read_diagnostics']['failed_units'][0]['category'],'read_forbidden_or_throttled')
        self.assertTrue(result['read_diagnostics']['truncated'])

    async def test_original_filter_lookup_stays_in_engine_compartment(self):
        from quote_test_oe_catalogue import full_targets
        tree=dict(categs=[dict(name='Engine',childs=[dict(name='Lubrication system',categoryid='11')]),
            dict(name='Automatic Transmission',childs=[dict(name='Lubrication system',categoryid='22')]),
            dict(name='Service and scope of repair work',childs=[dict(name='Engine oil / maintenance service',categoryid='33')])])
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(return_value=json.dumps(tree)))
        found=await full_targets(native,None,dict(lx_catalog={'one':dict(catalog='1',ssd='native-context')}),'SYNTHETIC',
            [dict(requested_item='filtru ulei')],{'oil_filter'})
        self.assertEqual({r['full_category_id'] for r in found},{'11','33'})

    async def test_original_fluid_lookup_is_scoped_and_not_a_complete_vehicle_scan(self):
        from quote_test_oe_catalogue import full_targets
        tree=dict(categs=[dict(name='Auxiliary materials, fluids/ColorSystem',categoryid='11'),
            dict(name='Engine housing',categoryid='22'),dict(name='Steering',categoryid='33')])
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(return_value=json.dumps(tree)))
        found=await full_targets(native,None,dict(lx_catalog={'one':dict(catalog='1',ssd='native-context')}),'SYNTHETIC',
            [dict(requested_item='ulei motor')],{'engine_oil'})
        self.assertEqual([r['full_category_id'] for r in found],['11'])
        self.assertNotIn('longlife',found[0]['terms'])

    async def test_access_denial_is_reported_without_repeating_the_metadata_scan(self):
        tree=dict(categs=[dict(t='Motor',c=[dict(i=str(i),t='Garnitura ulei '+str(i)) for i in range(10)])])
        native=SimpleNamespace(_standard_categories=AsyncMock(return_value=tree),_post_helper_js=lambda:'nativePost',
            _evaluate=AsyncMock(side_effect=RuntimeError('HTTP status 403; synthetic secret must not escape')))
        labels,diag=await resolve_labels(native,None,'1',manifest())
        self.assertEqual(native._evaluate.await_count,1)
        self.assertEqual(labels,{})
        self.assertEqual(diag['reads'][0]['failure_category'],'read_forbidden_or_throttled')
        self.assertNotIn('synthetic secret',json.dumps(diag))

    async def test_one_metadata_timeout_keeps_later_successful_native_labels(self):
        tree=dict(categs=[dict(t='Motor',c=[dict(i=str(i),t='Garnitura ulei '+str(i)) for i in range(3)])])
        native=SimpleNamespace(_standard_categories=AsyncMock(return_value=tree),_post_helper_js=lambda:'nativePost',
            _evaluate=AsyncMock(side_effect=[TimeoutError(),json.dumps({'135':'Inel etansare, surub drena ulei'})]))
        with patch('quote_test_oe_demand.asyncio.sleep',new_callable=AsyncMock):
            labels,diag=await resolve_labels(native,None,'1',manifest())
        self.assertEqual(labels[135],'Inel etansare, surub drena ulei')
        self.assertEqual(diag['reads'][0]['failure_category'],'browser_read_timeout')
        self.assertEqual(len(diag['reads']),2)

    async def test_metadata_lookup_is_serial_and_stays_within_the_request_budget(self):
        from quote_test_oe_demand import resolve_labels
        tree=dict(categs=[dict(t='Motor',c=[dict(i=str(i),t='Garnitura ulei '+str(i)) for i in range(80)])])
        native=SimpleNamespace(_standard_categories=AsyncMock(return_value=tree),_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(return_value='[]'))
        with patch('quote_test_oe_demand.asyncio.sleep',new_callable=AsyncMock):
            labels,diag=await resolve_labels(native,None,'1',manifest())
        self.assertEqual(native._evaluate.await_count,32)
        self.assertEqual(labels,{})
        self.assertEqual(diag['remaining_generic_ids'],[135])
        self.assertEqual(diag['read_limit'],32)

    async def test_native_hyphen_does_not_hide_the_egr_valve(self):
        value=dict(groups=[dict(units=[dict(details=[dict(oem='EGR',name='EGR-valve',match=1),
            dict(oem='COOLER',name='exhaust cooler',match=1),dict(oem='SEAL',name='Gasket, EGR-valve',match=1)])])])
        target=dict(requested_item='supapa recirculare gaze',group_id=1,terms=('egr valve',),exclude=('gasket',))
        with patch.object(auto,'_evaluate',AsyncMock(return_value=json.dumps(value))):
            rows=await auto._discover_oe_vin_candidates(None,dict(lx_catalog={'one':dict(catalog='1',ssd='context')}),
                'SYNTHETIC','EGR',100,targets=[target])
        self.assertEqual([r['manufacturer_ref'] for r in rows],['EGR'])

    async def test_complete_thermostat_with_sensor_is_not_confused_with_a_separate_sensor(self):
        details=[dict(oem='ASSEMBLY',name='Carcasa - termostat, Conține senzor temperatură lichid de răcire',match=1),
                 dict(oem='SENSOR',name='Senzor temperatura termostat',match=1),
                 dict(oem='GASKET',name='Garnitura - carcasa termostat',match=1)]
        value=dict(groups=[dict(units=[dict(details=details)])])
        target=dict(requested_item='termostat',group_id=1,terms=('termostat',),exclude=('senzor','garnitura'))
        with patch.object(auto,'_evaluate',AsyncMock(return_value=json.dumps(value))):
            rows=await auto._discover_oe_vin_candidates(None,dict(lx_catalog={'one':dict(catalog='1',ssd='context')}),
                'SYNTHETIC','termostat',100,targets=[target])
        self.assertEqual([r['manufacturer_ref'] for r in rows],['ASSEMBLY'])

    async def test_cover_with_gasket_is_kept_but_a_separate_cover_gasket_is_not(self):
        details=[dict(oem='COVER',name='Cylinder head cover with gasket',match=1),
                 dict(oem='GASKET',name='Gasket for cylinder head cover',match=1)]
        target=dict(requested_item='capac chiulasa',group_id=1,terms=('cylinder head cover',),exclude=('gasket',))
        with patch.object(auto,'_evaluate',AsyncMock(return_value=json.dumps(dict(groups=[dict(units=[dict(details=details)])])))):
            rows=await auto._discover_oe_vin_candidates(None,dict(lx_catalog={'one':dict(catalog='1',ssd='context')}),
                'SYNTHETIC','capac chiulasa',100,targets=[target])
        self.assertEqual([r['manufacturer_ref'] for r in rows],['COVER'])

    async def test_native_label_after_the_old_twelfth_leaf_is_resolved_without_articles(self):
        tree=dict(categs=[dict(t='Motor',c=[dict(i=str(i),t='Garnitura ulei '+str(i)) for i in range(20)])])
        async def read(ws,ident,expression,await_promise):
            self.assertNotIn('getArticles',expression);self.assertIn('getSubCategs',expression)
            # A native metadata response exposes a generic label, not a SKU.
            return json.dumps({'135':'Inel etansare, surub drena ulei'} if ident>=9213 else {})
        native=SimpleNamespace(_standard_categories=AsyncMock(return_value=tree),_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(side_effect=read))
        labels,diag=await resolve_labels(native,None,'1',manifest())
        self.assertEqual(labels[135],'Inel etansare, surub drena ulei')
        self.assertEqual(diag['remaining_generic_ids'],[])
        self.assertGreaterEqual(native._evaluate.await_count,4)

    async def test_fourth_original_diagram_is_not_silently_discarded(self):
        units=[dict(unitid=str(i),name='Diagrama') for i in range(4)]
        responses=[json.dumps(units)]+[json.dumps(dict(repere=[dict(oem='OE-'+str(i),match=1)])) for i in range(4)]
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(side_effect=responses))
        result=await full_group(native,None,dict(s_id='context'),dict(full_category_id='1'),100)
        self.assertEqual(len(result['groups'][0]['units']),4)
        self.assertFalse(result['read_diagnostics']['truncated'])

    async def test_bad_image_does_not_discard_successful_ones(self):
        native=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(side_effect=[
            json.dumps([dict(unitid='a'),dict(unitid='b')]),RuntimeError('synthetic'),json.dumps(dict(repere=[dict(oem='OE-B')]))]))
        result=await full_group(native,None,dict(s_id='context'),dict(full_category_id='1'),100)
        self.assertEqual(result['groups'][0]['units'][0]['details'][0]['oem'],'OE-B')
        self.assertEqual(len(result['read_diagnostics']['failed_units']),1)

    async def test_completed_diagram_checkpoint_survives_later_cancellation(self):
        seen=[]
        async def capture(rows):seen[:]=list(rows)
        async def read(ws,ident,expression,await_promise):
            if ident==100:return json.dumps(dict(groups=[dict(units=[dict(details=[dict(oem='OE-A',name='oil filter',match=1)])])]))
            raise __import__('asyncio').CancelledError()
        targets=[dict(requested_item='filtru ulei',group_id=i,terms=('oil filter',)) for i in [1,2]]
        with patch.object(auto,'_evaluate',AsyncMock(side_effect=read)):
            with self.assertRaises(__import__('asyncio').CancelledError):
                await auto._discover_oe_vin_candidates(None,dict(lx_catalog={'one':dict(catalog='1',ssd='context')}),
                    'SYNTHETIC','filtru ulei',100,targets=targets,on_candidates=capture)
        self.assertEqual(seen[0]['manufacturer_ref'],'OE-A')
