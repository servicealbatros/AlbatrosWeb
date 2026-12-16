import gc
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import database
from scheduler import init_scheduler_db
from mechanic_findings import schema
from vehicle_ready import connection
from finding_quote_requests import request_quote,wants_quote


from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
import ast
import asyncio


class ReplyContextTests(IsolatedAsyncioTestCase):
    async def test_whatsapp_quote_context_survives_buffering(self):
        tree=ast.parse(Path('app.py').read_text(encoding='utf-8-sig'))
        functions=[n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name in {'queue_whatsapp_text','_flush_sender_buffer'}]
        route=AsyncMock()
        ns={'asyncio':asyncio,'WHATSAPP_BUFFER_SECONDS':0,'_message_buffer_by_sender':{},
            '_message_reply_context_by_sender':{},'_buffer_task_by_sender':{},'_buffer_processing_senders':set(),
            '_route_buffered_message':route,'_spawn_whatsapp_task':lambda task,**kwargs:asyncio.create_task(task),
            'send_whatsapp_text':AsyncMock()}
        exec(compile(ast.Module(body=functions,type_ignores=[]),'app.py','exec'),ns)
        await ns['queue_whatsapp_text']('phone','Doresc ofertă',reply_to='quoted-meta')
        await asyncio.sleep(.02)
        route.assert_awaited_once_with('phone','Doresc ofertă',reply_to='quoted-meta')


class QuoteRequestsTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.addCleanup(gc.collect)
        self.db=Path(self.tmp.name)/'test.db'
        with patch.object(database,'DB_PATH',self.db):database.init_db()
        init_scheduler_db(self.db)
        with connection(self.db) as c:
            schema(c)
            for ident,plate in [(1,'B01TST'),(2,'B02TST')]:
                c.execute("INSERT INTO scheduler_appointments(id,start_at,end_at,status,registration,phone,operations,estimated_hours) VALUES(?,'2026-12-16T08:30','2026-12-16T09:30','in_lucru',?,'0700000001','Diagnoză',1)",(ident,plate))
            c.execute("INSERT INTO mechanic_findings(id,source_message_id,technician_id,sender,original_text,finding_text,appointment_id,status,recipient_phone,customer_message,meta_id,sent_at) VALUES(1,1,1,'mechanic','Original','termostat',1,'sent','40700000001','Constatare B01TST: termostat','meta-1',CURRENT_TIMESTAMP)")

    def add_second(self):
        with connection(self.db) as c:
            c.execute("INSERT INTO mechanic_findings(id,source_message_id,technician_id,sender,original_text,finding_text,appointment_id,status,recipient_phone,customer_message,meta_id,sent_at) VALUES(2,2,1,'mechanic','Original','ABS',2,'sent','40700000001','Constatare B02TST: ABS','meta-2',CURRENT_TIMESTAMP)")

    def test_exact_reply_creates_one_new_request_without_booking_or_robot_job(self):
        result=request_quote(self.db,'40700000001','Doresc ofertă','meta-1')
        self.assertTrue(result['created'])
        with connection(self.db) as c:
            row=c.execute('SELECT status,registration,symptom,source FROM service_requests WHERE id=?',(result['request_id'],)).fetchone()
            self.assertEqual(row,('nou','B01TST','Cerere de ofertă pentru constatarea #1:\nConstatare B01TST: termostat','whatsapp_mechanic_finding'))
            self.assertEqual(c.execute('SELECT COUNT(*) FROM scheduler_appointments').fetchone()[0],2)
        again=request_quote(self.db,'0700000001','Doresc ofertă','meta-1')
        self.assertFalse(again['created']);self.assertEqual(again['request_id'],result['request_id'])

    def test_multiple_cars_require_reply_or_registration_and_sender_must_match(self):
        self.add_second()
        self.assertTrue(request_quote(self.db,'40700000001','Doresc ofertă')['clarify'])
        self.assertIsNone(request_quote(self.db,'40700000002','Doresc ofertă','meta-1'))
        result=request_quote(self.db,'40700000001','Doresc ofertă B02TST')
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT registration FROM service_requests WHERE id=?',(result['request_id'],)).fetchone()[0],'B02TST')
        self.assertTrue(request_quote(self.db,'40700000001','Doresc ofertă','__ambiguous__')['clarify'])

    def test_reply_to_resend_links_same_finding_and_does_not_duplicate_request(self):
        with connection(self.db) as c:
            c.execute("INSERT INTO mechanic_finding_resends(id,finding_id,actor,recipient_phone,customer_message,status,meta_id) VALUES('resend',1,'reception','40700000001','Nou','sent','meta-resend')")
        result=request_quote(self.db,'40700000001','Doresc ofertă','meta-resend')
        self.assertEqual(request_quote(self.db,'40700000001','Vreau o ofertă','meta-1')['request_id'],result['request_id'])

    def test_other_messages_and_refusals_do_not_become_quote_requests(self):
        for text in ['Da','Accept oferta','Am primit oferta','Nu doresc ofertă','Nu mai vreau oferta']:
            self.assertFalse(wants_quote(text))
            self.assertIsNone(request_quote(self.db,'40700000001',text,'meta-1'))
