import unittest
from quote_test_identity import hints
from quote_scope_manifest import manifest
from quote_test_planner import plan
from quote_test_scope import family
from original_oil_policy import is_original_engine_oil

def operation(ref,description):return dict(reference=ref,description=description,path=[description])

class AccuracyRepairs(unittest.TestCase):
    def test_multiword_make_and_dsm_newlines_do_not_change_vehicle_identity(self):
        h=hints(dict(vin='SYNTHETIC',vehicle='LAND ROVER\r RANGE ROVER EVOQUE (LV)'))
        self.assertEqual(h['make'],'LAND ROVER');self.assertEqual(h['model'],'RANGE ROVER EVOQUE (LV)')
        self.assertEqual(hints(dict(vin='SYNTHETIC',vehicle='BMW\r X3 (F25)'))['make'],'BMW')

    def test_oil_after_filter_is_not_lost_by_flattening_plus(self):
        result=plan('filtru ulei + ulei',[operation('oil','Ulei de motor înlocuire'),operation('filter','Filtru de ulei înlocuire')])
        self.assertEqual({p['intent'] for p in result},{'engine_oil','oil_filter'})

    def test_gearbox_filter_context_never_becomes_an_engine_filter(self):
        for query in ('SCHIMB ULEI CV + FILTRU','schimb filtru ulei cutie viteze'):
            found={p['id'] for p in manifest(query)['operations']}
            self.assertIn('transmission_filter',found);self.assertNotIn('oil_filter',found)
        self.assertEqual(family('filtru ulei cutie viteze'),'transmission_filter')

    def test_haldex_oil_is_not_an_engine_oil_request(self):
        found={p['id'] for p in manifest('ULEI CUTIE VITEZE + ULEI HALDEX')['operations']}
        self.assertIn('haldex_oil',found);self.assertNotIn('engine_oil',found)

    def test_coolant_leak_does_not_select_concentration_check(self):
        row=operation('concentration','Conținut de antigel în lichidul de răcire verificare')
        result=plan('PIERDERI ANTIGEL',[row])
        self.assertFalse(any(p['reference']=='concentration' for p in result))
        leak=operation('leak','Sistem de răcire verificare etanșeitate')
        result=plan('PIERDERI ANTIGEL',[row,leak])
        self.assertTrue(any(p['reference']=='leak' for p in result))

    def test_engine_coolant_does_not_match_refrigerant_or_pressure_switch(self):
        rows=[operation('engine','Agent de răcire înlocuire'),operation('ac','Agent de răcire instalație de climatizare înlocuire'),operation('switch','Întrerupător manometric agent de răcire înlocuire')]
        value=plan('SCHIMBAT ANTIGEL',rows)
        self.assertEqual(value[0]['reference'],'engine')
        self.assertEqual([r['reference'] for r in value[0]['candidates']],['engine'])

    def test_leak_diagnosis_is_retained_when_drain_and_replacement_are_requested_too(self):
        query='VERIFICARE PIERDERI ANTIGEL, DE GOLIT INSTALATIA, SCHIMBAT ANTIGEL'
        result=manifest(query)
        self.assertFalse(result['unresolved_clauses'])
        self.assertEqual({(r['id'],r['mode']) for r in result['operations']},{('coolant_leak_inspection','inspection'),('coolant','requested')})
        value=plan(query,[operation('leak','Etanșeitate sistem de răcire verificare'),operation('fluid','Agent de răcire înlocuire')])
        self.assertEqual({r['reference'] for r in value},{'leak','fluid'})

    def test_missing_mechanical_families_are_recognized_from_original_intake(self):
        result=manifest('CAPAC CULBUTORI; CORP APA-DE PE CHIULASA; TAMPON CUTIE; EGR; BIELETE BARA STAB')
        self.assertTrue({'valve_cover','coolant_flange','gearbox_mount','egr_valve','stabilizer_link_front'}<={r['id'] for r in result['operations']})
        valve=operation('cover','Capacul chiulasei înlocuire')
        gasket=operation('gasket','Garnitură capac chiulasă înlocuire')
        self.assertEqual(next(p for p in plan('CAPAC CULBUTORI',[valve,gasket]) if p['intent']=='valve_cover')['reference'],'cover')

    def test_native_oe_oil_heading_is_not_confused_with_an_aftermarket_approval(self):
        title='AUTOTOTAL OE 000123 (AUTOTOTAL) | ULEI MOTOR - O.E. BMW'
        self.assertTrue(is_original_engine_oil(dict(title=title,brand='OE BMW'),'BMW'))
        self.assertFalse(is_original_engine_oil(dict(title=title,brand='OE BMW'),'VOLKSWAGEN'))
        self.assertFalse(is_original_engine_oil(dict(title='CASTROL OIL 123 | O.E. BMW approval',brand='CASTROL'),'BMW'))
