"""Read-driver isolation and partial-result checks with synthetic catalogue data."""
import unittest
from unittest.mock import AsyncMock,MagicMock,patch
from types import SimpleNamespace
from quote_test_parts import read_parts

class Connection:
    async def __aenter__(self):return self
    async def __aexit__(self,*args):return False

class PartsTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_scope_filters_legacy_oe_targets_and_retains_independent_coverage(self):
        auto=SimpleNamespace(websockets=SimpleNamespace(connect=lambda *a,**k:Connection()),
            _autototal_target=lambda:dict(webSocketDebuggerUrl='ws://synthetic'),
            _evaluate=AsyncMock(),_standard_categories=AsyncMock(return_value={}),
            _independent_plan=lambda q:[dict(requested_item=n,search=n,kind='FILTER') for n in ('filtru ulei','filtru aer')],
            _discover_oe_vin_candidates=AsyncMock(return_value=[dict(requested_item='filtru aer'),dict(requested_item='filtru ulei')]),
            _search_oe_code_options=AsyncMock(return_value=[dict(requested_item='filtru ulei',manufacturer_ref='001',brand='SYNTHETIC')]),
            _discover_standard_product=AsyncMock(return_value=[]),_plain=lambda s:s)
        capture=AsyncMock();diagnostic=MagicMock()
        with patch('quote_test_parts.asyncio.sleep',new=AsyncMock()):
            value=await read_parts(auto,dict(vehicle=dict(autototal_type_id='1'),_vin_context=dict(link='https://www3.eoriginal.ro/auto/vin/SYNTHETIC')), 'SYNTHETIC','filtru ulei',capture,diagnostic)
        self.assertEqual(auto._search_oe_code_options.await_count,1)
        self.assertEqual(value['products'][0]['manufacturer_ref'],'001')
        self.assertFalse(value['scope']['automatic_offer_ready'])
        self.assertFalse(value['history_reuse'])

    async def test_untrusted_supplier_page_is_never_navigated(self):
        auto=SimpleNamespace(_independent_plan=MagicMock())
        result=await read_parts(auto,dict(vehicle=dict(url='https://other.invalid')), 'SYNTHETIC','ulei',AsyncMock(),MagicMock())
        self.assertEqual(result['status'],'identity_unconfirmed')
        auto._independent_plan.assert_not_called()
