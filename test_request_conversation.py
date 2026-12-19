"""Request history lookup and read-only rendering, without starting workers."""
import ast
import html
import json
import re
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException


class RequestConversationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.log = Path(self.temp.name) / 'history.jsonl'
        names = {'_normalize_whatsapp_phone', '_load_conversation_for_request', 'request_conversation_page'}
        tree = ast.parse(Path(__file__).with_name('app.py').read_text(encoding='utf-8-sig'))
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        for node in nodes:
            node.decorator_list = []
        self.request = {'id': 42, 'session_id': 'whatsapp:fixture:42', 'phone': '0700100003', 'registration': 'B101TST'}
        self.env = {'CONVERSATION_LOG_FILE': self.log, 'json': json, 're': re, 'HTTPException': HTTPException,
                    '_request_by_id': lambda ident: self.request if ident == 42 else None,
                    '_request_offer_send_status': lambda row: dict(registered=False, status='unconfirmed', draft_saved=True),
                    '_escape_html': lambda value: html.escape(str(value or ''))}
        exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), 'app.py', 'exec'), self.env)

    def save(self, *rows):
        self.log.write_text('\n'.join(json.dumps(row) for row in rows), encoding='utf-8')

    def load(self, **updates):
        return self.env['_load_conversation_for_request']({**self.request, **updates})

    def test_exact_request_history_excludes_another_job_on_the_same_number(self):
        self.save({'case_id': 'whatsapp:fixture:42', 'phone': '40700100003', 'text': 'This request'},
                  {'case_id': 'whatsapp:fixture:43', 'phone': '40700100003', 'text': 'Another vehicle'})
        rows, strict = self.load()
        self.assertTrue(strict)
        self.assertEqual([r['text'] for r in rows], ['This request'])

    def test_conversation_id_recovers_history_when_session_id_has_no_messages(self):
        self.save({'case_id': 'conversation:42', 'phone': '40700100003', 'text': 'Linked request'})
        rows, strict = self.load(conversation_id='conversation:42')
        self.assertTrue(strict)
        self.assertEqual([r['text'] for r in rows], ['Linked request'])

    def test_explicit_client_scope_recovers_unbound_messages_without_changing_request_scope(self):
        self.save({'case_id': 'whatsapp:fixture:42', 'phone': '40700100003', 'text': 'This request'},
                  {'case_id': '', 'phone': '0700100003', 'text': 'Older offer'},
                  {'case_id': '', 'phone': '40700100004', 'text': 'Other client'})
        self.assertEqual(len(self.load()[0]), 1)
        page = self.env['request_conversation_page'](42, scope='client')
        self.assertIn('Older offer', page)
        self.assertNotIn('Other client', page)
        self.assertIn('Pot include alte cereri', page)
        self.assertIn('Trimiterea ofertei nu este confirmată', page)

    def test_explicit_request_id_binds_future_offers_without_session(self):
        self.save({'case_id': 'request:42', 'text': 'Offer'})
        self.assertEqual(self.load(session_id='', phone='')[0][0]['text'], 'Offer')

    def test_unknown_scope_rejected(self):
        with self.assertRaises(HTTPException):
            self.env['request_conversation_page'](42, scope='other')

    def test_legacy_number_lookup_accepts_national_and_international_formats(self):
        self.save({'phone': '+40 700 100 003', 'text': 'Legacy message'},
                  {'phone': '40700100004', 'text': 'Different client'})
        for number in ['0700100003', '40700100003', '+40 700 100 003', '0040700100003']:
            with self.subTest(number=number):
                rows, strict = self.load(session_id='', phone=number)
                self.assertFalse(strict)
                self.assertEqual([r['text'] for r in rows], ['Legacy message'])

    def test_missing_or_invalid_number_never_exposes_unassigned_messages(self):
        self.save({'phone': '', 'text': 'Unassigned'}, {'phone': '40700100003', 'text': 'Private'})
        for number in ['', None, 'invalid']:
            self.assertEqual(self.load(session_id='', phone=number), ([], False))

    def test_exact_session_still_works_without_a_phone(self):
        self.save({'case_id': 'whatsapp:fixture:42', 'text': 'This request'})
        rows, strict = self.load(phone='')
        self.assertTrue(strict)
        self.assertEqual(rows[0]['text'], 'This request')

    def test_malformed_records_are_skipped_without_losing_valid_history(self):
        self.log.write_text('broken\n[]\nnull\n' + json.dumps({'case_id': 'whatsapp:fixture:42', 'text': 'Kept'}), encoding='utf-8')
        self.assertEqual(self.load()[0][0]['text'], 'Kept')

    def test_rendered_messages_are_escaped_and_archived_requests_keep_their_history(self):
        self.request['status'] = 'rezolvat'
        self.save({'case_id': 'whatsapp:fixture:42', 'direction': 'client', 'text': '<img src=x onerror=alert(1)>', 'timestamp': '2026-12-19'},
                  {'case_id': 'whatsapp:fixture:42', 'direction': 'robot', 'text': 'Reply'})
        result = self.env['request_conversation_page'](42)
        self.assertIn('Istoric pe sesiunea cererii.', result)
        self.assertIn('&lt;img', result)
        self.assertNotIn('<img src=x', result)
        self.assertEqual(result.count('class="msg '), 2)

    def test_missing_request_and_empty_history_are_distinct(self):
        with self.assertRaises(HTTPException) as error:
            self.env['request_conversation_page'](999)
        self.assertEqual(error.exception.status_code, 404)
        self.assertIn('Nu există încă mesaje salvate', self.env['request_conversation_page'](42))

    def test_imported_offer_opens_the_local_request_history_not_native_document_id(self):
        from dsm_accepted_offers import offer_html
        record = {'transaction_id':'999', 'request_id':42, 'document_code':'OFERTA-DEMO',
                  'signature_state':'signed', 'updated_at':'2026-12-19', 'payload_json':json.dumps({'registration':'B101TST','document_type':'2'})}
        page = offer_html(record, {'id':42, 'status':'acceptat'})
        self.assertIn('href="/conversatie/42"', page)
        self.assertNotIn('href="/conversatie/999"', page)
        self.assertIn('href="https://s.servicemanager.q-service.ro/special/transaction/index/999"', page)


if __name__ == '__main__':
    unittest.main()
