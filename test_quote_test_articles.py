import unittest
from quote_test_articles import articles,enrich

class ArticleTests(unittest.TestCase):
    def test_native_identity_does_not_promote_stock_to_required_quantity(self):
        rows=articles({'result':{'articles':{'a_1':{'anr':'00-X','brand':'MANN','articleName':'Filter','qty':12,'bqty':4,'q_qty':8}}}},'/car/getArticles')
        p=enrich(dict(manufacturer_ref='00X',brand='MANN',quantity=1),rows)
        self.assertEqual(p['structured_identity_status'],'verified')
        self.assertEqual(p['manufacturer_ref'],'00-X')
        self.assertIsNone(p['native_article']['required_quantity'])
        self.assertEqual(p['quantity_source'],'unconfirmed_default')
        self.assertEqual(enrich(dict(manufacturer_ref='00X',brand='BOSCH'),rows)['structured_identity_status'],'not_matched')
