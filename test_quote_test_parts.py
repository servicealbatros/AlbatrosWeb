"""Read-driver isolation and partial-result checks with synthetic catalogue data."""
import unittest
from unittest.mock import AsyncMock,MagicMock,patch
from types import SimpleNamespace
from quote_test_parts import read_parts,oe_identification

class Connection:
    async def __aenter__(self):return self
    async def __aexit__(self,*args):return False

class PartsTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_metadata_access_barrier_stops_later_parts_queries(self):
        import autototal_request_worker as auto
        failure=dict(category_id='native',error='metadata_read_failed',failure_category='read_forbidden_or_throttled',exception_type='RuntimeError')
        identity=dict(vehicle=dict(autototal_type_id='1'),_vin_context=dict(link='https://www3.eoriginal.ro/auto/vin/SYNTHETIC'),
            _component_manifest=[dict(intent='oil_filter',variant_confirmed=True,categories=[])])
        with patch.object(auto,'_autototal_target',return_value=dict(webSocketDebuggerUrl='offline')),\
             patch.object(auto.websockets,'connect',return_value=Connection()),\
             patch.object(auto,'_evaluate',AsyncMock(return_value=True)),\
             patch.object(auto,'_discover_oe_vin_candidates',AsyncMock()) as diagrams,\
             patch('quote_test_parts.asyncio.sleep',new_callable=AsyncMock),\
             patch('quote_test_oe_demand.resolve_labels',AsyncMock(return_value=({},dict(status='partial',reads=[failure])))):
            result=await read_parts(auto,identity,'SYNTHETIC','filtru ulei',AsyncMock(),MagicMock(),parts_policy='oe_only')
        diagrams.assert_not_awaited()
        self.assertEqual(result['read_failures'][0]['category'],'read_forbidden_or_throttled')

    async def test_native_articles_beyond_visible_ui_cards_are_identified(self):
        import json
        import autototal_request_worker as auto
        item=dict(requested_item='filtru ulei',search='filtru ulei',kind=r'FILTRU\s+ULEI',identification_only=True,
                  native_articles=[dict(code='HIDDEN',brand='MANNFILTER',name='FILTRU, ULEI',source_type_id='1',source_generic_article_id='7')])
        catalog=dict(categs=[dict(i='filters',c=[dict(i='oil',t='Filtru ulei')])])
        cards=[dict(title='BOSCH VISIBLE | FILTRU ULEI',text='FILTRU ULEI',url='https://www3.eoriginal.ro/')]
        with patch.object(auto,'_evaluate',new=AsyncMock(return_value=json.dumps({'7':'Filtru ulei'}))),patch.object(auto,'_wait_value',new=AsyncMock(return_value=json.dumps(cards))),patch.object(auto.asyncio,'sleep',new=AsyncMock()):
            result=await auto._discover_standard_product(None,item,'1',catalog,'https://www3.eoriginal.ro/',1)
        self.assertEqual({r['manufacturer_ref'] for r in result},{'VISIBLE','HIDDEN'})
    async def test_later_price_updates_the_same_oe_identity_without_duplicating_it(self):
        candidate=dict(requested_item='filtru ulei',manufacturer_ref='00-X',oe_code='00-X',brand='OE',vin_exact=True,match=1)
        priced=dict(requested_item='filtru ulei',manufacturer_ref='00-X',brand='OE',price_ron=123)
        auto=SimpleNamespace(websockets=SimpleNamespace(connect=lambda *a,**k:Connection()),
            _autototal_target=lambda:dict(webSocketDebuggerUrl='ws://synthetic'),
            _evaluate=AsyncMock(),_independent_plan=lambda q:[dict(requested_item='filtru ulei',search='filtru ulei',kind='FILTER')],
            _discover_oe_vin_candidates=AsyncMock(return_value=[candidate]),
            _search_oe_code_options=AsyncMock(return_value=[priced]),_plain=lambda s:s)
        result=await read_parts(auto,dict(vehicle={},_vin_context=dict(link='https://www3.eoriginal.ro/auto/vin/SYNTHETIC')),'TEST','filtru ulei',AsyncMock(),MagicMock())
        self.assertEqual(len(result['products']),1)
        self.assertEqual(result['products'][0]['price_ron'],123)

    def test_native_oe_identity_survives_missing_price_without_promoting_unknown_matches(self):
        row=dict(manufacturer_ref='00-X',oe_code='00-X',vin_exact=True,match=1,quantity=4,quantity_source='VIN/OE diagram amount')
        value=oe_identification(row)
        self.assertEqual(value['manufacturer_ref'],'00-X')
        self.assertIsNone(value['price_ron'])
        self.assertTrue(value['requires_human_review'])
        self.assertFalse(value['quantity_confirmed'])
        self.assertIsNone(oe_identification(dict(row,match=0)))
        self.assertIsNone(oe_identification(dict(row,vin_exact=False)))
    async def test_unpriced_native_article_is_retained_for_identification_only(self):
        import json
        import autototal_request_worker as auto
        item=dict(requested_item='filtru ulei',search='filtru ulei',kind=r'FILTRU\s+ULEI',identification_only=True,
                  native_articles=[dict(code='00-X',brand='MANN-FILTER')])
        catalog=dict(categs=[dict(i='filters',c=[dict(i='oil',t='Filtru ulei')])])
        cards=[dict(title='MANN-FILTER 00-X | FILTRU ULEI',text='Fără preț',url='https://www3.eoriginal.ro/')]
        with patch.object(auto,'_evaluate',new=AsyncMock(return_value=json.dumps({'7':'Filtru ulei'}))),patch.object(auto,'_wait_value',new=AsyncMock(return_value=json.dumps(cards))),patch.object(auto.asyncio,'sleep',new=AsyncMock()):
            result=await auto._discover_standard_product(None,item,'1',catalog,'https://www3.eoriginal.ro/',1)
            self.assertEqual(result[0]['manufacturer_ref'],'00-X')
            self.assertIsNone(result[0]['price_ron'])
            item['identification_only']=False
            self.assertEqual(await auto._discover_standard_product(None,item,'1',catalog,'https://www3.eoriginal.ro/',1),[])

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
