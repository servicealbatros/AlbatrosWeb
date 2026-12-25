import unittest
from quote_test_dsm import native_power_unit
class PowerUnits(unittest.TestCase):
    def label(self,label):return dict(field='car_horsepower',label=label,source='DSM transaction view car form')
    def test_unit_comes_from_native_label_not_the_legacy_field_name(self):
        self.assertEqual(native_power_unit([self.label('Putere (kW)')]),'kW')
        self.assertEqual(native_power_unit([self.label('Putere (CP)')]),'horsepower')
        self.assertIsNone(native_power_unit([self.label('Putere')]))
        self.assertIsNone(native_power_unit([dict(field='car_horsepower',label='kW')]))
    def test_ambiguous_units_remain_unconfirmed(self):
        self.assertIsNone(native_power_unit([self.label('Putere kW / CP')]))
        self.assertIsNone(native_power_unit([self.label('kW'),self.label('CP')]))
