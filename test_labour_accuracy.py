import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from labour_benchmark_cases import CASES
from labour_result_policy import structured
import technician_request_worker_v6_time_parse_fix as worker
from unittest.mock import AsyncMock


def source(wanted,found,**extra):
    return dict(status='ready',source='Catalogue',detected_operations=[dict(id=i) for i in wanted],
                resolved_operations=[dict(id=i,technical_hours=v,haynes_operation=i) for i,v in found.items()],**extra)


class LabourAccuracyTests(unittest.TestCase):
    def test_native_authentication_is_allowed_while_supplier_writes_are_blocked(self):
        from types import SimpleNamespace
        from intercars_labour import catalogue_request_allowed
        self.assertTrue(catalogue_request_allowed(SimpleNamespace(method='POST',url='https://auth-proxy.intercars.eu/oauth2/token')))
        for url in ['https://ro.e-cat.intercars.eu/ro/cart/add','https://ro.e-cat.intercars.eu/ro/create-maintenance-offer',
                    'https://auth-proxy.intercars.eu/orders','https://unrelated.invalid/oauth2/token']:
            self.assertFalse(catalogue_request_allowed(SimpleNamespace(method='POST',url=url)))

    def test_intercars_mode_never_uses_supplier_quote_creation_or_unrelated_haynes_tab(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'result.json'
            argv=['worker','1','TESTVIN','Schimb termostat',str(path),str(Path(folder)/'parts.json'),'--intercars']
            with patch.object(worker.sys,'argv',argv), \
                 patch('intercars_labour.read_times',AsyncMock(return_value=dict(status='unavailable',message='Acces de verificat'))), \
                 patch.object(worker,'intercars_revision_maintenance') as create, \
                 patch.object(worker,'sync_playwright') as external:
                worker.main()
            create.assert_not_called();external.assert_not_called()
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['status'],'unavailable')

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
        cases += [('radiator','Radiator pentru racirea aerului de alimentare inlocuire'),
                  ('coolant','Continut de antigel in lichidul de racire verificare'),
                  ('water_pump','Pompa de apa verificare'),
                  ('clutch','Ambreiaj reglare')]
        cases += [('spring_rear','Set de senzori pentru asistentul de parcare spate inlocuire'),
                  ('spring_front','Set senzori parcare fata inlocuire'),
                  ('spring_rear','Arc saboti frana spate inlocuire'),
                  ('wheel_alignment_rear','Far spate reglaj'),
                  ('wheel_alignment_front','Senzor unghi directie punte fata reglare')]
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

    def test_single_wheel_is_not_priced_as_a_pair(self):
        for text,description in [('Rulment roata spate','Unitate butuc rulment de roata punte spate ambele laturi inlocuire'),
                                 ('Etrier spate','Etrier frana punte spate ambele laturi inlocuire')]:
            operation=worker.detect_operations(text)[0]
            self.assertFalse(worker.tecrmi_row_matches_request(operation,description))
        pair=worker.detect_operations('Rulmenti roata spate')[0]
        self.assertTrue(worker.tecrmi_row_matches_request(pair,'Unitate butuc rulment de roata punte spate ambele laturi inlocuire'))
        right=worker.detect_operations('Etrier dreapta fata')[0]
        self.assertFalse(worker.tecrmi_row_matches_request(right,'Etrier frana axa fata stanga inlocuire'))
        self.assertTrue(worker.tecrmi_row_matches_request(right,'Etrier frana axa fata dreapta inlocuire'))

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

    def test_water_pump_requires_its_own_time_unless_catalogue_explicitly_includes_it(self):
        h=source(['timing_belt','water_pump'],{'timing_belt':3,'water_pump':1})
        h['resolved_operations'][0]['haynes_operation']='Set curea de distributie inlocuire'
        self.assertEqual(structured(h,{})['technical_hours'],4)
        h['resolved_operations'][0]['haynes_operation']='Set curea de distributie si pompa de apa inlocuire'
        self.assertEqual(structured(h,{})['technical_hours'],3)
        h['resolved_operations'][0]['haynes_operation']='Set curea de distributie fara pompa de apa inlocuire'
        self.assertEqual(structured(h,{})['technical_hours'],4)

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


class InterCarsRowsTests(unittest.IsolatedAsyncioTestCase):
    async def test_adjacent_operations_do_not_borrow_each_others_time(self):
        from playwright.async_api import async_playwright
        from intercars_labour import ROWS_JS,resolve
        async with async_playwright() as p:
            browser=await p.chromium.launch()
            try:
                page=await browser.new_page()
                await page.set_content('<table><tr><td>Înlocuire termostat</td><td>+ 0,50</td></tr>'
                                       '<tr><td>Înlocuire radiator răcire</td><td>+ 2,10</td></tr></table>')
                snapshot=await page.evaluate(ROWS_JS)
                r=resolve(worker.detect_operations('Schimb termostat'),snapshot)
                self.assertEqual(r['unresolved'],[])
                self.assertEqual(r['resolved'][0]['technical_hours'],.5)
                self.assertEqual(len(snapshot),2)
            finally:await browser.close()

    async def test_wrong_identity_never_opens_supplier(self):
        from intercars_labour import read_times
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);identity=root/'identity.json'
            identity.write_text(json.dumps(dict(request_id=1,vin='OTHER',vehicle=dict(autototal_type_id='123'))))
            with patch('playwright.async_api.async_playwright') as browser:
                result=await read_times(1,'TESTVIN',worker.detect_operations('Termostat'),root/'parts.json',identity)
            browser.assert_not_called();self.assertEqual(result['status'],'needs_vehicle_data')


if __name__=='__main__':unittest.main()
