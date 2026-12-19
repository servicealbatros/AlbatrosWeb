from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from request_urgency import decorate


class RequestUrgencyTests(unittest.TestCase):
    def setUp(self):
        self.created = datetime(2026, 11, 3, 6, 45, 25, tzinfo=timezone.utc)
        self.row = dict(id=64, source='whatsapp+talon-local', status='asteptare',
                        desktop_status='asteptare', created_at='2026-11-03 06:45:25')

    def test_exact_48_elapsed_hours_from_creation_including_waiting_requests(self):
        due = self.created + timedelta(hours=48)
        self.assertFalse(decorate(self.row, now=due-timedelta(seconds=1))['quote_overdue'])
        late = decorate(self.row, now=due)
        self.assertTrue(late['quote_overdue'])
        self.assertEqual(late['desktop_status'], 'urgent')
        self.assertEqual(late['quote_due_at'], '2026-11-05T06:45:25+00:00')
        self.assertEqual(self.row['desktop_status'], 'asteptare')

    def test_saved_draft_search_results_and_manual_offered_label_do_not_prove_send(self):
        for state in ('nou', 'urgent', 'asteptare', 'ofertat'):
            row = {**self.row, 'status': state, 'desktop_status': state,
                   'offer_draft_saved': True, 'offer_status': 'ready'}
            self.assertTrue(decorate(row, now=self.created+timedelta(days=3))['quote_overdue'])

    def test_confirmed_send_clears_automatic_escalation_without_overwriting_base_status(self):
        now = self.created + timedelta(days=3)
        self.assertTrue(decorate(self.row, now=now)['quote_overdue'])
        sent = decorate({**self.row, 'desktop_status': 'ofertat'}, sent=True, now=now)
        self.assertFalse(sent['quote_overdue'])
        self.assertEqual(sent['desktop_status'], 'ofertat')

    def test_accepted_scheduled_closed_billed_and_archived_never_escalate(self):
        for state in ('acceptat', 'programat', 'rezolvat', 'anulat', 'finalizat', 'facturat', 'closed', 'arhivat'):
            for key in ('status', 'desktop_status'):
                with self.subTest(state=state, key=key):
                    result = decorate({**self.row, key: state}, now=self.created+timedelta(days=100))
                    self.assertFalse(result['quote_overdue'])
        for extra in ({'archived': True}, {'replacement_request_id': 65}, {'dsm_has_open_order': True}):
            self.assertFalse(decorate({**self.row, **extra}, now=self.created+timedelta(days=100))['quote_overdue'])

    def test_native_imports_are_not_mistaken_for_unanswered_customer_requests(self):
        for source in ('dsm_accepted_offer', 'dsm_open_order_readonly'):
            self.assertFalse(decorate({**self.row, 'source': source}, now=self.created+timedelta(days=100))['quote_overdue'])
        for source in ('manual', 'dashboard', 'whatsapp_mechanic_finding'):
            self.assertTrue(decorate({**self.row, 'source': source}, now=self.created+timedelta(days=3))['quote_overdue'])

    def test_missing_invalid_or_future_dates_do_not_invent_age(self):
        for raw in ('', 'invalid', '2026-11-03', '2099-01-01T10:00:00Z'):
            result = decorate({**self.row, 'created_at': raw}, now=self.created)
            self.assertFalse(result['quote_overdue'])
            self.assertIsNone(result['quote_due_at'])

    def test_offset_dates_and_dst_use_elapsed_hours_not_calendar_days(self):
        row = {**self.row, 'created_at': '2026-10-24T10:00:00+03:00'}
        self.assertFalse(decorate(row, now=datetime.fromisoformat('2026-10-26T09:59:59+03:00'))['quote_overdue'])
        self.assertTrue(decorate(row, now=datetime.fromisoformat('2026-10-26T09:00:00+02:00'))['quote_overdue'])


class RequestUrgencyApiTests(unittest.TestCase):
    def test_list_retains_old_pending_requests_and_uses_both_send_journals(self):
        import app
        import dsm_accepted_offers
        import dsm_offer_queue
        import request_revisions
        old = '2026-01-01 10:00:00'
        rows = [dict(id=i, created_at=old, status='nou', source='whatsapp', priority='normală') for i in range(1, 62)]
        rows[0]['status'] = 'asteptare'
        rows[1]['status'] = 'ofertat'
        rows[2]['status'] = 'ofertat'
        status_map = {1: 'asteptare', 2: 'ofertat', 3: 'ofertat'}
        with ExitStack() as stack:
            for obj, name, value in (
                (app, '_archive_ids', set()), (app, 'list_requests', rows),
                (app, '_load_last_sent_offers', {'fixture': {'request_id': 2}}),
                (app, '_load_request_offer_result', {'status': 'ready'}),
                (app, '_draft_for_request', {'labour_price_ron': 100}),
                (dsm_offer_queue, 'projections', {}),
                (dsm_offer_queue, 'queue_dates', ({}, {3: '2026-12-19T10:00:00+02:00'}, {})),
                (request_revisions, 'metadata', {}),
            ):
                stack.enter_context(patch.object(obj, name, return_value=value))
            stack.enter_context(patch.object(app, 'REQUEST_STATUS', status_map))
            reconcile = stack.enter_context(patch.object(dsm_accepted_offers, 'reconcile_existing_bookings'))
            save = stack.enter_context(patch.object(app, 'save_request_status'))
            result = {row['id']: row for row in app.requests()}
            app.list_requests.assert_called_once_with(limit=-1, include_dsm_accepted=True, exclude_archived=True)
            self.assertEqual(len(result), 61)
            self.assertTrue(result[1]['quote_overdue'])
            self.assertTrue(result[61]['quote_overdue'])
            self.assertFalse(result[2]['quote_overdue'])
            self.assertFalse(result[3]['quote_overdue'])
            self.assertEqual(status_map, {1: 'asteptare', 2: 'ofertat', 3: 'ofertat'})
            save.assert_not_called()
            reconcile.assert_called_once()


if __name__ == '__main__':
    unittest.main()
