import unittest
from dsm_reception_audit import summarize


class EvidenceTests(unittest.TestCase):
    def evidence(self, flag, state='', pictures=None):
        return summarize({'transaction': {'transaction_head__id': '123'},
            'electronic': {'has_gdpr': flag}, 'sms_or_qrcode_sended': {'2_statement_of_agreement': state},
            'pictures': pictures})

    def test_signature_needs_both_native_signature_and_current_file(self):
        self.assertEqual(self.evidence(True, 'signed')['gdpr'], 'signed')
        self.assertEqual(self.evidence(False, 'signed')['gdpr'], 'unverified')
        self.assertEqual(self.evidence(True)['gdpr'], 'file_requires_signature_review')

    def test_missing_and_unknown_are_distinct(self):
        self.assertEqual(self.evidence(False)['gdpr'], 'missing_signed_agreement')
        self.assertEqual(self.evidence(None)['gdpr'], 'unverified')
        self.assertTrue(self.evidence(False, pictures=[])['gallery_empty'])
        self.assertFalse(self.evidence(False)['gallery_verified'])

    def test_gallery_contents_do_not_prove_photo_category(self):
        value = self.evidence(True, pictures=[{'name': 'document.pdf'}])
        self.assertFalse(value['gallery_empty'])
        self.assertNotIn('mileage_photo_present', value)

    def test_itp_read_is_separate_from_document_signatures(self):
        payload = {'transaction': {'transaction_head__id': '123'}, 'itp': {'known': True, 'value': ''}}
        self.assertEqual(summarize(payload)['itp'], {'known': True, 'value': ''})
        payload.pop('itp')
        self.assertEqual(summarize(payload)['itp'], {'known': False})


if __name__ == '__main__':
    unittest.main()
