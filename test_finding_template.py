import ast
import asyncio
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from fastapi import HTTPException


def load(name,namespace):
    tree=ast.parse(Path('app.py').read_text(encoding='utf-8-sig'))
    fn=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name==name)
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'app.py','exec'),namespace)
    return namespace[name]


class TemplateTests(IsolatedAsyncioTestCase):
    async def test_unapproved_template_is_refused_before_sending(self):
        response=SimpleNamespace(status_code=200,json=lambda:{'data':[{'name':'finding','language':'ro','status':'PENDING'}]})
        client=SimpleNamespace(get=AsyncMock(return_value=response))
        context=AsyncMock();context.__aenter__.return_value=client
        ns={'os':os,'httpx':SimpleNamespace(AsyncClient=lambda **kwargs:context),
            'POLICY':SimpleNamespace(validate_url=Mock()),'HTTPException':HTTPException}
        fn=load('_require_approved_finding_template',ns)
        with patch.dict(os.environ,{'WHATSAPP_BUSINESS_ACCOUNT_ID':'test','WHATSAPP_ACCESS_TOKEN':'test','WHATSAPP_TEMPLATE_LANGUAGE':'ro'}):
            with self.assertRaises(HTTPException) as result:await fn('finding')
            self.assertEqual(result.exception.status_code,409)
            response.json=lambda:{'data':[{'name':'finding','language':'ro','status':'APPROVED'}]}
            await fn('finding')

    async def test_finding_uses_two_variables_and_other_updates_keep_three(self):
        template=AsyncMock(return_value={'messages':[{'id':'test'}]})
        check=AsyncMock()
        ns={'os':os,'_normalize_whatsapp_phone':str,'_has_open_whatsapp_window':lambda _:False,
            '_require_approved_finding_template':check,'send_whatsapp_template':template,
            'HTTPException':HTTPException,'WHATSAPP_DELIVERY_STATUS':{'test':{'status':'delivered'}},
            'time':time,'asyncio':asyncio}
        fn=load('send_whatsapp_notification',ns)
        with patch.dict(os.environ,{'WHATSAPP_TEMPLATE_MECHANIC_FINDING':'finding','WHATSAPP_TEMPLATE_DELAY':'delay'}):
            await fn('phone','full message',kind='mechanic_finding',recipient_name='Sorin',subject='PH22NFO',template_text='Core finding')
            template.assert_awaited_with('phone','finding',['Sorin','Core finding'])
            check.assert_awaited_once_with('finding')
            await fn('phone','delay message',kind='delay',recipient_name='Sorin',subject='programare')
            template.assert_awaited_with('phone','delay',['Sorin','programare','delay message'])
            check.assert_awaited_once()
