import unittest
from quote_test_identity import technical_identity,hints
from autototal_request_worker import _select_vehicle_type

class IdentityTests(unittest.TestCase):
    def test_native_facts_are_allowlisted_and_unknown_power_unit_rejected(self):
        value=technical_identity(dict(source='DSM /special/car/get_car',year=2015,engine_or_variant='N47',power_kw=150,parts=['SECRET'],customer_name='SECRET'))
        self.assertEqual(value['year'],2015)
        self.assertNotIn('power_kw',value)
        self.assertNotIn('SECRET',str(value))
        self.assertEqual(hints(dict(vin='TEST',vehicle='BMW X1',technical_identity=value))['engine_or_variant'],'N47')

    def test_tied_distinct_types_remain_ambiguous(self):
        rows=[dict(typeIdField=1,typeNameField='320'),dict(typeIdField=2,typeNameField='320')]
        self.assertIsNone(_select_vehicle_type(rows,'320','','',None))

    def test_list_of_dsm_engines_is_not_an_exact_engine(self):
        v=hints(dict(vin='TEST',vehicle='BMW X1',technical_identity={'source':'DSM /special/car/get_car','engine_or_variant':'N47/N57'}))
        self.assertNotIn('engine_or_variant',v)
        self.assertEqual(v['dsm_engine_candidates'],'N47/N57')
