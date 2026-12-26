import unittest
from copy import deepcopy
from quote_test_quantities import native_amount,confirmed_parts
from quote_test_parts import oe_only_product
from quote_test_planner import propose_parts
from quote_test_worker import part_candidates


class Quantities(unittest.TestCase):
    def test_explicit_native_decimal_and_unit_are_preserved_end_to_end(self):
        row=dict(manufacturer_ref='OE-12345',requested_item='filtru ulei',source_catalogue_reference=True,
            catalogue_context_bound=True,component_name_verified=True,native_applicability='NOT_EXPOSED',
            source_quantity_raw='1 piece')
        p=oe_only_product(row);self.assertEqual((p['quantity'],p['unit']),('1','piece'))
        self.assertTrue(p['quantity_confirmed']);self.assertTrue(p['requires_human_review'])
        result=propose_parts(part_candidates([p]),'filtru ulei',parts_policy='oe_only')[0]
        self.assertEqual((result['quantity'],result['unit']),('1','piece'))
        self.assertTrue(result['application_review_required'])
        self.assertEqual(native_amount('1,5 l')['quantity'],'1.5')
        self.assertEqual(native_amount('1 Kit')['unit'],'kit')

    def test_bare_assembly_counts_ranges_and_defaults_never_become_confirmed(self):
        for value in (None,1,True,'','1','as required','1-2 piece','1/2 piece','0 piece','1 box'):
            self.assertIsNone(native_amount(value),value)
        self.assertIsNone(oe_only_product(dict(manufacturer_ref='OE-12345',vin_exact=True,match=1,quantity=2))['quantity'])

    def test_only_unique_applicable_amount_can_be_promoted(self):
        p=dict(requested_item='filtru ulei',part_code='OE-12345',brand='OE',native_applicability='FULLY',
            vin_exact_oe_cross_reference=True,native_filter_pending=[],quantity='1',unit='piece',
            quantity_confirmed=True,unit_confirmed=True)
        p.update(quantity_scope='repair_operation',repair_quantity_verified=True)
        self.assertEqual(len(confirmed_parts([p],vehicle_verified=True)['parts']),1)
        for field,value in [('native_applicability','NOT_EXPOSED'),('native_filter_pending',['unit']),
                            ('quantity_confirmed',False),('catalog_notes',['only with special equipment']),('component_only',True)]:
            self.assertFalse(confirmed_parts([dict(p,**{field:value})],vehicle_verified=True)['parts'])
        self.assertFalse(confirmed_parts([p],vehicle_verified=False)['parts'])
        self.assertFalse(confirmed_parts([dict(p,quantity_scope='native_catalogue_assembly')],vehicle_verified=True)['parts'])
        self.assertFalse(confirmed_parts([p,dict(p,part_code='OTHER')],vehicle_verified=True)['parts'])

