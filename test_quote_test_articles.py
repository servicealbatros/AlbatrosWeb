import unittest
from quote_test_articles import articles,enrich

class ArticleTests(unittest.TestCase):
    def test_native_manufacturer_title_is_not_the_component_description(self):
        value={'result':{'articles':{'a_1':{'anr':'00-X','brand':'BRAND','articleName':'BRAND 00-X','genericName':'SET PLACUTE FRANA'}}}}
        row=articles(value,'/car/getArticles')[0]
        self.assertEqual(row['name'],'SET PLACUTE FRANA')
        self.assertEqual(row['article_title'],'BRAND 00-X')
        self.assertEqual(row['source_fields']['name'],'genericName')
    def test_native_group_and_criteria_are_kept_without_using_stock_as_demand(self):
        value={'result':{'articles':{'a_1':{'anr':'00-X','brand':'BRAND','articleName':'Filter','rID':'a_1','qty':99}},'filters':{'a_1':[dict(f='position',i='front',l='Axa fata')]}}}
        r=articles(value,'/car/getArticles',dict(typeID='1',gID='7'))[0]
        self.assertEqual(r['source_generic_article_id'],'7')
        self.assertEqual(r['source_type_id'],'1')
        self.assertEqual(r['application_criteria'][0]['l'],'Axa fata')
        self.assertIsNone(r['required_quantity'])
    def test_native_identity_does_not_promote_stock_to_required_quantity(self):
        rows=articles({'result':{'articles':{'a_1':{'anr':'00-X','brand':'MANN','articleName':'Filter','qty':12,'bqty':4,'q_qty':8}}}},'/car/getArticles')
        p=enrich(dict(manufacturer_ref='00X',brand='MANN',quantity=1),rows)
        self.assertEqual(p['structured_identity_status'],'verified')
        self.assertEqual(p['manufacturer_ref'],'00-X')
        self.assertIsNone(p['native_article']['required_quantity'])
        self.assertEqual(p['quantity_source'],'unconfirmed_default')
        self.assertEqual(enrich(dict(manufacturer_ref='00X',brand='BOSCH'),rows)['structured_identity_status'],'not_matched')
