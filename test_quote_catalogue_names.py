import unittest
from autototal_request_worker import _find_category,_catalogue_choice,_catalogue_name,_primary_component_title

class CatalogueNames(unittest.TestCase):
    def test_nested_brake_components_are_not_lost_to_a_shallower_wear_sensor(self):
        tree=[dict(i='brakes',c=[dict(i='wear',t='Indicator de uzura placute frana'),dict(i='disc-brake',t='Frana disc',c=[dict(i='discs',t='Disc frana'),dict(i='pads',t='Set placute frana')])])]
        self.assertEqual(_find_category(tree,'disc frana'),('brakes','discs'))
        self.assertEqual(_find_category(tree,'placute frana'),('brakes','pads'))
        tree.append(dict(i='duplicate-parent',c=[dict(i='pads',t='Set placute frana')]))
        self.assertEqual(_find_category(tree,'placute frana'),('brakes','pads'))

    def test_primary_pad_or_disc_is_distinct_from_its_named_accessory(self):
        self.assertFalse(_primary_component_title('plăcuțe frână față','TEXTAR X | SENZOR UZURA PLACUTE FRANA'))
        self.assertTrue(_primary_component_title('plăcuțe frână față','TEXTAR Y | SET PLACUTE FRANA CU SENZOR'))
        self.assertFalse(_primary_component_title('discuri frână față','SURUB DISC FRANA'))
        self.assertTrue(_primary_component_title('discuri frână față','DISC FRANA VENTILAT'))

    def test_direct_filter_path_remains_canonical_over_a_deeper_taxonomy_alias(self):
        tree=[dict(i='filters',c=[dict(i='oil',t='Filtru ulei')]),dict(i='engine',c=[dict(i='lubrication',t='Lubrifiere',c=[dict(i='oil-alias',t='Filtru ulei')])])]
        self.assertEqual(_find_category(tree,'filtru ulei'),('filters','oil'))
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
