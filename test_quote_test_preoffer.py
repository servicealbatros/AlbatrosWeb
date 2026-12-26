import copy,json,unittest
from quote_test_preoffer import findings,augment
from test_quote_test_lab import fixture
import quote_test_lab as lab


def note():
    return dict(source='DSM finding record',source_record_id='finding-1',work_order_id='123',verified=True,
        recorded_at='2026-01-01T10:00:00+02:00',version_at='2026-01-01T10:05:00+02:00',
        offer_created_at='2026-01-01T11:00:00+02:00',text='Scurgere confirmată la racordul de apă. Cod diagnostic P0171; presiune 1.2 bar.')


class PreofferTests(unittest.TestCase):
    def test_preoffer_finding_is_projected_without_reference_lines(self):
        data=fixture();data.update(work_order_id='123',preoffer_findings=[note()])
        clean=lab.validate_case(data);payload=lab.blind_input(dict(id='synthetic',data=clean))
        self.assertEqual(payload['initial_query'],data['intake'])
        self.assertIn('Scurgere confirmată',payload['query'])
        self.assertNotIn('001-A',json.dumps(payload))
        self.assertNotIn('references',payload)

    def test_current_or_backdated_findings_without_a_preoffer_version_are_rejected(self):
        for field,value in [('recorded_at',''),('version_at',''),('offer_created_at',''),
            ('version_at','2026-01-01T11:00:00+02:00'),('version_at','2026-01-02T10:00:00+02:00'),
            ('version_at','2026-01-01'),('recorded_at','2026-01-01T10:00:00')]:
            with self.subTest(field=field,value=value):
                row=note();row[field]=value
                with self.assertRaises(ValueError):findings(dict(work_order_id='123',preoffer_findings=[row]))

    def test_different_vehicle_document_and_unverified_sources_cannot_enter_the_robot(self):
        for change in [dict(work_order_id='999'),dict(verified=False),dict(source='invoice'),dict(source='advisor'),dict(source_record_id='')]:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):findings(dict(work_order_id='123',preoffer_findings=[note()|change]))

    def test_prices_hours_part_codes_and_contact_numbers_are_rejected(self):
        for text in ['Pompă 300 RON','Pompă cod OE ABC123456','Pompă ABC123456','Manoperă 2 ore',
            'Pompă 2.5 h','Sună 0700000000']:
            with self.subTest(text=text):
                with self.assertRaises(ValueError):findings(dict(work_order_id='123',preoffer_findings=[note()|dict(text=text)]))

    def test_no_findings_keeps_the_legacy_frozen_input_identical(self):
        data=lab.validate_case(fixture());payload=lab.blind_input(dict(id='synthetic',data=data))
        before=copy.deepcopy(payload)
        self.assertEqual(augment(payload,data),before)
        self.assertNotIn('preoffer_findings',payload)

    def test_timezone_order_is_compared_as_instants(self):
        row=note()|dict(version_at='2026-01-01T09:05:00Z')
        with self.assertRaises(ValueError):findings(dict(work_order_id='123',preoffer_findings=[row]))

