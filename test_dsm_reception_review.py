import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import dsm_reception_review as review


class ChecklistTests(unittest.TestCase):
    def row(self, **updates):
        value = dict(id='123', code='PHDEV-TEST', registration='B101TST', gdpr='signed',
            gdpr_file_present=True, pictures=[], document_states={}, itp={'known': True, 'value': '2027-01-30'})
        value.update(updates)
        return value

    def test_pdf_and_generic_images_never_prove_signature_or_angles(self):
        result = review.classify(self.row(pictures=[dict(extension='pdf', picture='Comanda de Lucru'),
            dict(extension='jpg', picture_type='')]))
        checks = {c['key']: c['state'] for c in result['checks']}
        self.assertEqual(checks['work_order'], 'review')
        self.assertEqual(checks['km'], 'review')
        self.assertEqual(checks['front'], 'review')
        self.assertEqual(checks['rear'], 'review')

    def test_open_order_does_not_require_final_documents(self):
        images = [dict(extension='jpg', picture_type=kind) for kind in ['odometer', 'car_front_left', 'car_rear_right']]
        states = {k: 'complete' for k in ['2_vehicle_handover', '2_service_offer', '2_work_order']}
        result = review.classify(self.row(pictures=images, document_states=states))
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(len(result['checks']), 7)

    def test_one_front_photo_does_not_confirm_rear_and_side_tags_are_insufficient(self):
        result = review.classify(self.row(pictures=[dict(extension='jpg', picture_type='front_right')]))
        checks = {c['key']: c['state'] for c in result['checks']}
        self.assertEqual(checks['front'], 'ok')
        self.assertEqual(checks['rear'], 'review')
        result = review.classify(self.row(pictures=[dict(extension='jpg', picture_type='car_left')]))
        self.assertEqual({c['state'] for c in result['checks'] if c['key'] in {'front', 'rear'}}, {'review'})

    def test_other_transaction_signature_does_not_approve_current_order(self):
        result = review.classify(self.row(document_states={'1_vehicle_handover': 'signed'}))
        self.assertIn('Proces-verbal predare-primire', result['missing'])

    def test_current_dsm_document_codes_and_final_estimate_are_distinct(self):
        states = {k: 'complete' for k in ['minutes_of_handing_over_and_receipt_car', 'detailed_estimate', 'work_order_form']}
        result = review.classify(self.row(document_states=states))
        for key in ['handover', 'work_order']:
            self.assertEqual(next(c['state'] for c in result['checks'] if c['key'] == key), 'ok')
        result = review.classify(self.row(document_states={'rar_estimate': 'complete', 'detailed_estimate_additional': 'complete'}))
        self.assertNotIn('estimate', {c['key'] for c in result['checks']})

    def test_empty_gallery_and_unknown_gallery_are_different(self):
        missing = review.classify(self.row())
        unknown = review.classify(self.row(pictures=None))
        self.assertIn('Poză kilometraj', missing['missing'])
        self.assertIn('Poză kilometraj', unknown['review'])
        self.assertNotIn('Poză kilometraj', unknown['missing'])

    def test_gdpr_file_without_electronic_signature_is_a_review(self):
        result = review.classify(self.row(gdpr='file_requires_signature_review'))
        self.assertNotIn('Acord GDPR', result['missing'])
        self.assertIn('Acord GDPR', result['review'])

    def test_complete_reception_does_not_require_estimate_signature_but_flags_only_missing_itp(self):
        from dsm_reception_photos import fingerprint
        pictures = [dict(id=str(i), extension='jpg', picture_type=tag, url='/image/'+str(i))
                    for i, tag in [(1, ''), (2, ''), (3, 'odometer')]]
        data = self.row(pictures=pictures, document_states={
            'minutes_of_handing_over_and_receipt_car': 'complete', 'work_order_form': 'complete'},
            itp={'known': True, 'value': None})
        data['photo_evidence'] = {fingerprint(data['id'], p): {'category': kind, 'confidence': 'high'}
                                  for p, kind in zip(pictures, ['rear', 'front'])}
        result = review.classify(data)
        self.assertEqual(result['missing'], ['Data expirării ITP'])
        self.assertEqual(result['review'], [])
        self.assertEqual({c['state'] for c in result['checks'] if c['key'] != 'itp'}, {'ok'})
        self.assertNotIn('estimate', {c['key'] for c in result['checks']})
        data['itp']['value'] = '2027-01-30'
        self.assertEqual(review.classify(data)['status'], 'complete')
        data['itp'] = {'known': False}
        self.assertEqual(review.classify(data)['missing'], [])
        self.assertEqual(review.classify(data)['review'], ['Data expirării ITP'])

    def test_invalid_or_unreadable_itp_is_not_a_confirmed_missing_date(self):
        for itp, expected in [({'known': True, 'value': '0000-00-00'}, 'missing'),
                              ({'known': True, 'value': 'not a date'}, 'review'),
                              ({'known': True, 'value': '2027-02-31'}, 'review'),
                              ({'known': False, 'value': ''}, 'review')]:
            with self.subTest(itp=itp):
                check = next(c for c in review.classify(self.row(itp=itp))['checks'] if c['key'] == 'itp')
                self.assertEqual(check['state'], expected)


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_or_partial_refresh_retains_last_complete_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            old = {'checked_at': '2026-01-01T00:00:00+00:00', 'rows': [{'id': '123'}], 'counts': {'missing': 1}}
            review.path(root).write_text(json.dumps(old))
            with patch.object(review, 'audit', AsyncMock(return_value={'errors': [{'id': '456'}]})):
                await review.refresh(root)
            result = review.cached(root)
            self.assertEqual(result['rows'], old['rows'])
            self.assertTrue(result['refresh_error'])

    async def test_concurrent_visits_share_one_refresh_and_first_load_is_not_zero(self):
        with tempfile.TemporaryDirectory() as root:
            gate = asyncio.Event()
            async def read():
                await gate.wait()
                return {'checked_at': datetime.now(timezone.utc).isoformat(), 'rows': [], 'errors': []}
            with patch.object(review, 'audit', AsyncMock(side_effect=read)) as fetch:
                self.assertIsNone(review.start(root)['counts'])
                review.start(root)
                await asyncio.sleep(0)
                self.assertEqual(fetch.await_count, 1)
                gate.set()
                await review.TASKS[str(Path(root).resolve())]
                self.assertEqual(review.cached(root)['counts']['total'], 0)
                self.assertFalse(review.start(root)['refreshing'])

    async def test_unavailable_dsm_does_not_retry_on_every_poll(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.object(review, 'audit', AsyncMock(side_effect=RuntimeError('DSM unavailable'))) as fetch:
                review.start(root)
                await review.TASKS[str(Path(root).resolve())]
                failed = review.start(root)
                self.assertFalse(failed['refreshing'])
                self.assertTrue(failed['refresh_error'])
                self.assertEqual(fetch.await_count, 1)


if __name__ == '__main__':
    unittest.main()
