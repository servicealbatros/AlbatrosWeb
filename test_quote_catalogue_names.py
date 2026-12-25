import unittest
from autototal_request_worker import _find_category,_catalogue_choice,_catalogue_name

class CatalogueNames(unittest.TestCase):
    def test_accents_and_romanian_connectors_do_not_erase_components(self):
        tree=[dict(i='brakes',c=[dict(i='discs',t='Disc de frână')])]
        self.assertEqual(_find_category(tree,'disc frana'),('brakes','discs'))
        self.assertEqual(_catalogue_name('Șurub de golire'),'surubgolire')
        self.assertEqual(_catalogue_choice([('7','Filtru de ulei')],'filtru ulei'),'7')

    def test_exact_component_beats_related_gasket_and_duplicate_ids_block(self):
        rows=[('gasket','Garnitură termostat'),('part','Termostat, lichid de răcire')]
        self.assertEqual(_catalogue_choice(rows,'termostat'),'part')
        self.assertIsNone(_catalogue_choice([('1','Disc de frână'),('2','Disc frana')],'disc frana'))

    def test_source_generic_group_is_selected_without_stock_or_history(self):
        rows=[('7','Filtru de ulei'),('8','Filtru aer')]
        self.assertEqual(_catalogue_choice(rows,'filtru ulei'),'7')
        self.assertIsNone(_catalogue_choice(rows,'filtru habitaclu'))
