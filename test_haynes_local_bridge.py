"""Synthetic laptop/Render protocol tests. No DSM traffic or real credentials."""
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import haynes_local_bridge as b

DOC=dict(transaction_id='9',vin='WVWZZZ1KZAW000001',model_id='100',repair_type_id='200',vehicle='Test vehicle')


def native(ident='10',name='Înlocuire plăcuţe de frână faţă',value=.7):
    return dict(source_work_id=ident,operation=name,source_time_raw=str(value),technical_hours=value,
                time_unit='h',model_id='100',repair_type_id='200',category_path=[])


def result(*rows):
    return b.LocalResult(status='read',before=DOC,after=DOC,before_sha256='a'*64,after_sha256='a'*64,
        rows=list(rows) or [native()],details=[dict(source_work_id=r['source_work_id']) for r in rows] or [dict(source_work_id='10')])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=b.Store(Path(self.tmp.name)/'bridge.db')
        self.connection=self.connect();self.auth='Bearer '+self.connection['token']

    def connect(self):
        code=self.store.code()['code']
        return self.store.pair(b.Pair(code=code,label='Synthetic laptop',document=DOC))

    def job(self,query='Înlocuire plăcuțe frână față'):
        return self.store.enqueue(b.NewJob(worker_id=self.connection['worker_id'],query=query))

    def completion(self,job,res=None):
        return b.Completion(job_id=job['id'],lease_token=job['lease_token'],result=res or result())

    def test_pairing_is_one_use_expires_and_stores_only_hashes(self):
        code=self.store.code()['code'];body=b.Pair(code=code,label='Test',document=DOC)
        token=self.store.pair(body)['token']
        with self.assertRaises(HTTPException):self.store.pair(body)
        code=self.store.code()['code']
        with self.store.db() as db:
            db.execute('UPDATE pairing SET expires=0')
            self.assertNotIn(token,repr([dict(r) for r in db.execute('SELECT * FROM workers')]))
            self.assertNotIn(code,repr([dict(r) for r in db.execute('SELECT * FROM pairing')]))
        with self.assertRaises(HTTPException):self.store.pair(b.Pair(code=code,label='Test',document=DOC))

    def test_only_assigned_worker_can_claim_preview_finish_and_duplicate_is_idempotent(self):
        self.job();other=self.connect();otherauth='Bearer '+other['token']
        self.assertIsNone(self.store.claim(otherauth)['job'])
        job=self.store.claim(self.auth)['job'];body=self.completion(job)
        self.assertIsNone(self.store.claim(self.auth)['job'])
        with self.assertRaises(HTTPException):self.store.preview(otherauth,body)
        with self.assertRaises(HTTPException):self.store.finish(otherauth,body)
        self.assertEqual(self.store.preview(self.auth,body),{'work_ids':['10']})
        self.assertEqual(self.store.finish(self.auth,body)['status'],'ready')
        self.assertTrue(self.store.finish(self.auth,body)['duplicate'])
        with self.assertRaises(HTTPException):self.store.finish(self.auth,body.model_copy(update={'result':result(native(value=.8))}))
        listing=self.store.overview();self.assertEqual(listing['jobs'][0]['result']['technical_hours'],.7)
        self.assertNotIn(self.connection['token'],json.dumps(listing))
        self.assertNotIn(job['lease_token'],json.dumps(listing))

    def test_expired_lease_is_not_retried_and_revocation_stops_queued_work(self):
        self.job();job=self.store.claim(self.auth)['job']
        with self.store.db() as db:db.execute('UPDATE jobs SET lease_expires=0')
        with self.assertRaises(HTTPException):self.store.finish(self.auth,self.completion(job))
        self.assertIsNone(self.store.claim(self.auth)['job'])
        self.assertEqual(self.store.overview()['jobs'][0]['status'],'expired')
        self.job();self.store.revoke(self.connection['worker_id'])
        self.assertEqual(self.store.overview()['jobs'][0]['status'],'revoked')
        with self.assertRaises(HTTPException):self.store.claim(self.auth)

    def test_stale_worker_cannot_be_queued_and_worker_expiry_blocks_heartbeat(self):
        with self.store.db() as db:db.execute('UPDATE workers SET last_seen=0')
        with self.assertRaises(HTTPException):self.job()
        self.store.heartbeat(self.auth,b.Identity(**DOC));self.job()
        with self.store.db() as db:db.execute('UPDATE workers SET expires=0')
        with self.assertRaises(HTTPException):self.store.heartbeat(self.auth,b.Identity(**DOC))

    def test_wrong_document_variant_unit_or_mutation_never_becomes_a_time(self):
        self.job();job=self.store.claim(self.auth)['job']
        changes=[{'after':b.Identity(**{**DOC,'vin':'WVWZZZ1KZAW000002'})},
                 {'before':b.Identity(**{**DOC,'model_id':'101'})},
                 {'after_sha256':'b'*64}, {'before_sha256':''},
                 {'rows':[b.NativeRow(**{**native(),'model_id':'101'})]},
                 {'rows':[b.NativeRow(**{**native(),'source_time_raw':'7'})]},
                 {'rows':[b.NativeRow(**native()),b.NativeRow(**native(value=.8))]},
                 {'details':[b.Details(source_work_id='99')]},
                 {'details':[b.Details(source_work_id='10'),b.Details(source_work_id='10')]}]
        for change in changes:
            with self.subTest(change=list(change)):
                with self.assertRaises(HTTPException):self.store.finish(self.auth,self.completion(job,result().model_copy(update=change)))
        self.assertEqual(self.store.overview()['jobs'][0]['status'],'running')

    def test_multiple_norms_remain_separate_until_overlap_validation(self):
        self.job('Înlocuire plăcuțe frână față și spate');job=self.store.claim(self.auth)['job']
        res=result(native(),native('11','Înlocuire plăcuţă de frână spate',.7))
        self.store.finish(self.auth,self.completion(job,res))
        saved=self.store.overview()['jobs'][0]['result']
        self.assertEqual(len(saved['resolved_operations']),2);self.assertIsNone(saved['technical_hours'])
        self.assertTrue(saved['compound_calculation_pending']);self.assertEqual(saved['status'],'needs_verification')

    def test_missing_details_and_missing_operation_are_explicit(self):
        self.job();job=self.store.claim(self.auth)['job']
        self.store.finish(self.auth,self.completion(job,result().model_copy(update={'details':[]})))
        saved=self.store.overview()['jobs'][0]['result'];self.assertEqual(saved['status'],'needs_verification')
        self.assertFalse(saved['resolved_operations'][0]['details_verified'])
        self.job('Înlocuire kit ambreiaj');job=self.store.claim(self.auth)['job']
        self.store.finish(self.auth,self.completion(job,result()))
        self.assertTrue(self.store.overview()['jobs'][0]['result']['unresolved_operations'])

    def test_source_refusal_retains_status_only_and_does_not_retry(self):
        self.job();job=self.store.claim(self.auth)['job']
        self.store.finish(self.auth,self.completion(job,b.LocalResult(status='human_verification_required')))
        saved=self.store.overview()['jobs'][0]['result']
        self.assertEqual(saved['status'],'human_verification_required');self.assertNotIn('native_candidates',saved)
        self.assertIsNone(self.store.claim(self.auth)['job'])


class RoutesTests(unittest.TestCase):
    def test_master_controls_worker_boundaries_strict_bodies_and_clean_extension_download(self):
        with tempfile.TemporaryDirectory() as root:
            store=b.Store(Path(root)/'bridge.db')
            def authorize(request):
                if request.headers.get('x-test-master')!='yes':raise HTTPException(403)
            app=FastAPI();b.register_routes(app,authorize)
            with patch.object(b,'store',return_value=store),TestClient(app) as client:
                master={'x-test-master':'yes'};base='/api/dashboard/master/haynes-local'
                self.assertEqual(client.get(base).status_code,403)
                self.assertEqual(client.get('/acuratete/haynes-local').status_code,403)
                self.assertEqual(client.post('/api/haynes-local/claim').status_code,401)
                self.assertEqual(client.get(base+'/extension').status_code,403)
                code=client.post(base+'/pairing',headers=master).json()['code']
                paired=client.post('/api/haynes-local/pair',json=dict(code=code,label='Test',document=DOC))
                self.assertEqual(paired.status_code,200);key={'Authorization':'Bearer '+paired.json()['token']}
                self.assertEqual(client.get(base,headers=key).status_code,403)
                self.assertEqual(client.post('/api/haynes-local/pair',json=dict(code=code,label='Test',document=DOC)).status_code,403)
                self.assertEqual(client.post('/api/haynes-local/heartbeat',json={'document':DOC,'password':'forbidden'},headers=key).status_code,422)
                self.assertEqual(client.post('/api/haynes-local/result',content=' '*1_000_001,headers=key).status_code,413)
                self.assertEqual(client.get('/acuratete/haynes-local',headers=master).status_code,200)
                response=client.get(base+'/extension',headers=master)
                self.assertEqual(response.status_code,200)
                with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                    self.assertEqual(set(archive.namelist()),{'manifest.json','background.js','reader.js','popup.html','popup.js','README.md'})
                    manifest=json.loads(archive.read('manifest.json'))
                    self.assertEqual(set(manifest['permissions']),{'activeTab','scripting','storage','alarms'})
                    self.assertEqual(manifest['host_permissions'],['https://albatros-robot-linux-test.onrender.com/*'])
                    self.assertNotIn(paired.json()['token'].encode(),response.content)


if __name__=='__main__':unittest.main()
