import json,tempfile,unittest
from pathlib import Path
from quote_test_native_cache import NativeReads,literal_read

def read(path='/car/get-lcar-categ',payload=None):
    return "(async()=>{const post=()=>{};return JSON.stringify((await post('%s',%s)).data.result)})()"%(path,json.dumps(payload or dict(g_id=1,vin='SYNTHETIC')))

class CacheTests(unittest.TestCase):
    def test_different_response_projections_cannot_share_a_cache_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=NativeReads(tmp,dict(vin='SYNTHETIC'))
            full=read('/car/capacitati-umplere',dict(typeID='1'))
            oil=full.replace('.data.result)', '.data.result.engOil)')
            cache.remember(full,json.dumps(dict(engOil={'capacity':5},gearbox={'capacity':7})))
            self.assertFalse(cache.get(oil)[0]);self.assertTrue(cache.get(full)[0])

    def test_opaque_vehicle_links_can_be_bound_to_a_literal_vin_request_without_replaying_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=NativeReads(tmp,dict(vin='SYNTHETIC'))
            value=dict(link='https://www3.eoriginal.ro/auto/vin/opaque-internal-id',td_catalog={},lx_catalog={})
            expression="post('/search/searchVin',{vin:\"SYNTHETIC\",return_car:1})"
            cache.remember_identity(value,expression)
            self.assertEqual(cache.summary()['records'],1)
            cache.remember_identity(value,expression.replace('SYNTHETIC','OTHER'))
            self.assertEqual(cache.summary()['records'],1)

    def test_native_vin_facts_are_saved_without_replacing_live_vin_context_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=NativeReads(tmp,dict(vin='SYNTHETIC'))
            value=dict(link='https://www3.eoriginal.ro/auto/vin/SYNTHETIC#/graphics',td_catalog={'types':[]},lx_catalog={})
            cache.remember_identity(value)
            self.assertEqual(cache.summary()['records'],1)
            self.assertFalse(cache.get(read('/search/searchVin',dict(vin='SYNTHETIC',return_car=1)))[0])
            saved=next(Path(tmp).glob('*.json')).read_text(encoding='utf-8');self.assertNotIn('SYNTHETIC',saved)
            cache.remember_identity(dict(value,link='https://www3.eoriginal.ro/auto/vin/OTHER'))
            self.assertEqual(cache.summary()['records'],1)

    def test_only_literal_native_read_payloads_are_cached(self):
        self.assertIsNotNone(literal_read(read()))
        for expression in [read('/getPrices'),read('/car/getArticles'),read()+';location.href="x"',
                           "post('/car/get-lcar-categ',section.selected)","post('/car/get-lcar-categ',{g_id:selected})"]:
            self.assertIsNone(literal_read(expression))

    def test_exact_run_bound_response_can_be_reused_without_selecting_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=NativeReads(tmp,dict(vin='SYNTHETIC',query='filtru ulei'))
            raw=json.dumps(dict(groups=[dict(oem='SOURCE-CODE',match=1)]))
            cache.remember(read(),raw);hit,value=cache.get(read())
            self.assertTrue(hit);self.assertEqual(value,raw)
            self.assertEqual(cache.summary()['cache_hits'],1)
            self.assertNotIn('selected_parts',cache.summary())

    def test_different_vehicle_and_operation_do_not_reuse_the_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=NativeReads(tmp,dict(vin='SYNTHETIC',query='filtru ulei'));cache.remember(read(),'{}')
            self.assertFalse(cache.get(read(payload=dict(g_id=2,vin='SYNTHETIC')))[0])
            self.assertFalse(cache.get(read(payload=dict(g_id=1,vin='OTHER')))[0])
            other=NativeReads(tmp,dict(vin='OTHER',query='filtru ulei'))
            self.assertFalse(other.get(read())[0])

    def test_native_snapshot_redacts_credentials_and_binds_the_vin(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=NativeReads(tmp,dict(vin='SYNTHETIC',query='filtru ulei'))
            cache.remember(read(),json.dumps(dict(oem='SOURCE-CODE',vin='SYNTHETIC',token='PRIVATE',cookie='PRIVATE',ssd='PRIVATE')))
            saved=next(Path(tmp).glob('*.json')).read_text(encoding='utf-8')
            self.assertNotIn('PRIVATE',saved);self.assertNotIn('SYNTHETIC',saved)
            self.assertIn('SOURCE-CODE',saved);self.assertIn('binding_sha256',saved)

    def test_reference_documents_cannot_enter_the_cache(self):
        with self.assertRaises(ValueError):NativeReads('unused',dict(vin='SYNTHETIC',references={'invoice':{'parts':[]}}))

    def test_source_response_budget_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=NativeReads(tmp,dict(vin='SYNTHETIC'),max_bytes=1)
            cache.remember(read(),'{}')
            self.assertEqual(cache.summary()['records'],0);self.assertFalse(cache.get(read())[0])

    def test_non_json_or_browser_text_is_never_snapshotted(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=NativeReads(tmp,dict(vin='SYNTHETIC'))
            cache.remember(read(),'Account PRIVATE browser text')
            self.assertEqual(cache.summary()['records'],0)
