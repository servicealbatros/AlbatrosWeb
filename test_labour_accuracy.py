import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from labour_benchmark_cases import CASES
from labour_result_policy import structured
import technician_request_worker_v6_time_parse_fix as worker


def source(wanted,found,**extra):
    return dict(status='ready',source='Catalogue',detected_operations=[dict(id=i) for i in wanted],
                resolved_operations=[dict(id=i,technical_hours=v,haynes_operation=i) for i,v in found.items()],**extra)


class LabourAccuracyTests(unittest.TestCase):
    def test_customer_phrasings_preserve_exact_work_scope(self):
        for case in CASES:
            with self.subTest(text=case['text']):
                self.assertEqual({r['id'] for r in worker.detect_operations(case['text'])},set(case['expected']))

    def test_wrong_component_and_axle_rejected_before_ranking(self):
        cases=[('thermostat','Senzor temperatura termostat inlocuire'),
               ('water_pump','Pompa de combustibil inlocuire'),
               ('alternator','Curea alternator inlocuire'),
               ('clutch','Cilindru ambreiaj inlocuire'),
               ('wheel_bearing_front','Rulment sarcina amortizor fata inlocuire'),
               ('brake_discs_front','Discuri frana spate inlocuire'),
               ('spring_front','Arc suspensie spate inlocuire'),
               ('brake_shoes_rear','Saboti frana de parcare spate inlocuire'),
               ('cabin_filter','Filtru de particule inlocuire')]
        cases += [('clutch','Levier debreiere - ambreiaj inlocuire'),
                  ('radiator','Senzor temperatura lichid de racire (pe radiator) inlocuire'),
                  ('battery','Baterie telecomanda inlocuire'),
                  ('axial_tie_rod','Caseta de directie inlocuire'),
                  ('tie_rod','Bara transversala de directie stanga inlocuire'),
                  ('ball_joint_front','Brat de suspensie axa fata stanga inlocuire'),
                  ('coolant','Vas de expansiune lichid de racire inlocuire'),
                  ('brake_caliper_front','Suport etrier de frana axa fata stanga inlocuire')]
        for ident,text in cases:
            with self.subTest(ident=ident,text=text):
                self.assertFalse(worker.tecrmi_row_matches_request(dict(id=ident),text))

    def test_partial_sources_can_complete_each_other_per_operation(self):
        h=source(['thermostat','coolant'],{'thermostat':1});h['status']='needs_verification'
        t=source(['thermostat','coolant'],{'coolant':.5});t['status']='needs_verification'
        r=structured(h,t)
        self.assertEqual(r['status'],'ready');self.assertEqual(r['technical_hours'],1.5)

    def test_missing_operation_never_reports_ready(self):
        r=structured(source(['thermostat','coolant'],{'thermostat':1}),{})
        self.assertEqual(r['status'],'needs_verification')
        self.assertEqual(r['unresolved_operations'],[dict(id='coolant')])

    def test_nonfinite_negative_and_unexplained_zero_are_not_catalogue_times(self):
        for invalid in [float('nan'),float('inf'),-1,0,'invalid']:
            with self.subTest(value=invalid):
                r=structured(source(['thermostat'],{'thermostat':invalid}),{})
                self.assertEqual(r['status'],'needs_verification');self.assertEqual(r['technical_hours'],0)

    def test_included_operation_requires_resolved_parent(self):
        h=source(['engine_oil','oil_filter'],{'engine_oil':.6,'oil_filter':0})
        h['resolved_operations'][1]['included_in']='engine_oil'
        self.assertEqual(structured(h,{})['technical_hours'],.6)
        h['resolved_operations']=h['resolved_operations'][1:]
        self.assertEqual(structured(h,{})['status'],'needs_verification')

    def test_larger_valid_time_selected_without_double_billing_oil_filter(self):
        h=source(['engine_oil','oil_filter'],{'engine_oil':.5,'oil_filter':.4})
        t=source(['engine_oil','oil_filter'],{'engine_oil':.6,'oil_filter':.5})
        self.assertEqual(structured(h,t)['technical_hours'],.6)

    def test_worker_cannot_publish_incomplete_or_invalid_result_as_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'result.json'
            for value in [float('nan'),-1,0]:
                worker._save_ready_labour(path,1,'TESTVIN','Termostat',[dict(id='thermostat')],
                                         [dict(id='thermostat',technical_hours=value,haynes_operation='Termostat')],'Catalogue')
                self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['status'],'needs_verification')

    def test_history_does_not_cross_vins_or_hide_additional_work(self):
        import app
        job=dict(request_id=1,vin='OLDVIN',customer_request='Schimb ulei motor',
                 dsm_history_labors=[dict(name='Inlocuire ulei motor',hours=.5)])
        for row in [dict(id=1,vin='NEWVIN',symptom='Schimb ulei motor'),
                    dict(id=1,vin='OLDVIN',symptom='Schimb ulei motor si ambreiaj')]:
            with patch.object(app,'_load_robot_jobs',return_value=[job]),patch.object(app,'_request_by_id',return_value=row):
                self.assertIsNone(app._dsm_history_labour_fallback(1))


if __name__=='__main__':unittest.main()
