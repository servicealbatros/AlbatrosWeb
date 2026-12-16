import ast
import gc
import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo
from scheduler import init_scheduler_db
from vehicle_ready import connection
import mechanic_findings as findings


class FindingsTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(gc.collect)
        self.db = Path(self.tmp.name)/'findings.db'
        init_scheduler_db(self.db)
        self.day = datetime.now(ZoneInfo('Europe/Bucharest')).date().isoformat()
        with connection(self.db) as c:
            c.execute("INSERT INTO scheduler_technicians(id,name,phone) VALUES(1,'Mecanic test','0700000000')")
            c.executemany('''INSERT INTO scheduler_appointments
                (id,technician_id,start_at,end_at,status,registration,phone,job_number,operations,estimated_hours)
                VALUES(?,1,?,?,'in_lucru',?,'0700000001',?,'Diagnoză',1)''',
                [(1,self.day+'T08:30',self.day+'T09:30','B01TST','APP-1'),
                 (2,self.day+'T10:30',self.day+'T11:30','B02TST','APP-2')])
        self.sender = AsyncMock(return_value={'messages':[{'id':'test-meta'}],'delivery_status':'accepted_by_meta'})

    def source(self,body='B01TST CONSTATARE: Plăcuțe uzate.',appointment=1):
        with connection(self.db) as c:
            return c.execute('''INSERT INTO scheduler_mechanic_messages
                (technician_id,appointment_id,sender,message,action,status)
                VALUES(1,?,'0700000000',?,'finding','needs_review')''',(appointment,body)).lastrowid

    def receive(self,appointment=1):
        text='B01TST CONSTATARE: Plăcuțe uzate.'
        return findings.receive(self.db,1,'0700000000',text,'Plăcuțe uzate.',self.source(text,appointment),appointment)

    def data(self,**changes):
        return dict({'reviewed':True,'appointment_id':1,'phone':'0700000001','message':'Constatare verificată: plăcuțe uzate.'},**changes)

    async def test_only_reviewed_manual_send_preserves_original_and_final_history(self):
        ident=self.receive()
        self.sender.assert_not_awaited()
        for reviewed in [False,1,'true',None]:
            with self.assertRaises(ValueError):
                await findings.send(self.db,ident,self.data(reviewed=reviewed),'reception',self.sender,str)
        self.sender.assert_not_awaited()
        result=await findings.send(self.db,ident,self.data(),'reception',self.sender,str)
        self.assertEqual(result['delivery_status'],'accepted_by_meta')
        row=findings.listing(self.db)['rows'][0]
        self.assertEqual(row['original_text'],'B01TST CONSTATARE: Plăcuțe uzate.')
        self.assertEqual(row['customer_message'],self.data()['message'])
        self.assertEqual(row['reviewed_by'],'reception')
        self.assertTrue(row['reviewed_at'])
        self.assertEqual(row['status'],'sent')
        self.assertEqual(self.sender.await_args.kwargs['case_id'],f'finding:{ident}')
        self.assertEqual(self.sender.await_args.kwargs['subject'],'autovehiculul B01TST')
        with self.assertRaises(ValueError):
            await findings.send(self.db,ident,self.data(),'reception',self.sender,str)
        self.sender.assert_awaited_once()

    async def test_wrong_vehicle_and_unassigned_findings_cannot_be_forwarded_implicitly(self):
        ident=self.receive()
        with self.assertRaises(ValueError):
            await findings.send(self.db,ident,self.data(appointment_id=2),'reception',self.sender,str)
        unassigned=self.receive(None)
        with self.assertRaises(ValueError):
            await findings.send(self.db,unassigned,self.data(appointment_id=None),'reception',self.sender,str)
        self.sender.assert_not_awaited()

    async def test_uncertain_send_requires_review_without_automatic_retry(self):
        ident=self.receive()
        self.sender.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):
            await findings.send(self.db,ident,self.data(),'reception',self.sender,str)
        self.assertEqual(findings.listing(self.db)['rows'][0]['status'],'needs_review')
        with self.assertRaises(ValueError):
            await findings.send(self.db,ident,self.data(),'reception',self.sender,str)
        self.sender.assert_awaited_once()

    async def test_unapproved_template_keeps_finding_available_for_manual_review(self):
        class PreflightRefusal(Exception):
            status_code=409
        ident=self.receive()
        self.sender.side_effect=PreflightRefusal()
        with self.assertRaises(PreflightRefusal):
            await findings.send(self.db,ident,self.data(),'reception',self.sender,str)
        self.assertEqual(findings.listing(self.db)['rows'][0]['status'],'pending_review')

    async def test_retry_requires_explicit_absence_check_and_never_resets_sent_messages(self):
        ident=self.receive()
        with connection(self.db) as c:
            c.execute("UPDATE mechanic_findings SET status='needs_review' WHERE id=?",(ident,))
        for value in [False,1,'true',None]:
            with self.assertRaises(ValueError):
                findings.retry(self.db,ident,{'confirmed_not_sent':value},'reception')
        findings.retry(self.db,ident,{'confirmed_not_sent':True},'reception')
        self.sender.assert_not_awaited()
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM mechanic_finding_retries').fetchone()[0],1)
        await findings.send(self.db,ident,self.data(),'reception',self.sender,str)
        with self.assertRaises(ValueError):
            findings.retry(self.db,ident,{'confirmed_not_sent':True},'reception')

    async def test_constatare_with_ready_and_delay_words_never_changes_schedule(self):
        tree=ast.parse(Path('app.py').read_text(encoding='utf-8-sig'))
        fn=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='_route_mechanic_message')
        ack=AsyncMock()
        ns={'_normalize_text':lambda x:x.lower(),'_extract_mechanic_job_reference':lambda x:None,
            '_is_beta_test_phone':lambda x:False,'_technician_for_sender':lambda x:{'id':1,'name':'Test'},
            '_extract_plate':lambda x:'B01TST','_appointment_matches_reference':lambda r,ref:r['job_number']==ref,
            'DB_PATH':self.db,'closing':closing,'sqlite3':sqlite3,'re':re,
            '_record_mechanic_message':lambda tech,sender,body,appt,action,status:self.source(body,appt),
            '_log_mechanic_message_for_request':lambda *args:None,'_log_conversation':lambda *args:None,
            'send_whatsapp_text':ack}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'app.py','exec'),ns)
        body='B01TST CONSTATARE: Diagnoza este gata; este necesară o întârziere pentru piese.'
        self.assertTrue(await ns['_route_mechanic_message']('0700000000',body))
        row=findings.listing(self.db)['rows'][0]
        self.assertEqual(row['appointment_id'],1)
        self.assertEqual(row['original_text'],body)
        self.assertEqual(row['status'],'pending_review')
        with connection(self.db) as c:
            self.assertEqual(c.execute('SELECT status FROM scheduler_appointments WHERE id=1').fetchone()[0],'in_lucru')
        ack.assert_awaited_once()
        self.assertEqual(ack.await_args.args[0],'0700000000')
        self.sender.assert_not_awaited()

    async def test_ambiguous_plate_stays_unassigned(self):
        self.receive()
        with connection(self.db) as c:
            c.row_factory=sqlite3.Row
            c.execute("UPDATE scheduler_appointments SET registration='B01TST' WHERE id=2")
            result=findings.resolve(c,1,None,'B01TST',lambda r,ref:r['job_number']==ref)
            self.assertIsNone(result)
        self.assertEqual(findings.finding_text('APP-1 CONSTATARE: Text\ncu detalii.'),'Text\ncu detalii.')
        self.assertIsNone(findings.finding_text('APP-1 GATA'))

    async def test_preview_uses_professional_wording_without_rewriting_sent_history(self):
        ident=self.receive()
        with connection(self.db) as c:
            c.execute("UPDATE mechanic_findings SET finding_text='termostat si modul abs' WHERE id=?",(ident,))
        preview=findings.preview(self.db,ident,1)['message']
        self.assertIn('sunt necesare termostatul și modulul ABS.',preview)
        with self.assertRaises(ValueError):
            findings.preview(self.db,ident,2)
        await findings.send(self.db,ident,self.data(),'reception',self.sender,str)
        self.assertEqual(findings.listing(self.db)['rows'][0]['customer_message'],self.data()['message'])
