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
    def test_timing_can_be_resolved_independently_only_from_one_positive_oe_family(self):
        chain=dict(requested_item='kit distribuție pe lanț',vin_exact=True,match=1)
        belt=dict(requested_item='kit distribuție pe curea',vin_exact=True,match=0)
        self.assertEqual(positive_timing_family([chain,belt]),'chain')
        belt['match']=1
        self.assertIsNone(positive_timing_family([chain,belt]))
        self.assertIsNone(positive_timing_family([dict(chain,match=0)]))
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
        for kwargs in (dict(year=2016),dict(power_kw=150),dict(displacement_cc=1598),dict(engine='XYZW')):
            facts=dict(lx_name='',engine='ABCD',drivetrain='',year=2013,power_kw=110,displacement_cc=1997);facts.update(kwargs)
            self.assertIsNone(_select_vehicle_type([row],**facts))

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
    async def test_native_image_parts_keep_source_match_without_inventing_applicability(self):
        parts=[dict(oem='OE-1',name='BRAT INF',match=0,attributes=None),dict(oem='OE-2',name='BRAT INF',match=1,attributes=[])]
        auto=SimpleNamespace(_post_helper_js=lambda:'nativePost',_evaluate=AsyncMock(side_effect=[json.dumps([dict(unitid='UNIT',name='Tren față')]),json.dumps(dict(repere=parts,coord=[]))]))
        value=await full_group(auto,None,dict(s_id='PRIVATE_CONTEXT',t_id='0'),dict(full_category_id='12',native_category_path='Tren față'),100)
        self.assertEqual(value['groups'][0]['units'][0]['details'],parts)
        self.assertEqual(auto._evaluate.await_count,2)
        self.assertIn('get-lcar-subcat',auto._evaluate.await_args_list[0].args[2])
        self.assertIn('get-lcar-image',auto._evaluate.await_args_list[1].args[2])
