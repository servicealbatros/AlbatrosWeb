from contextlib import closing
import gc
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch,AsyncMock

import database
from request_archive_policy import archive,candidates,restore,synchronize


class ArchivePolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.addCleanup(gc.collect)
        self.db=Path(self.tmp.name)/'test.db'
        p=patch.object(database,'DB_PATH',self.db);p.start();self.addCleanup(p.stop)
        database.init_db()
        with closing(sqlite3.connect(self.db)) as c,c:
            for ident,state in enumerate(('nou','ofertat','acceptat','in_lucru','asteptare','anulat','programat','rezolvat'),1):
                c.execute("INSERT INTO service_requests(id,session_id,symptom,status,source,registration) VALUES(?,?,'Lucrare',?,'whatsapp','B01TST')",(ident,f'case:{ident}',state))
            c.execute('CREATE TABLE scheduler_appointments(id INTEGER PRIMARY KEY,request_id INTEGER,status TEXT,start_at TEXT,end_at TEXT)')
            c.execute("INSERT INTO scheduler_appointments VALUES(1,7,'programat','2026-12-21T08:30','2026-12-21T10:30')")

    def ids(self):
        with closing(sqlite3.connect(self.db)) as c:return [r[0] for r in c.execute('SELECT request_id FROM request_archive ORDER BY request_id')]
    def rows(self,table):
        with closing(sqlite3.connect(self.db)) as c:return c.execute(f'SELECT * FROM {table} ORDER BY id').fetchall()

    def test_only_terminal_cards_are_archived_without_changing_requests_or_calendar(self):
        requests=self.rows('service_requests');bookings=self.rows('scheduler_appointments')
        result=synchronize(self.db)
        self.assertEqual(set(result['archived_ids']),{6,7,8});self.assertEqual(self.ids(),[6,7,8])
        self.assertEqual(self.rows('service_requests'),requests);self.assertEqual(self.rows('scheduler_appointments'),bookings)
        self.assertEqual(synchronize(self.db)['archived'],0)

    def test_explicit_restore_survives_refresh_until_business_status_changes(self):
        synchronize(self.db)
        with closing(sqlite3.connect(self.db)) as c,c:restore(c,7)
        synchronize(self.db);self.assertEqual(self.ids(),[6,8])
        with closing(sqlite3.connect(self.db)) as c,c:c.execute("UPDATE service_requests SET status='nou' WHERE id=7")
        synchronize(self.db);self.assertEqual(self.ids(),[6,8])
        with closing(sqlite3.connect(self.db)) as c,c:c.execute("UPDATE service_requests SET status='programat' WHERE id=7")
        synchronize(self.db);self.assertEqual(self.ids(),[6,7,8])

    def test_manual_archive_can_rearchive_an_explicit_restore(self):
        synchronize(self.db)
        with closing(sqlite3.connect(self.db)) as c,c:
            restore(c,7);self.assertEqual([r['id'] for r in archive(c,[7])],[7])

    def test_manual_date_filter_and_active_request_refusal(self):
        with closing(sqlite3.connect(self.db)) as c,c:
            c.execute("UPDATE service_requests SET created_at='2020-01-01' WHERE id IN (1,6)")
            self.assertEqual([r['id'] for r in candidates(c,'2021-01-01')],[6])
            self.assertEqual(archive(c,[1],before='2021-01-01'),[])

    def test_unknown_dates_and_english_terminal_statuses_are_not_left_active(self):
        with closing(sqlite3.connect(self.db)) as c,c:
            c.execute("UPDATE service_requests SET status='scheduled',created_at=NULL WHERE id=7")
            c.execute("UPDATE service_requests SET status='cancelled' WHERE id=6")
        synchronize(self.db);self.assertEqual(self.ids(),[6,7,8])

    def test_active_limit_is_applied_after_excluding_archive(self):
        with closing(sqlite3.connect(self.db)) as c,c:
            for ident in range(20,90):
                c.execute("INSERT INTO service_requests(id,session_id,symptom,status,source) VALUES(?,?,'Vechi','anulat','whatsapp')",(ident,f'old:{ident}'))
        synchronize(self.db)
        active=database.list_requests(limit=50,include_dsm_accepted=True,exclude_archived=True)
        self.assertEqual({r['id'] for r in active},{1,2,3,4,5})

    def test_dsm_refresh_does_not_restore_archived_cards(self):
        with closing(sqlite3.connect(self.db)) as c,c:c.execute("UPDATE service_requests SET source='dsm_accepted_offer' WHERE id=7")
        synchronize(self.db)
        with closing(sqlite3.connect(self.db)) as c,c:c.execute("UPDATE service_requests SET symptom='Date DSM actualizate' WHERE id=7")
        active=database.list_requests(include_dsm_accepted=True,exclude_archived=True)
        self.assertNotIn(7,{r['id'] for r in active});self.assertIn(7,self.ids())

    def test_active_api_and_archive_use_same_policy_even_with_stale_status_map(self):
        import app
        from types import SimpleNamespace
        with patch.object(app,'DB_PATH',self.db),patch.object(app,'REQUEST_STATUS',{6:'ofertat',7:'ofertat',8:'nou'}), \
             patch('dsm_accepted_offers.reconcile_existing_bookings',return_value=[]), \
             patch.object(app,'_load_request_offer_result',return_value={}),patch.object(app,'_draft_for_request',return_value={}):
            self.assertEqual({r['id'] for r in app.requests()},{1,2,3,4,5})
            result=app.dashboard_archive(SimpleNamespace(state=SimpleNamespace(dashboard_user='master:test')))
            self.assertEqual({r['id'] for r in result['rows']},{6,7,8})

    def test_archive_page_uses_archive_data_and_restore_controls(self):
        import app
        from types import SimpleNamespace
        active=app.requests_dashboard()
        archived=app.archive_page(SimpleNamespace(state=SimpleNamespace(dashboard_user='master:test'))).body.decode()
        self.assertIn('data-request-view="active"',active)
        self.assertIn('data-request-view="archive"',archived)
        self.assertIn('fetch("/api/dashboard/archive",',archived)
        self.assertIn('/restore`,{method:',archived)
        self.assertIn("isArchiveView?'Restaurează cererea'",archived)


class BackgroundArchiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_background_archival_runs_without_dashboard_and_keeps_two_hour_interval(self):
        import app,asyncio
        result=dict(archived=2,archived_ids=[1,2])
        with patch('request_archive_policy.synchronize',return_value=result) as sync, \
             patch.object(app.app.state,'dashboard_archive_last_run',None,create=True), \
             patch.object(app.asyncio,'sleep',AsyncMock(side_effect=[None,asyncio.CancelledError()])) as sleep:
            with self.assertRaises(asyncio.CancelledError):await app._dashboard_archive_loop()
            sync.assert_called_once_with(app.DB_PATH)
            self.assertEqual(app.app.state.dashboard_archive_last_run,result)
            self.assertEqual(sleep.await_args.args,(7200,))


if __name__=='__main__':unittest.main()
