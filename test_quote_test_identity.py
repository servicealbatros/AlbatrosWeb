import unittest
from quote_test_identity import technical_identity,hints
from autototal_request_worker import _select_vehicle_type,_decoded_drivetrain

class IdentityTests(unittest.TestCase):
    def test_model_range_is_not_a_drivetrain_fact(self):
        self.assertIsNone(_decoded_drivetrain('Golf/Variant/4Motion'))
        self.assertIsNone(_decoded_drivetrain(''))
        self.assertEqual(_decoded_drivetrain('FWD'),'4x2')
        self.assertEqual(_decoded_drivetrain('4Motion'),'4x4')
    def test_unique_exact_engine_does_not_require_a_redundant_power_value(self):
        rows=[dict(typeIdField=1,typeDetailsField=[dict(addInfoKeyIdField=-4,addInfoKeyValueField='ABC')]),dict(typeIdField=2,typeDetailsField=[dict(addInfoKeyIdField=-4,addInfoKeyValueField='XYZ')])]
        self.assertEqual(_select_vehicle_type(rows,'','ABC','',None)['typeIdField'],1)
        rows[1]['typeDetailsField'][0]['addInfoKeyValueField']='ABC'
        self.assertIsNone(_select_vehicle_type(rows,'','ABC','',None))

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
