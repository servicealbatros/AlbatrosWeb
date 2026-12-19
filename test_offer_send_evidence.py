import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from offer_send_evidence import read


class OfferSendEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'requests.db'
        self.legacy = Path(self.temp.name) / 'last_sent.json'
        self.row = dict(id=42, phone='0700100003', status='ofertat')

    def evidence(self, **kw):
        return read(self.db, self.legacy, self.row, **kw)

    def save(self, data):
        self.legacy.write_text(json.dumps(data), encoding='utf-8')

    def test_draft_and_offered_status_never_prove_send(self):
        result = self.evidence(draft_saved=True)
        self.assertFalse(result['registered'])
        self.assertEqual(result['status'], 'unconfirmed')
        self.assertIsNone(result['labour_amount'])
        self.assertFalse(self.db.exists())

    def test_old_record_proves_request_send_without_inventing_date_or_receipt(self):
        self.save({'0040700100003': dict(request_id=42, technician=dict(labour_price_with_vat_ron=242, labour_price_ron=200))})
        result = self.evidence()
        self.assertTrue(result['registered'])
        self.assertTrue(result['recipient_matches_current'])
        self.assertEqual(result['labour_amount'], 242)
        self.assertEqual(result['labour_amount_basis'], 'gross')
        self.assertIsNone(result['sent_at'])
        self.assertEqual(result['delivery_status'], 'unknown')
        self.assertNotIn('phone', result)
        self.assertNotIn('technician', result)

    def test_other_request_send_is_not_attributed_to_this_quote(self):
        self.save({'40700100003': dict(request_id=43, technician=dict(labour_price_ron=100))})
        self.assertFalse(self.evidence()['registered'])

    def test_changed_recipient_does_not_expose_another_recipient_amount(self):
        self.save({'40700100004': dict(request_id=42, technician=dict(labour_price_ron=100))})
        result = self.evidence()
        self.assertTrue(result['registered'])
        self.assertFalse(result['recipient_matches_current'])
        self.assertIsNone(result['labour_amount'])

    def test_legacy_net_amount_keeps_net_label(self):
        self.save({'40700100003': dict(request_id=42, technician=dict(labour_price_ron=200))})
        self.assertEqual(self.evidence()['labour_amount_basis'], 'net')

    def test_corrupt_storage_is_unavailable_not_unsent(self):
        self.legacy.write_text('broken', encoding='utf-8')
        self.assertEqual(self.evidence()['status'], 'unavailable')

    def test_journal_lookup_is_exact_and_read_only(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('CREATE TABLE request_offer_sends(request_id INTEGER PRIMARY KEY,sent_at TEXT)')
            conn.execute('INSERT INTO request_offer_sends VALUES(43,?)', ('2026-12-19T13:00:00+02:00',))
        self.assertFalse(self.evidence()['registered'])
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('INSERT INTO request_offer_sends VALUES(42,?)', ('2026-12-19T14:00:00+02:00',))
        before = self.db.read_bytes()
        result = self.evidence()
        self.assertEqual(result['sent_at'], '2026-12-19T14:00:00+02:00')
        self.assertEqual(result['source'], 'send_journal')
        self.assertEqual(before, self.db.read_bytes())


if __name__ == '__main__':
    unittest.main()
