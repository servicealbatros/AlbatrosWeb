import unittest
from scheduler_source_audit import build


class SourceAuditTests(unittest.TestCase):
    def native(self, ident='10', **changes):
        return dict(dsm_appointment_id='APP-'+ident,dsm_native_appointment_id=ident,
                    mechanic='First',registration='B100TST',dsm_resource_id='7',
                    start_at='2026-12-22T08:30',end_at='2026-12-22T10:00',**changes)

    def local(self, **changes):
        result=dict(id=1,dsm_appointment_id='APP-10',dsm_native_appointment_id='10',
                    technician_id=1,start_at='2026-12-22T08:30',end_at='2026-12-22T10:00',
                    source='dsm_schedule_readonly',registration='B100TST',status='programat')
        result.update(changes)
        return result

    def audit(self, native, local):
        return build('2026-12-22',native,local,[{'id':1,'name':'FIRST'},{'id':2,'name':'Second'}])

    def test_exact_native_booking_agrees_and_sensitive_fields_are_omitted(self):
        result=self.audit([self.native()],[self.local(phone='private',vin='private',customer_name='private')])
        self.assertEqual(result['local_differences'],[])
        self.assertNotIn('private',str(result))

    def test_local_continuation_does_not_become_a_native_dsm_conflict(self):
        result=self.audit([self.native()],[self.local(id=2,dsm_appointment_id=None,
                          dsm_native_appointment_id=None,source='albatros_safe_local',continued_from_id=1)])
        self.assertEqual(result['native_overlaps'],[])
        self.assertEqual(result['local_differences'][0]['kind'],'local_continuation')

    def test_local_assignment_difference_does_not_change_native_evidence(self):
        result=self.audit([self.native()],[self.local(technician_id=2)])
        difference=result['local_differences'][0]
        self.assertEqual(difference['kind'],'local_assignment_differs')
        self.assertEqual(difference['local']['mechanic'],'Second')
        self.assertEqual(difference['native']['mechanic'],'First')

    def test_same_plate_on_an_unrelated_booking_is_not_merged(self):
        result=self.audit([self.native('20')],[self.local()])
        self.assertEqual(result['local_differences'][0]['kind'],'not_in_native_day')

    def test_only_same_resource_overlapping_intervals_are_native_conflicts(self):
        one=self.native()
        touching={**self.native('20'),'start_at':'2026-12-22T10:00','end_at':'2026-12-22T11:00'}
        other={**self.native('30'),'dsm_resource_id':'8'}
        self.assertEqual(self.audit([one,touching,other],[])['native_overlaps'],[])
        self.assertEqual(len(self.audit([one,self.native('40')],[])['native_overlaps']),1)


if __name__=='__main__':
    unittest.main()
