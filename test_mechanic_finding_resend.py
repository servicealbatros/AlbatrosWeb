import gc
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from scheduler import init_scheduler_db
from vehicle_ready import connection
from mechanic_findings import schema,resend,listing


class ResendTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup);self.addCleanup(gc.collect)
        self.db=Path(self.tmp.name)/'test.db';init_scheduler_db(self.db)
        with connection(self.db) as c:
            schema(c)
            c.execute("INSERT INTO scheduler_appointments(id,start_at,end_at,status,registration,phone,operations,estimated_hours) VALUES(1,'2026-12-16T08:30','2026-12-16T09:30','finalizat','PH22NFO','0700000002','Diagnoză',1)")
            c.execute("INSERT INTO mechanic_findings(id,source_message_id,technician_id,sender,original_text,finding_text,appointment_id,status,recipient_phone,customer_message,meta_id,sent_at) VALUES(1,1,1,'test','Original mecanic','termostat si modul abs',1,'sent','0700000001','Prima versiune','first-meta','2026-12-16 15:53:30')")
        self.sender=AsyncMock(return_value={'messages':[{'id':'second-meta'}],'delivery_status':'accepted_by_meta'})
        self.data={'request_key':'a'*32,'resend_confirmed':True,'message':'Formulare nouă','phone':'0700000099'}

    async def test_explicit_resend_preserves_first_message_and_uses_same_recipient_once(self):
        result=await resend(self.db,1,self.data,'user-approved',self.sender,str)
        self.assertTrue(result['ok'])
        self.assertEqual(self.sender.await_args.args[0],'0700000001')
        again=await resend(self.db,1,self.data,'user-approved',self.sender,str)
        self.assertTrue(again['already_sent']);self.sender.assert_awaited_once()
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT customer_message,meta_id FROM mechanic_findings WHERE id=1').fetchone(),('Prima versiune','first-meta'))
            self.assertEqual(c.execute('SELECT customer_message,status,meta_id FROM mechanic_finding_resends').fetchone(),('Formulare nouă','sent','second-meta'))

    async def test_unconfirmed_or_uncertain_resend_never_sends_twice(self):
        with self.assertRaises(ValueError):
            await resend(self.db,1,{**self.data,'resend_confirmed':False},'user',self.sender,str)
        self.sender.assert_not_awaited();self.sender.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):await resend(self.db,1,self.data,'user',self.sender,str)
        with self.assertRaises(ValueError):await resend(self.db,1,self.data,'user',self.sender,str)
        self.sender.assert_awaited_once()
