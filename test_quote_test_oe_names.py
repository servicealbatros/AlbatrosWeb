import unittest,json
from unittest.mock import patch,AsyncMock
from quote_test_oe_names import contextual_match
import autototal_request_worker as auto

class NameTests(unittest.TestCase):
    def test_generic_filter_element_requires_a_transmission_context(self):
        target=dict(requested_item='filtru cutie viteze',terms=('oil filter',))
        self.assertTrue(contextual_match(target,'cartus de filtru','Cutie vit. ambreiaj dublu',{}))
        self.assertFalse(contextual_match(target,'cartus de filtru','Motor / admisie',{}))
        self.assertFalse(contextual_match(target,'carcasa filtru','Cutie viteze',{}))

    def test_chain_and_sprockets_require_timing_context_not_accessory_drive(self):
        target=dict(requested_item='kit distribuție pe lanț',terms=('timing chain',))
        for name in ('Chain','Sprocket','Camshaft sprocket'):
            self.assertTrue(contextual_match(target,name,'Valve train / timing chain top',{}))
            self.assertFalse(contextual_match(target,name,'Transfer case / auxiliary pump',{}))
        self.assertFalse(contextual_match(target,'Bolt','Valve train / timing chain',{}))

    def test_line_wrapped_toothed_belt_name_is_a_component_not_a_cover(self):
        target=dict(requested_item='kit distribuție pe curea',terms=('curea dintata',))
        self.assertTrue(contextual_match(target,'Set reparatii pt cureaua din- tata cu rola de intindere','Motor',{}))

    def test_antiroll_bar_is_not_promoted_without_native_replacement_role(self):
        target=dict(requested_item='bieletă bară stabilizatoare',terms=('stabilizer link',))
        self.assertFalse(contextual_match(target,'BARA ANTIRULIU','Tren față',{}))
        self.assertTrue(contextual_match(target,'BARA ANTIRULIU','Tren față',dict(attributes=[dict(key='replacement',value='SOURCE-NEW *BIELETA')])))
        self.assertFalse(contextual_match(target,'BARA ANTIRULIU','Interior',dict(attributes=[dict(key='replacement',value='SOURCE-NEW *BIELETA')])) )

class ReaderNames(unittest.IsolatedAsyncioTestCase):
    async def test_native_scope_and_primary_component_exclusions_survive_contextual_matching(self):
        source=dict(groups=[dict(name='Cutie viteze',units=[dict(name='Cutie ambreiaj dublu',details=[
            dict(oem='SOURCE-ELEMENT',name='cartus de filtru'),dict(oem='SOURCE-HOUSING',name='carcasa filtru')])])])
        target=dict(requested_item='filtru cutie viteze',group_id=1,terms=('oil filter',),exclude=('carcasa',))
        with patch.object(auto,'_evaluate',AsyncMock(return_value=json.dumps(source))):
            rows=await auto._discover_oe_vin_candidates(None,dict(lx_catalog={'one':dict(catalog='1',ssd='native-context')}),
                'SYNTHETIC','filtru cutie',targets=[target],reference_only=True)
        self.assertEqual([r['manufacturer_ref'] for r in rows],['SOURCE-ELEMENT'])
        self.assertFalse(rows[0]['vin_exact'])
