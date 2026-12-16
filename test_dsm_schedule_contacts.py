import unittest
from unittest.mock import patch, AsyncMock
from dsm_schedule_contacts import read_contact, enrich


class ContactsTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_client_phone_works_without_linked_offer(self):
        native={'code':'APP-1','carNumber':'B01TST','clientId':'20','clientPhone':'0722000000'}
        with patch('dsm_booking_reconciliation.read_appointment',AsyncMock(return_value=native)):
            self.assertEqual((await read_contact('1','B01TST','APP-1'))['phone'],'40722000000')
            with self.assertRaises(ValueError):
                await read_contact('1','B01TST','APP-2')

    async def test_same_plate_different_client_or_ambiguous_numbers_do_not_supply_phone(self):
        native={'code':'APP-1','carNumber':'B01TST','clientId':'20'}
        with patch('dsm_booking_reconciliation.read_appointment',AsyncMock(return_value=native)),patch('dsm_pre_reception.call',AsyncMock(return_value={'contact_id':'99','mobile':[{'val':'0722000000'}]})):
            with self.assertRaises(ValueError):
                await read_contact('1','B01TST','APP-1')

    async def test_multi_day_import_reads_contact_once_and_reports_ambiguity(self):
        rows=[{'dsm_native_appointment_id':'1','dsm_appointment_id':'APP-1@'+day,'registration':'B01TST'} for day in ['2026-12-16','2026-12-17']]
        with patch('dsm_schedule_contacts.read_contact',AsyncMock(return_value={'phone':'40722000000','customer_name':'Test'})) as fetch:
            self.assertEqual(await enrich(rows),[])
            fetch.assert_awaited_once()
            self.assertTrue(all(r['phone']=='40722000000' for r in rows))
        with patch('dsm_schedule_contacts.read_contact',AsyncMock(side_effect=ValueError())):
            warnings=await enrich(rows)
            self.assertEqual(len(warnings),2)
            self.assertTrue(all(r['contact_resolution']=='blocked' for r in rows))
