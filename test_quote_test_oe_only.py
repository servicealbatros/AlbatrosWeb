"""OE-only policy is frozen and cannot fall back to aftermarket selection."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock,MagicMock

import quote_test_lab as lab
from quote_test_parts import read_parts,oe_only_product
from quote_test_planner import propose_parts
from quote_test_worker import part_candidates
from test_quote_test_lab import fixture,robot
from test_quote_test_parts import Connection


class PolicyTests(unittest.TestCase):
    def test_existing_mixed_hashes_are_preserved_and_oe_mode_is_frozen(self):
        value=lab.validate_case(fixture())
        mixed=lab.blind_input(dict(id='synthetic',data=value))
        self.assertNotIn('parts_policy',mixed)
        value['parts_policy']='oe_only'
        frozen=lab.blind_input(dict(id='synthetic',data=lab.validate_case(value)))
        self.assertEqual(frozen.pop('parts_policy'),'oe_only')
        self.assertEqual(frozen,mixed)
        self.assertNotIn('references',frozen)
        self.assertNotIn('001-A',json.dumps(frozen))
        for invalid in ('aftermarket',None,{},False):
            value['parts_policy']=invalid
            with self.assertRaises(ValueError):lab.validate_case(value)

    def test_oe_candidates_require_positive_native_evidence_and_never_default_quantity(self):
        row=dict(manufacturer_ref='00-X',oe_code='00-X',brand='AFTERMARKET',vin_exact=True,match=1,
                 quantity=2,allowed_brands=['AFTERMARKET'],catalog_notes=['equipment code requires confirmation'])
        value=oe_only_product(row)
        self.assertEqual(value['brand'],'OE')
        self.assertIsNone(value['quantity']);self.assertIsNone(value['unit'])
        self.assertNotIn('allowed_brands',value)
        self.assertTrue(value['requires_human_review'])
        self.assertIsNone(oe_only_product(dict(row,match=0)))
        self.assertIsNone(oe_only_product(dict(row,vin_exact=False)))

    def test_all_oe_alternatives_survive_without_brand_or_lexical_selection(self):
        base=dict(requested_item='filtru ulei',brand='OE',vin_exact=True,match=1)
        candidates=part_candidates([oe_only_product(dict(base,manufacturer_ref=c)) for c in ('OE-Z','OE-A')])
        candidates.append(dict(part_code='AFTERMARKET-CODE',brand='BRAND',requested_item='filtru ulei'))
        proposed=propose_parts(candidates,'filtru ulei',parts_policy='oe_only')
        self.assertEqual([p['code'] for p in proposed],['OE-Z','OE-A'])
        self.assertTrue(all(p['oe_selection_status']=='source_alternatives_require_selection' for p in proposed))
        self.assertTrue(all(p['manufacturer']=='OE' and p['quantity'] is None for p in proposed))

    def test_oe_mode_does_not_count_aftermarket_brand_differences(self):
        value=lab.validate_case(fixture());value['parts_policy']='oe_only'
        result=robot();result['parts_policy']='oe_only'
        comparison=lab.comparison(value,result)
        self.assertEqual(comparison['parts'],[])
        self.assertEqual(comparison['parts_comparison'],'oe_code_quantity_unit_no_aftermarket_brand_score')
        self.assertEqual(comparison['hours']['robot'],'1.5')
        self.assertFalse(comparison['fully_comparable'])


class ReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_diagrams_are_read_and_unsolicited_items_stay_excluded(self):
        rows=[dict(requested_item='filtru ulei',manufacturer_ref='OE-1',oe_code='OE-1',vin_exact=True,match=1,
                   allowed_brands=['AFTERMARKET']),
              dict(requested_item='filtru ulei',manufacturer_ref='UNKNOWN',vin_exact=True,match=0),
              dict(requested_item='filtru aer',manufacturer_ref='UNREQUESTED',vin_exact=True,match=1)]
        auto=SimpleNamespace(websockets=SimpleNamespace(connect=lambda *a,**k:Connection()),
            _autototal_target=lambda:dict(webSocketDebuggerUrl='ws://synthetic'),
            _independent_plan=lambda q:[dict(requested_item='filtru ulei',search='filtru ulei',kind='FILTER')],
            _discover_oe_vin_candidates=AsyncMock(return_value=deepcopy(rows)),
            _search_oe_code_options=AsyncMock(side_effect=AssertionError('No aftermarket price searches')),
            _discover_standard_product=AsyncMock(side_effect=AssertionError('No standard catalogue fallback')),
            _discover_engine_oil=AsyncMock(side_effect=AssertionError('No oil brand searches')),
            _standard_categories=AsyncMock(side_effect=AssertionError('No aftermarket categories')),
            _plain=lambda s:s)
        identity=dict(vehicle=dict(autototal_type_id='1'),_vin_context=dict(link='https://www3.eoriginal.ro/auto/vin/SYNTHETIC'))
        result=await read_parts(auto,identity,'SYNTHETIC','filtru ulei',AsyncMock(),MagicMock(),parts_policy='oe_only')
        self.assertEqual([p['manufacturer_ref'] for p in result['products']],['OE-1'])
        self.assertEqual(result['parts_policy'],'oe_only')
        for name in ('_search_oe_code_options','_discover_standard_product','_discover_engine_oil','_standard_categories'):
            getattr(auto,name).assert_not_awaited()
        self.assertNotIn('AFTERMARKET',json.dumps(result))
        self.assertNotIn('UNREQUESTED',json.dumps(result))

    async def test_vin_oe_read_does_not_require_a_tecdoc_type(self):
        auto=SimpleNamespace(websockets=SimpleNamespace(connect=lambda *a,**k:Connection()),
            _autototal_target=lambda:dict(webSocketDebuggerUrl='ws://synthetic'),
            _independent_plan=lambda q:[],_discover_oe_vin_candidates=AsyncMock(return_value=[]))
        result=await read_parts(auto,dict(vehicle={},_vin_context=dict(link='https://www3.eoriginal.ro/auto/vin/SYNTHETIC')),
                                'SYNTHETIC','diagnoza',AsyncMock(),MagicMock(),parts_policy='oe_only')
        auto._discover_oe_vin_candidates.assert_awaited_once()
        self.assertEqual(result['status'],'no_parts_returned')
