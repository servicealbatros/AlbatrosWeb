import unittest
from quote_test_dsm import native_power_unit,confirmed_power_identity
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
    def test_workshop_confirmation_maps_the_native_value_without_conversion(self):
        d=dict(technical_identity={'source':'DSM /special/car/get_car'},native_vehicle_fact_fields={'car_horsepower':'147.00'})
        result=confirmed_power_identity(d)
        self.assertEqual(result['technical_identity']['power_kw'],147)
        self.assertEqual(result['technical_identity']['power_unit'],'kW')
        self.assertEqual(result['power_unit_status'],'workshop_confirmed_kW')
    def test_contradictory_native_unit_is_not_silently_overridden(self):
        d=dict(technical_identity={'source':'DSM /special/car/get_car'},native_vehicle_fact_fields={'car_horsepower':'147.00'},native_power_field_labels=[self.label('Putere CP')])
        result=confirmed_power_identity(d)
        self.assertNotIn('power_kw',result['technical_identity'])
        self.assertIn('conflicts',result['power_unit_status'])
    def test_missing_and_invalid_power_do_not_become_a_default(self):
        for value in (None,'',0,-1,'bad',True,150.5):
            d=dict(technical_identity={'source':'DSM /special/car/get_car'},native_vehicle_fact_fields={'car_horsepower':value})
            self.assertNotIn('power_kw',confirmed_power_identity(d)['technical_identity'])
