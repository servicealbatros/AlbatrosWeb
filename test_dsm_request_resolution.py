from copy import deepcopy
import gc
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import database
from dsm_accepted_offers import connection
import dsm_request_resolution as resolution

VIN = 'WBA00000000000001'


class RequestResolutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.temp.name)/'test.db'
        with patch.object(database, 'DB_PATH', self.db):
            database.init_db()
        with connection(self.db) as c:
            c.execute("INSERT INTO service_requests(id,session_id,symptom,vin,registration,status,source,created_at) VALUES(168,'case168','Diagnoza',?,'B168TST','nou','whatsapp','2026-11-30 19:07:41')", (VIN,))
            c.execute("INSERT INTO service_requests(id,session_id,symptom,vin,registration,status,source,created_at) VALUES(169,'case169','Frane',?,'B168TST','nou','whatsapp','2026-12-10 09:00:00')", (VIN,))
            c.execute('CREATE TABLE scheduler_appointments(id INTEGER PRIMARY KEY,request_id INTEGER,status TEXT)')
            c.execute("INSERT INTO scheduler_appointments VALUES(1,168,'programat')")
        self.refs = [dict(transaction_id='200', transaction_type='2', record_date='01-12-2026 00:00:00'),
                     dict(transaction_id='201', transaction_type='4', record_date='03-12-2026 00:00:00')]
        self.payload = dict(transaction=dict(transaction_head__id='200', transaction_head__type='2',
            transaction_head__code='PHDEV-200', transaction_head__status='billed', car_id='31',
            car_body_series=VIN, car_auto_number='B168TST', parent_transaction_code='OFERTA-199'),
            transaction_head_childs=[dict(transaction_id='201', transaction_head__type='4', transaction_status='3')],
            labors=['Diagnoza motor'])

    async def run_check(self, **kw):
        with patch('dsm_readonly._search_transactions', AsyncMock(return_value=self.refs)), \
             patch.object(resolution, 'read_order', AsyncMock(return_value=self.payload)):
            return await resolution.reconcile(self.db, 168, '200', **kw)

    def state(self):
        with connection(self.db) as c:
            return c.execute('SELECT status FROM service_requests WHERE id=168').fetchone()[0]

    async def test_preview_then_exact_association_archives_only_selected_request_and_keeps_calendar(self):
        preview = await self.run_check()
        self.assertEqual(self.state(), 'nou')
        self.assertEqual(preview['labors'], ['Diagnoza motor'])
        self.assertEqual(preview['invoices'][0]['document_date']['value'], '2026-12-03')
        self.assertNotIn('vin', preview)
        result = await self.run_check(apply=True, expected_plan_hash=preview['plan_hash'], confirm_same_work=True)
        self.assertEqual(result['changed_request_ids'], [168])
        self.assertEqual(self.state(), 'rezolvat')
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT request_id FROM request_archive').fetchall(), [(168,)])
            self.assertEqual(c.execute('SELECT status FROM service_requests WHERE id=169').fetchone()[0], 'nou')
            self.assertEqual(c.execute('SELECT * FROM scheduler_appointments').fetchall(), [(1,168,'programat')])
            link = c.execute('SELECT document_id,payload_json FROM dsm_request_document_links').fetchone()
            self.assertEqual(link[0], '200')
            self.assertEqual(json.loads(link[1])['binding_basis'], 'advisor_verified_request_and_native_work_order')
            proof = json.loads(c.execute('SELECT payload_json FROM dsm_request_lifecycle_reconciliations').fetchone()[0])
            self.assertEqual(proof['advisor_association']['request_id'], 168)

    async def test_same_plate_with_different_vin_cannot_close_request(self):
        self.payload['transaction']['car_body_series'] = 'WBA00000000000002'
        with self.assertRaises(ValueError):
            await self.run_check(apply=True, expected_plan_hash='not-used', confirm_same_work=True)
        self.assertEqual(self.state(), 'nou')

    async def test_old_work_does_not_close_later_request(self):
        for ref in self.refs:
            ref['record_date'] = '03-12-2024 00:00:00'
        with self.assertRaises(ValueError):
            await self.run_check()

    async def test_working_order_with_advance_invoice_remains_open(self):
        self.payload['transaction']['transaction_head__status'] = 'working'
        with self.assertRaises(ValueError):
            await self.run_check()
        self.assertEqual(self.state(), 'nou')

    async def test_lost_sale_quote_archives_as_cancelled_never_as_finished_work(self):
        self.payload['transaction'].update(transaction_head__type='1', transaction_head__code='OFERTA-200',
                                           transaction_head__status='lost_sale')
        self.refs[0]['transaction_type'] = '1'
        preview = await self.run_check()
        self.assertEqual(preview['resolved_status'], 'anulat')
        result = await self.run_check(apply=True, expected_plan_hash=preview['plan_hash'], confirm_same_work=True)
        self.assertEqual(result['status'], 'anulat')
        self.assertEqual(self.state(), 'anulat')
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT status FROM service_requests WHERE id=169').fetchone()[0], 'nou')
            self.assertEqual(c.execute('SELECT status FROM scheduler_appointments WHERE id=1').fetchone()[0], 'programat')

    async def test_unsigned_or_completed_quote_alone_never_closes_work(self):
        self.payload['transaction'].update(transaction_head__type='1', transaction_head__code='OFERTA-200')
        self.refs[0]['transaction_type'] = '1'
        for state in ('working', 'completed'):
            self.payload['transaction']['transaction_head__status'] = state
            with self.assertRaises(ValueError):
                await self.run_check()
        self.assertEqual(self.state(), 'nou')

    async def test_quote_or_wrong_native_document_cannot_close_request(self):
        for key, value in (('transaction_head__type', '1'), ('transaction_head__id', '999'),
                           ('transaction_head__code', 'PHDEV-OTHER'), ('car_id', '1'), ('car_auto_number', 'B169TST')):
            original = deepcopy(self.payload)
            self.payload['transaction'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                await self.run_check()
            self.payload = original

    async def test_explicit_same_work_review_required_even_when_vin_and_dates_match(self):
        preview = await self.run_check()
        with self.assertRaises(ValueError):
            await self.run_check(apply=True, expected_plan_hash=preview['plan_hash'])
        self.assertEqual(self.state(), 'nou')

    async def test_native_or_local_changes_invalidate_preview(self):
        preview = await self.run_check()
        self.payload['labors'] = ['Other work']
        with self.assertRaises(ValueError):
            await self.run_check(apply=True, expected_plan_hash=preview['plan_hash'], confirm_same_work=True)
        self.payload['labors'] = ['Diagnoza motor']
        with connection(self.db) as c:
            c.execute("UPDATE service_requests SET symptom='New work' WHERE id=168")
        with self.assertRaises(ValueError):
            await self.run_check(apply=True, expected_plan_hash=preview['plan_hash'], confirm_same_work=True)
        self.assertEqual(self.state(), 'nou')

    async def test_preexisting_other_binding_is_not_overwritten(self):
        with connection(self.db) as c:
            c.execute('CREATE TABLE dsm_request_document_links(request_id INTEGER PRIMARY KEY,document_id TEXT,payload_json TEXT,verified_at TEXT)')
            c.execute('INSERT INTO dsm_request_document_links VALUES(168,?,?,?)', ('999', json.dumps(dict(document_code='PHDEV-999', document_type='2', vin=VIN)), '2026-12-19'))
        with self.assertRaises(ValueError):
            await self.run_check()

    async def test_closed_or_archived_request_is_not_modified_again(self):
        for state in ('rezolvat', 'programat', 'anulat'):
            with connection(self.db) as c:
                c.execute('UPDATE service_requests SET status=? WHERE id=168', (state,))
            with self.assertRaises(ValueError):
                await self.run_check()

    async def test_read_failure_preserves_request_and_creates_no_link(self):
        with patch('dsm_readonly._search_transactions', AsyncMock(side_effect=RuntimeError('offline'))):
            with self.assertRaises(RuntimeError):
                await resolution.reconcile(self.db, 168, '200')
        self.assertEqual(self.state(), 'nou')


if __name__ == '__main__':
    unittest.main()
