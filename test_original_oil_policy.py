import unittest
from unittest.mock import patch

from original_oil_policy import is_original_engine_oil
from autototal_request_worker import _choose_engine_oil_card, _oe_option_allowed


class OriginalOilTests(unittest.TestCase):
    def test_observed_bmw_drain_plug_heading_is_not_rejected(self):
        self.assertTrue(_oe_option_allowed({'requested_item':'bușon baie ulei'}, 'AUTOTOTAL OE 11137535106 | SURUB GOLIRE ULEI - O.E. BMW', 'OE'))
        self.assertFalse(_oe_option_allowed({'requested_item':'bușon baie ulei'}, 'INEL ETANSARE', 'OE'))
        candidate = {'requested_item':'bușon baie ulei', 'vin_exact':True, 'catalog_unit':'Oil pan/oil level indicator'}
        self.assertTrue(_oe_option_allowed(candidate, 'Screw plug', 'OE'))
        self.assertFalse(_oe_option_allowed({**candidate, 'catalog_unit':'Transmission'}, 'Screw plug', 'OE'))
        self.assertFalse(_oe_option_allowed({**candidate, 'vin_exact':False}, 'Screw plug', 'OE'))

    def test_approval_does_not_turn_aftermarket_into_original(self):
        self.assertFalse(is_original_engine_oil({'title': 'CASTROL EDGE BMW LL04', 'brand': 'CASTROL'}, 'BMW 320D'))
        self.assertFalse(is_original_engine_oil({'title': 'MOTUL BMW LL04', 'brand': 'BMW'}, 'BMW 320D'))
        self.assertFalse(is_original_engine_oil({'title': 'BMW 0W30'}, 'FORD FOCUS'))
        self.assertFalse(is_original_engine_oil({'title': 'BMW 0W30'}, ''))
        self.assertTrue(is_original_engine_oil({'title': 'BMW 8321 OIL | ULEI MOTOR'}, 'BMW 320D'))
        self.assertTrue(is_original_engine_oil({'title': 'VW OIL'}, 'SKODA OCTAVIA'))

    def test_oil_must_have_original_brand_approval_viscosity_and_quantity(self):
        requirements = {'oe_brand': 'BMW', 'engine_capacity': {'value': 5.5},
                        'engine_oil_options': [{'classifications': ['BMW LL12-FE'], 'grades': ['0W-30']}]}
        card = {'title': 'BMW OIL EXAMPLE | ULEI MOTOR',
                'text': 'BMW LL12-FE 0W30 Ambalare: 1L Pret vanzare (cu TVA) 100.00'}
        oil = _choose_engine_oil_card([card], requirements)
        self.assertEqual(oil['quantity'], 6)
        self.assertEqual(oil['brand'], 'BMW')
        self.assertIsNone(_choose_engine_oil_card([{**card, 'title': 'MOTUL SPECIFIC BMW LL12-FE'}], requirements))
        self.assertIsNone(_choose_engine_oil_card([{**card, 'text': card['text'].replace('LL12-FE', 'LL04')}], requirements))
        self.assertIsNone(_choose_engine_oil_card([card], {**requirements, 'oe_brand': ''}))
        self.assertIsNone(_choose_engine_oil_card([card], {**requirements, 'engine_capacity': {'value': 0}}))

    def test_stale_aftermarket_selection_blocks_approval_or_sending(self):
        import app
        with patch.object(app, '_request_by_id', return_value={'vehicle': 'BMW 320D'}), patch.object(app, '_load_offer_selections', return_value={'40': {'products': [{'requested_item': 'ulei motor', 'description': 'MOTUL BMW LL04', 'brand': 'MOTUL'}]}}):
            with self.assertRaises(app.HTTPException):
                app._require_original_oil_selection(40)

    def test_oil_grade_and_approval_must_belong_to_same_option(self):
        req={'oe_brand':'BMW','engine_capacity':{'value':5.5},'engine_oil_options':[
            {'classifications':['BMW LL04'],'grades':['5W-30']},
            {'classifications':['BMW LL12-FE'],'grades':['0W-30']}]}
        card={'title':'BMW OIL TEST | ULEI MOTOR','text':'0W30 BMW LL04 Ambalare: 1L Pret vanzare (cu TVA) 100.00'}
        self.assertIsNone(_choose_engine_oil_card([card],req))
        valid=_choose_engine_oil_card([{**card,'text':card['text'].replace('LL04','LL12-FE')}],req)
        self.assertEqual(valid['quantity'],6)
        self.assertEqual(valid['unit'],'ambalaj')
        self.assertEqual(valid['technical_liters'],5.5)
        self.assertNotIn('LL04',valid['oil_specification'])

    def test_native_synthetic_suffix_is_not_part_of_the_sae_filter(self):
        req={'oe_brand':'BMW','engine_capacity':{'value':5},'engine_oil_options':[{'classifications':['BMW LL12-FE'],'grades':['0W-30 Sintetic']}]}
        card={'title':'BMW OIL TEST | ULEI MOTOR','text':'0W30 BMW LL12-FE Ambalare: 1L Pret vanzare (cu TVA) 100.00'}
        oil=_choose_engine_oil_card([card],req)
        self.assertIsNotNone(oil)
        self.assertEqual(oil['quantity'],5)
        self.assertIn('SAE 0W-30',oil['oil_specification'])

    def test_accented_native_sale_price_label_is_read_without_changing_the_sku(self):
        req={'oe_brand':'BMW','engine_capacity':{'value':5},'engine_oil_options':[{'classifications':['BMW LL04'],'grades':['5W-30']}]}
        oil=_choose_engine_oil_card([{'title':'BMW OIL TEST-001 | ULEI MOTOR','text':'5W30 BMW LL04 Ambalare: 1L Preț vânzare (cu TVA) 100.00'}],req)
        self.assertIsNotNone(oil)
        self.assertEqual(oil['manufacturer_ref'],'TEST-001')


if __name__ == '__main__':
    unittest.main()
