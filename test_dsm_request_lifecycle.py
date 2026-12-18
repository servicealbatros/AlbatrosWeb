from copy import deepcopy
import gc
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock,patch

import database
from dsm_accepted_offers import connection,init_links,apply_snapshot
import dsm_request_lifecycle as lifecycle
from scheduler import init_scheduler_db

VIN='WBA00000000000001'


def document(ident,code,state,kind='2',car='31',vin=VIN,children=None,**extra):
    return dict(transaction=dict(transaction_head__id=str(ident),transaction_head__code=code,
        transaction_head__type=kind,transaction_head__status=state,car_id=car,car_body_series=vin,**extra),
        transaction_head_childs=children or [])


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.addCleanup(gc.collect)
        self.db=Path(self.tmp.name)/'test.db'
        with patch.object(database,'DB_PATH',self.db):database.init_db()
        init_scheduler_db(self.db)
        with connection(self.db) as c:
            init_links(c)
            c.execute("INSERT INTO service_requests(id,session_id,symptom,vin,registration,status,source) VALUES(1,'case:1','Lucrare',?,'B01TST','ofertat','dsm_accepted_offer')",(VIN,))
            c.execute('INSERT INTO dsm_accepted_offer_links VALUES(?,?,?,?,?,?,?)',
                ('100',1,'PHDEV-100','','closed',json.dumps(dict(document_type='2',vin=VIN,dsm_car_id='31',order_ids=['100'])),'2026-12-18'))
            c.execute("INSERT INTO scheduler_appointments(request_id,start_at,end_at,status,operations,estimated_hours) VALUES(1,'2026-12-21T08:30','2026-12-21T09:30','programat','Lucrare',1)")
        self.details={'100':document('100','PHDEV-100','canceled')}

    def state(self):
        with connection(self.db) as c:return c.execute('SELECT status FROM service_requests WHERE id=1').fetchone()[0]
    def update_binding(self,**changes):
        with connection(self.db) as c:
            raw=json.loads(c.execute('SELECT payload_json FROM dsm_accepted_offer_links WHERE request_id=1').fetchone()[0]);raw.update(changes)
            c.execute('UPDATE dsm_accepted_offer_links SET payload_json=? WHERE request_id=1',(json.dumps(raw),))
    async def reconcile(self,apply=False,expected=None):
        async def read(ids):return {i:self.details[i] for i in ids}
        with patch('dsm_billing_sync._read_details',AsyncMock(side_effect=read)):
            return await lifecycle.reconcile(self.db,apply=apply,expected_plan_hash=expected)

    async def test_cancelled_document_is_previewed_then_archived_without_changing_calendar(self):
        with connection(self.db) as c:calendar=c.execute('SELECT * FROM scheduler_appointments').fetchall()
        preview=await self.reconcile();self.assertEqual(self.state(),'ofertat')
        self.assertEqual(preview['verified'][0]['status'],'anulat')
        result=await self.reconcile(True,preview['plan_hash'])
        self.assertEqual(result['cancelled_request_ids'],[1]);self.assertEqual(self.state(),'anulat')
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT request_id FROM request_archive').fetchall(),[(1,)])
            self.assertEqual(c.execute('SELECT * FROM scheduler_appointments').fetchall(),calendar)
            proof=json.loads(c.execute('SELECT payload_json FROM dsm_request_lifecycle_reconciliations').fetchone()[0])
            self.assertEqual(proof['document_code'],'PHDEV-100')
        self.assertEqual((await self.reconcile(True))['changed_request_ids'],[])

    async def test_all_closed_order_states_resolve_exact_request(self):
        for state in ('billed','completed','closed'):
            with self.subTest(state=state):
                self.details['100']['transaction']['transaction_head__status']=state
                preview=await self.reconcile();self.assertEqual(preview['verified'][0]['status'],'rezolvat')
        await self.reconcile(True);self.assertEqual(self.state(),'rezolvat')

    async def test_working_order_with_advance_invoice_is_not_resolved(self):
        self.details['100']=document('100','PHDEV-100','working',children=[dict(transaction_id='200',transaction_head__type='4',transaction_status='3')])
        self.assertEqual((await self.reconcile(True))['changed_request_ids'],[]);self.assertEqual(self.state(),'ofertat')

    async def test_missing_vin_uses_stable_native_car_identity_not_plate(self):
        with connection(self.db) as c:c.execute("UPDATE service_requests SET vin='' WHERE id=1")
        self.update_binding(vin='')
        self.details['100']['transaction']['car_body_series']=''
        preview=await self.reconcile();self.assertEqual(preview['verified'][0]['identity_basis'],'exact_document_and_native_car_id')
        self.details['100']['transaction']['car_id']='1'
        self.assertEqual((await self.reconcile())['verified'],[])

    async def test_wrong_document_code_type_or_vehicle_does_not_hide_card(self):
        for field,value in (('transaction_head__code','PHDEV-OTHER'),('transaction_head__type','4'),
                            ('transaction_head__id','999'),('car_body_series','WBA00000000000002')):
            with self.subTest(field=field):
                payload=deepcopy(self.details);self.details['100']['transaction'][field]=value
                self.assertEqual((await self.reconcile(True))['changed_request_ids'],[])
                self.details=payload
        self.assertEqual(self.state(),'ofertat')

    async def test_cancelled_old_job_does_not_archive_other_job_on_same_vehicle(self):
        with connection(self.db) as c:
            c.execute("INSERT INTO service_requests(id,session_id,symptom,vin,registration,status,source) VALUES(2,'case:2','Altă lucrare',?,'B01TST','ofertat','dsm_accepted_offer')",(VIN,))
            c.execute('INSERT INTO dsm_accepted_offer_links VALUES(?,?,?,?,?,?,?)',('101',2,'PHDEV-101','','offered',json.dumps(dict(document_type='2',vin=VIN,dsm_car_id='31')),'2026-12-18'))
        self.details['101']=document('101','PHDEV-101','working')
        result=await self.reconcile(True);self.assertEqual(result['changed_request_ids'],[1])
        with connection(self.db) as c:self.assertEqual(c.execute('SELECT status FROM service_requests WHERE id=2').fetchone()[0],'ofertat')

    async def test_completed_quote_alone_is_not_completed_work(self):
        with connection(self.db) as c:c.execute("UPDATE dsm_accepted_offer_links SET document_code='OFERTA-100' WHERE request_id=1")
        self.update_binding(document_type='1',order_ids=[])
        self.details['100']=document('100','OFERTA-100','completed',kind='1')
        self.assertEqual((await self.reconcile())['verified'],[])

    async def test_quote_requires_every_linked_order_terminal(self):
        with connection(self.db) as c:c.execute("UPDATE dsm_accepted_offer_links SET document_code='OFERTA-100' WHERE request_id=1")
        self.update_binding(document_type='1',order_ids=['101','102'])
        self.details={'100':document('100','OFERTA-100','completed',kind='1'),
            '101':document('101','PHDEV-101','billed',parent_transaction_code='OFERTA-100',parent_transaction_type='1'),
            '102':document('102','PHDEV-102','working',parent_transaction_code='OFERTA-100',parent_transaction_type='1')}
        self.assertEqual((await self.reconcile())['verified'],[])
        self.details['102']['transaction']['transaction_head__status']='canceled'
        self.assertEqual((await self.reconcile())['verified'][0]['status'],'rezolvat')

    async def test_lost_sale_is_cancelled_and_unknown_state_remains_visible(self):
        self.details['100']['transaction']['transaction_head__status']='unknown'
        self.assertEqual((await self.reconcile())['verified'],[])
        self.details['100']['transaction']['transaction_head__status']='lost_sale'
        self.assertEqual((await self.reconcile())['verified'][0]['status'],'anulat')

    async def test_stale_preview_and_partial_read_do_not_apply(self):
        preview=await self.reconcile()
        self.details['100']['transaction']['transaction_head__status']='working'
        with self.assertRaisesRegex(ValueError,'s-a schimbat'):await self.reconcile(True,preview['plan_hash'])
        self.assertEqual(self.state(),'ofertat')

    async def test_concurrent_request_edit_stops_cleanup(self):
        async def read(ids):
            with connection(self.db) as c:c.execute("UPDATE service_requests SET symptom='Altă lucrare nouă' WHERE id=1")
            return {i:self.details[i] for i in ids}
        with patch('dsm_billing_sync._read_details',AsyncMock(side_effect=read)):
            with self.assertRaisesRegex(ValueError,'s-a modificat'):await lifecycle.reconcile(self.db,apply=True)
        self.assertEqual(self.state(),'ofertat')
        with patch('dsm_billing_sync._read_details',AsyncMock(side_effect=ValueError('Incomplete read'))):
            with self.assertRaises(ValueError):await lifecycle.reconcile(self.db,apply=True)
        self.assertEqual(self.state(),'ofertat')

    async def test_hourly_snapshot_closes_duplicate_exact_document_bindings(self):
        with connection(self.db) as c:
            c.execute("INSERT INTO service_requests(id,session_id,symptom,vin,registration,status,source) VALUES(2,'duplicate','Lucrare',?,'B01TST','ofertat','whatsapp')",(VIN,))
            c.execute('CREATE TABLE dsm_booking_approvals(request_id INTEGER PRIMARY KEY,offer_id TEXT,payload_json TEXT)')
            c.execute('INSERT INTO dsm_booking_approvals VALUES(?,?,?)',(2,'100',json.dumps(dict(document_type='2',offer_code='PHDEV-100',vin=VIN,dsm_car_id='31'))))
        snapshot=[dict(id='100',code='PHDEV-100',reason='closed',signature='',detail=None,lifecycle_evidence=self.details)]
        apply_snapshot(self.db,snapshot)
        result=lifecycle.apply_native_snapshot(self.db,snapshot)
        self.assertEqual(set(result['changed_request_ids']),{1,2})
        with connection(self.db) as c:self.assertEqual(c.execute('SELECT status FROM service_requests ORDER BY id').fetchall(),[('anulat',),('anulat',)])

    async def test_snapshot_preserves_terminal_head_evidence_without_history_details(self):
        from dsm_offer_lifecycle import read_snapshot
        with patch('dsm_open_orders_readonly._listing_page',AsyncMock(return_value={'rows':[],'limit':100})), \
             patch('dsm_booking_reconciliation.read_offer_details',AsyncMock(return_value=self.details)), \
             patch('dsm_open_orders_readonly._evaluate',AsyncMock()) as detail:
            snapshot=await read_snapshot(['100'])
        self.assertIsNone(snapshot[0]['detail']);self.assertEqual(snapshot[0]['lifecycle_evidence'],self.details)
        detail.assert_not_awaited()

    async def test_periodic_sync_propagates_cancelled_status_and_archives_card(self):
        import dsm_accepted_offers as offers
        snapshot=[dict(id='100',code='PHDEV-100',reason='closed',signature='',detail=None,lifecycle_evidence=self.details)]
        async def read(ids):return {i:self.details[i] for i in ids}
        with patch.object(offers,'read_snapshot',AsyncMock(return_value=snapshot)), \
             patch('dsm_billing_sync._read_details',AsyncMock(side_effect=read)):
            result=await offers.synchronize(self.db,Path(self.tmp.name))
        self.assertTrue(result['ok']);self.assertEqual(result['result']['lifecycle']['changed_request_ids'],[1])
        self.assertEqual(self.state(),'anulat')

    async def test_periodic_sync_preserves_existing_billing_completion_flow(self):
        import dsm_accepted_offers as offers
        self.details['100']['transaction']['transaction_head__status']='billed'
        snapshot=[dict(id='100',code='PHDEV-100',reason='closed',signature='',detail=None,lifecycle_evidence=self.details)]
        async def read(ids):return {i:self.details[i] for i in ids}
        with patch.object(offers,'read_snapshot',AsyncMock(return_value=snapshot)), \
             patch('dsm_billing_sync._read_details',AsyncMock(side_effect=read)):
            result=await offers.synchronize(self.db,Path(self.tmp.name))
        self.assertTrue(result['ok']);self.assertEqual(result['result']['billing']['resolved_request_ids'],[1])
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT status FROM scheduler_appointments').fetchone()[0],'finalizat')
            self.assertEqual(c.execute('SELECT request_id FROM request_archive').fetchall(),[(1,)])

    def yard_fixture(self):
        with connection(self.db) as c:
            c.execute("INSERT INTO service_requests(id,session_id,symptom,vin,registration,status,source) VALUES(2,'dsm-yard:dsm:PHDEV-101','Lucrare curte','','B02TST','nou','dsm_open_order_readonly')")
        self.details['101']=document('101','PHDEV-101','canceled',vin='',car_auto_number='B02TST')

    async def test_legacy_yard_case_uses_exact_code_and_vehicle_and_persists_link_only_on_apply(self):
        self.yard_fixture()
        with patch('dsm_readonly._search_transactions',AsyncMock(return_value=[dict(transaction_id='101',transaction_type='2')])):
            preview=await self.reconcile()
            self.assertIn(2,{r['request_id'] for r in preview['verified']})
            with connection(self.db) as c:self.assertIsNone(c.execute("SELECT 1 FROM sqlite_master WHERE name='dsm_request_document_links'").fetchone())
            result=await self.reconcile(True,preview['plan_hash'])
        self.assertIn(2,result['cancelled_request_ids'])
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT document_id FROM dsm_request_document_links WHERE request_id=2').fetchone()[0],'101')
            self.assertEqual(c.execute('SELECT status FROM service_requests WHERE id=2').fetchone()[0],'anulat')

    async def test_legacy_case_cannot_match_another_code_or_car(self):
        self.yard_fixture()
        with patch('dsm_readonly._search_transactions',AsyncMock(return_value=[dict(transaction_id='101',transaction_type='2')])):
            for field,value in (('transaction_head__code','PHDEV-OTHER'),('car_auto_number','B03TST'),('car_id','1')):
                original=self.details['101']['transaction'][field]
                self.details['101']['transaction'][field]=value
                self.assertNotIn(2,{r['request_id'] for r in (await self.reconcile())['verified']})
                self.details['101']['transaction'][field]=original

    async def test_periodic_link_capture_keeps_working_yard_case_and_tracks_later_closure(self):
        from dsm_accepted_offers import linked_ids
        self.yard_fixture();self.details['101']['transaction']['transaction_head__status']='working'
        async def read(ids):return {i:self.details[i] for i in ids}
        with patch('dsm_readonly._search_transactions',AsyncMock(return_value=[dict(transaction_id='101',transaction_type='2')])), \
             patch('dsm_billing_sync._read_details',AsyncMock(side_effect=read)):
            await lifecycle.yard_links(self.db,persist=True)
        self.assertIn('101',linked_ids(self.db))
        with connection(self.db) as c:self.assertEqual(c.execute('SELECT status FROM service_requests WHERE id=2').fetchone()[0],'nou')
        self.details['101']['transaction']['transaction_head__status']='billed'
        result=lifecycle.apply_native_snapshot(self.db,[dict(lifecycle_evidence={'101':self.details['101']})])
        self.assertEqual(result['changed_request_ids'],[2])
        with connection(self.db) as c:self.assertEqual(c.execute('SELECT status FROM service_requests WHERE id=2').fetchone()[0],'rezolvat')

    def test_archived_documents_are_not_polled_as_active_links_and_restore_reenables_reading(self):
        from dsm_accepted_offers import linked_ids
        from request_archive_policy import schema
        self.assertIn('100',linked_ids(self.db))
        with connection(self.db) as c:
            schema(c);c.execute('INSERT INTO request_archive(request_id) VALUES(1)')
        self.assertNotIn('100',linked_ids(self.db))
        with connection(self.db) as c:c.execute('DELETE FROM request_archive WHERE request_id=1')
        self.assertIn('100',linked_ids(self.db))


if __name__=='__main__':unittest.main()
