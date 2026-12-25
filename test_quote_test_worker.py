"""Infrastructure regression checks; synthetic inputs only."""
import json
from pathlib import Path
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

import quote_test_worker as worker


class WorkerFailureTests(TestCase):
    def test_browser_state_excludes_commercial_cache_and_other_origins(self):
        state=dict(cookies=[dict(domain='.eoriginal.ro',name='session',value='SYNTHETIC_AUTH'),
            dict(domain='.eoriginal.ro',name='basket',value='HISTORICAL_PART'),
            dict(domain='.other.invalid',name='session',value='OTHER_PRIVATE'),
            dict(domain='.noteoriginal.ro',name='session',value='OTHER_PRIVATE')],
            origins=[dict(origin='https://www3.eoriginal.ro',localStorage=[dict(name='last_offer',value='ADVISER_REFERENCE')])])
        value=worker.provider_state(state)
        self.assertEqual(value['origins'],[])
        self.assertEqual(len(value['cookies']),1)
        self.assertNotIn('HISTORICAL_PART',str(value))
        self.assertNotIn('ADVISER_REFERENCE',str(value))
        self.assertNotIn('OTHER_PRIVATE',str(value))

    def test_refused_read_is_not_reported_as_proven_authentication_loss(self):
        self.assertEqual(worker.failure_category('AutoTotal HTTP 403'),'read_forbidden_or_throttled')
        self.assertEqual(worker.failure_category('Request failed with status code 401'),'authentication_required')
        self.assertEqual(worker.failure_category('identifier ABC403XYZ'),'unclassified_catalogue_error')

    def test_identity_reuse_is_limited_to_the_supplier_vin_read_contract(self):
        value=dict(link='https://www3.eoriginal.ro/auto/vin/SYNTHETIC#/graphics',td_catalog={},lx_catalog={})
        self.assertEqual(worker.identity_response(json.dumps(value)),value)
        self.assertIsNone(worker.identity_response(value|{'link':'https://www3.eoriginal.ro/cart/add'}))
        self.assertIsNone(worker.identity_response(value|{'link':'https://other.invalid/auto/vin/SYNTHETIC'}))
        self.assertIsNone(worker.identity_response({'link':value['link']}))

    def test_catalogue_article_reads_are_allowed_but_orders_remain_blocked(self):
        for path in ('/car/get-lcar-groups','/car/getArticles','/search/getArticles','/uleiuri/getArticles','/getPrices','/getEcoPrices','/getLinks','/broadcasting/auth'):
            self.assertTrue(worker.allowed('POST','https://www3.eoriginal.ro'+path,'xhr'))
        for path in ('/cart/add','/order/save','/search/send','/car/delete'):
            self.assertFalse(worker.allowed('POST','https://www3.eoriginal.ro'+path,'xhr'))
        self.assertTrue(worker.allowed('GET','https://www3.eoriginal.ro/maintenance/getAuthenticationVrid','xhr'))
        self.assertFalse(worker.allowed('POST','https://www3.eoriginal.ro/maintenance/getAuthenticationVrid','xhr'))
        for path in ('/devize/mark-deviz/1','/devize-ordered/delete-deviz/1','/car/delete-item/1','/%64evize/mark-deviz/1'):
            self.assertFalse(worker.allowed('GET','https://www3.eoriginal.ro'+path,'document'))

    def test_existing_supplier_code_contract_and_unknown_quantity(self):
        value=worker.part_candidates([dict(manufacturer_ref='SYNTHETIC',brand='BRAND',description='Source description')])[0]
        self.assertEqual(value['part_code'],'SYNTHETIC')
        self.assertEqual(value['name'],'Source description')
        self.assertIsNone(value['quantity']);self.assertIsNone(value['unit'])

    def test_partial_catalogue_is_retained_and_exception_text_is_private(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            (root/'input.json').write_text(json.dumps({'vin':'SYNTHETIC'}))
            async def fail(path):
                (path/'result.json').write_text(json.dumps(dict(stage='technical_catalogue',
                    part_candidates=[dict(part_code='SYNTHETIC-CODE')],technical_hours=None)))
                raise RuntimeError('PRIVATE SESSION VALUE')
            with patch.object(sys,'argv',['worker',str(root)]),patch.dict('os.environ',{'ALBATROS_DATA_DIR':str(root)}),patch.object(worker,'execute',fail):
                self.assertEqual(worker.main(),1)
            raw=(root/'result.json').read_text();result=json.loads(raw)
            self.assertNotIn('PRIVATE SESSION VALUE',raw)
            self.assertEqual(result['part_candidates'][0]['part_code'],'SYNTHETIC-CODE')
            self.assertEqual(result['stage'],'technical_catalogue')
            self.assertEqual(result['exception_type'],'RuntimeError')
            self.assertIsNone(result['technical_hours'])
