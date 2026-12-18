from contextlib import closing
from copy import deepcopy
import gc
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock,patch

import database
from dsm_accepted_offers import init_links
from dsm_request_lifecycle import bindings
from dsm_offer_queue import document_date,earlier,proof,decorate,projections,reconcile

VIN='WBA00000000000001'


class OfferQueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.addCleanup(gc.collect)
        self.db=Path(self.tmp.name)/'test.db'
        with patch.object(database,'DB_PATH',self.db):database.init_db()
        with closing(sqlite3.connect(self.db)) as c,c:
            init_links(c)
            c.execute("INSERT INTO service_requests(id,session_id,symptom,vin,registration,status,source) VALUES(1,'case','Revizie',?,'B01TST','ofertat','dsm_accepted_offer')",(VIN,))
            c.execute('INSERT INTO dsm_accepted_offer_links VALUES(?,?,?,?,?,?,?)',('100',1,'OFERTA-100','','accepted',json.dumps(dict(document_type='1',vin=VIN,dsm_car_id='31')),'2026-12-18'))
        with closing(sqlite3.connect(self.db)) as c:self.binding=bindings(c)[0]
        self.refs=[dict(transaction_id='100',transaction_type='1',code='OFERTA-100',record_date='01-11-2026'),
            dict(transaction_id='101',transaction_type='2',code='PHDEV-101',record_date='03-11-2026')]
        self.details={'100':dict(transaction=dict(transaction_head__id='100',transaction_head__type='1',transaction_head__code='OFERTA-100',
            transaction_head__status='completed',car_id='31',car_body_series=VIN)),
            '101':dict(transaction=dict(transaction_head__id='101',transaction_head__type='2',transaction_head__code='PHDEV-101',
                transaction_head__status='billed',car_id='31',car_body_series=VIN))}

    async def run_check(self,apply=False,expected=None):
        async def read(ids):return {i:self.details[i] for i in ids}
        with patch('dsm_readonly._search_transactions',AsyncMock(return_value=self.refs)), \
             patch('dsm_billing_sync._read_details',AsyncMock(side_effect=read)):
            return await reconcile(self.db,apply=apply,expected_plan_hash=expected)

    def test_strict_native_dates_and_same_day_unknown_time(self):
        self.assertTrue(earlier(document_date({'record_date':'01-11-2026'}),document_date({'record_date':'03-11-2026'})))
        self.assertFalse(earlier(document_date({'record_date':'03-11-2026'}),document_date({'record_date':'03-11-2026'})))
        self.assertTrue(earlier(document_date({'record_date':'2026-11-03 10:00:00'}),document_date({'record_date':'2026-11-03 10:01:00'})))

    def test_import_appointment_and_part_dates_never_prove_document_order(self):
        for row in ({'created_at':'2026-11-01'},{'transaction_head__datetime_appointment':'2026-11-01'},
                    {'parts':[{'record_insert__datetime':'2026-11-01'}]}):
            self.assertIsNone(document_date(row))

    def test_native_vehicle_and_later_order_prove_queue_exclusion_only(self):
        result,reason=proof(self.binding,self.refs,self.details)
        self.assertEqual(reason,'verified');self.assertEqual(result['order_code'],'PHDEV-101')
        self.assertEqual(result['basis'],'same_native_vehicle_and_chronology')

    def test_newer_quote_is_kept_in_sent_offers(self):
        self.refs[0]['record_date']='04-11-2026'
        self.assertIsNone(proof(self.binding,self.refs,self.details)[0])

    def test_another_vehicle_or_cancelled_order_cannot_hide_quote(self):
        for field,value in (('car_id','32'),('car_body_series','WBA00000000000002'),('transaction_head__status','canceled')):
            original=self.details['101']['transaction'][field]
            self.details['101']['transaction'][field]=value
            self.assertIsNone(proof(self.binding,self.refs,self.details)[0])
            self.details['101']['transaction'][field]=original

    async def test_preview_then_apply_preserves_all_business_records(self):
        with closing(sqlite3.connect(self.db)) as c:before=c.execute('SELECT * FROM service_requests').fetchall()
        preview=await self.run_check()
        self.assertEqual(len(preview['verified']),1);self.assertEqual(projections(self.db),{})
        result=await self.run_check(True,preview['plan_hash']);self.assertEqual(result['changed_request_ids'],[1])
        with closing(sqlite3.connect(self.db)) as c:self.assertEqual(c.execute('SELECT * FROM service_requests').fetchall(),before)
        projected=decorate(dict(desktop_status='ofertat'),None,projections(self.db)[1])
        self.assertEqual(projected['desktop_status'],'oferta_anterioara_devizului')
        self.assertEqual((await self.run_check(True))['changed_request_ids'],[])

    async def test_stale_preview_is_rejected(self):
        preview=await self.run_check();self.refs[0]['record_date']='04-11-2026'
        with self.assertRaisesRegex(ValueError,'s-au schimbat'):await self.run_check(True,preview['plan_hash'])
        self.assertEqual(projections(self.db),{})

    def test_direct_work_orders_are_not_sent_offers_and_work_stays_visible(self):
        record=dict(payload_json=json.dumps({'document_type':'2'}))
        self.assertEqual(decorate(dict(desktop_status='ofertat',dsm_has_open_order=True),record)['desktop_status'],'deviz_deschis')
        self.assertEqual(decorate(dict(desktop_status='ofertat',dsm_has_open_order=False),record)['desktop_status'],'deviz_de_verificat')
        self.assertEqual(decorate(dict(desktop_status='ofertat'),record,local_offer=True)['desktop_status'],'ofertat')
        for state in ('nou','acceptat','programat','rezolvat','anulat'):
            self.assertEqual(decorate(dict(desktop_status=state),record)['desktop_status'],state)

    async def test_local_edit_invalidates_old_queue_projection(self):
        await self.run_check(True)
        with closing(sqlite3.connect(self.db)) as c,c:c.execute("UPDATE service_requests SET symptom='Lucrare nouă' WHERE id=1")
        self.assertEqual(projections(self.db),{})


if __name__=='__main__':unittest.main()
