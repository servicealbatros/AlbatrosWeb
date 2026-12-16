"""Closed DSM work must leave the yard without an open dashboard or manual click."""
import asyncio
import ast
from contextlib import closing
from datetime import datetime, timedelta
import gc
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import dsm_open_orders_readonly as native
from scheduler import init_scheduler_db, list_yard_orders, sync_dsm_open_orders


class YardSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.temp.name) / 'yard.db'
        init_scheduler_db(self.db)
        self.lock_patch = patch.object(native, '_yard_sync_lock', asyncio.Lock())
        self.lock_patch.start()
        self.addCleanup(self.lock_patch.stop)
        self.old = dict(job_number='PHDEV-10', registration='B100TST', status='working')
        sync_dsm_open_orders(self.db, [self.old])

    def statuses(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return dict(conn.execute('SELECT job_number,status FROM dashboard_yard_orders'))

    async def test_complete_native_snapshot_retires_old_order_keeps_new_work_same_car(self):
        new = {**self.old, 'job_number': 'PHDEV-20'}
        with patch.object(native, 'read_open_work_orders', AsyncMock(return_value=[new])):
            result = await native.synchronize_yard_orders(self.db)
        self.assertEqual(result['closed'], 1)
        self.assertEqual(self.statuses(), {'PHDEV-10': 'inchis_dsm', 'PHDEV-20': 'in_curte'})
        self.assertEqual([r['job_number'] for r in list_yard_orders(self.db)], ['PHDEV-20'])

    async def test_native_terminal_statuses_cannot_create_or_reopen_yard_cards(self):
        for status in ('billed', 'completed', 'closed', 'canceled', 'cancelled', 'facturat'):
            with self.subTest(status=status):
                sync_dsm_open_orders(self.db, [self.old])
                closed = {**self.old, 'status': status}
                result = sync_dsm_open_orders(self.db, [closed])
                self.assertEqual(result['closed'], 1)
                self.assertEqual(list_yard_orders(self.db), [])
                self.assertEqual(sync_dsm_open_orders(self.db, [closed])['closed'], 0)
                sync_dsm_open_orders(self.db, [{**closed, 'job_number': 'PHDEV-99'}])
                self.assertNotIn('PHDEV-99', self.statuses())

    async def test_failed_or_partial_native_read_never_clears_previous_queue(self):
        with patch.object(native, 'read_open_work_orders', AsyncMock(side_effect=native.DsmOpenOrdersError('Incomplete read'))):
            with self.assertRaises(native.DsmOpenOrdersError):
                await native.synchronize_yard_orders(self.db)
        self.assertEqual(self.statuses(), {'PHDEV-10': 'in_curte'})

    async def test_empty_complete_snapshot_retires_but_does_not_delete_history(self):
        with patch.object(native, 'read_open_work_orders', AsyncMock(return_value=[])):
            result = await native.synchronize_yard_orders(self.db)
            again = await native.synchronize_yard_orders(self.db)
        self.assertEqual(result['closed'], 1)
        self.assertEqual(again['closed'], 0)
        self.assertEqual(self.statuses(), {'PHDEV-10': 'inchis_dsm'})

    async def test_dismissed_card_is_not_restored_by_hourly_refresh(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE dashboard_yard_orders SET status='sters_local'")
        with patch.object(native, 'read_open_work_orders', AsyncMock(return_value=[self.old])):
            await native.synchronize_yard_orders(self.db)
        self.assertEqual(self.statuses(), {'PHDEV-10': 'sters_local'})

    async def test_manual_and_automatic_refreshes_do_not_apply_out_of_order(self):
        started = asyncio.Event()
        release = asyncio.Event()
        calls = []
        async def read():
            calls.append(True)
            if len(calls) == 1:
                started.set()
                await release.wait()
                return [self.old]
            return []
        with patch.object(native, 'read_open_work_orders', AsyncMock(side_effect=read)):
            first = asyncio.create_task(native.synchronize_yard_orders(self.db))
            await started.wait()
            second = asyncio.create_task(native.synchronize_yard_orders(self.db))
            await asyncio.sleep(0)
            self.assertEqual(len(calls), 1)
            release.set()
            await asyncio.gather(first, second)
        self.assertEqual(self.statuses(), {'PHDEV-10': 'inchis_dsm'})

    async def test_hourly_import_refreshes_yard_even_when_calendar_fails(self):
        tree = ast.parse(Path(__file__).with_name('app.py').read_text(encoding='utf-8-sig'))
        node = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == '_import_dsm_rolling_week')
        env = dict(datetime=datetime, timedelta=timedelta, DB_PATH=self.db)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), 'app.py', 'exec'), env)
        with patch('dsm_schedule_sync.import_dsm_range', AsyncMock(side_effect=RuntimeError('Calendar unavailable'))), \
             patch.object(native, 'read_open_work_orders', AsyncMock(return_value=[])):
            result = await env['_import_dsm_rolling_week']()
        self.assertFalse(result['ok'])
        self.assertTrue(result['yard']['ok'])
        self.assertEqual(result['yard']['closed'], 1)
        self.assertEqual(self.statuses(), {'PHDEV-10': 'inchis_dsm'})

    async def test_hourly_yard_failure_is_reported_without_claiming_success(self):
        tree = ast.parse(Path(__file__).with_name('app.py').read_text(encoding='utf-8-sig'))
        node = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == '_import_dsm_rolling_week')
        env = dict(datetime=datetime, timedelta=timedelta, DB_PATH=self.db)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), 'app.py', 'exec'), env)
        with patch('dsm_schedule_sync.import_dsm_range', AsyncMock(return_value=dict(days_imported=7,captured=0,inserted=0,updated=0))), \
             patch('dsm_billing_sync.reconcile_billed_requests', AsyncMock(return_value={})), \
             patch.object(native, 'read_open_work_orders', AsyncMock(side_effect=native.DsmOpenOrdersError('DSM unavailable'))):
            result = await env['_import_dsm_rolling_week']()
        self.assertFalse(result['ok'])
        self.assertFalse(result['yard']['ok'])
        self.assertEqual(result['errors'][0]['scope'], 'curte')
        self.assertEqual(self.statuses(), {'PHDEV-10': 'in_curte'})


if __name__ == '__main__':
    unittest.main()
