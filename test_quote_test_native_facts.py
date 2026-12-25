import unittest
from quote_test_native_facts import sanitize

class FactsTests(unittest.TestCase):
    def test_native_facts_preserve_technical_evidence_but_never_credentials_or_vin(self):
        value=dict(td_catalog={'typeIdField':123,'name':'2.0 TDI'},lx_catalog=[dict(ssd='SECRET',attributes={'engine':{'value':'ABC'}})],
                   authorization='SECRET',cookie='SECRET',vin='WVWZZZ1KZ6W000001',text='VIN WVWZZZ1KZ6W000001')
        result=sanitize(value)
        self.assertNotIn('SECRET',str(result));self.assertNotIn('WVWZZZ1KZ6W000001',str(result))
        self.assertEqual(result['td_catalog']['typeIdField'],123)
        self.assertEqual(result['lx_catalog'][0]['attributes']['engine']['value'],'ABC')
