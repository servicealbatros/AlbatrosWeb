"""Infrastructure regression checks; synthetic inputs only."""
import json
from pathlib import Path
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

import quote_test_worker as worker


class WorkerFailureTests(TestCase):
    def test_catalogue_article_reads_are_allowed_but_orders_remain_blocked(self):
        for path in ('/car/get-lcar-groups','/car/getArticles','/search/getArticles','/getPrices','/getLinks'):
            self.assertTrue(worker.allowed('POST','https://www3.eoriginal.ro'+path,'xhr'))
        for path in ('/cart/add','/order/save','/search/send','/car/delete'):
            self.assertFalse(worker.allowed('POST','https://www3.eoriginal.ro'+path,'xhr'))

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
