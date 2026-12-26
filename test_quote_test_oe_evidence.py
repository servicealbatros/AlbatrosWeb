import json,unittest
from unittest.mock import patch,AsyncMock
from quote_test_oe_evidence import reference_evidence,application_verified
from quote_test_parts import oe_only_product
from quote_test_worker import part_candidates
from quote_test_planner import propose_parts
import autototal_request_worker as auto

class EvidenceTests(unittest.TestCase):
    def test_group_zero_and_one_retain_codes_without_claiming_fitment(self):
        for match in (0,1,None):
            raw=dict(manufacturer_ref='OE-123',requested_item='filtru ulei',match=match,
                **reference_evidence(dict(match=match),{},context_bound=True))
            value=oe_only_product(raw)
            self.assertIsNotNone(value);self.assertFalse(value['vin_exact_oe_cross_reference'])
            proposed=propose_parts(part_candidates([value]),'filtru ulei',parts_policy='oe_only')
            self.assertEqual(proposed[0]['code'],'OE-123');self.assertFalse(proposed[0]['vin_cross_reference'])
            self.assertTrue(proposed[0]['application_review_required']);self.assertIsNone(proposed[0]['quantity'])

    def test_source_application_must_be_explicit_and_unconditional(self):
        evidence=reference_evidence(dict(match=0,applicability='FULLY'),{},context_bound=True)
        self.assertTrue(application_verified(evidence))
        for detail,unit in [(dict(match=1),{}),(dict(applicability='FULLY',filter='pending'),{}),
                            (dict(applicability='FULLY'),dict(filter='pending'))]:
            self.assertFalse(application_verified(reference_evidence(detail,unit,context_bound=True)))
        self.assertFalse(application_verified(reference_evidence(dict(applicability='FULLY'),{},context_bound=False)))

    def test_wrong_or_ambiguous_context_and_explicit_rejection_are_not_candidates(self):
        for detail,bound in [(dict(applicability='NONAPPLICABLE'),True),(dict(match=1),False)]:
            raw=dict(manufacturer_ref='OE-123',**reference_evidence(detail,{},context_bound=bound))
            self.assertIsNone(oe_only_product(raw))

class ReaderEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_unmatched_primary_component_is_retained_and_unrelated_group_hit_is_not(self):
        result=dict(groups=[dict(units=[dict(filter='equipment-pending',details=[
            dict(oem='ARM',name='Control arm',match=0),dict(oem='BOLT',name='Bolt',match=1)])])])
        target=dict(requested_item='brat suspensie fata',group_id=1,terms=('control arm',),exclude=('bolt',))
        with patch.object(auto,'_evaluate',AsyncMock(return_value=json.dumps(result))):
            rows=await auto._discover_oe_vin_candidates(None,dict(lx_catalog={'one':dict(catalog='1',ssd='native-context')}),
                'SYNTHETIC','bascule fata',targets=[target],reference_only=True)
        self.assertEqual([r['manufacturer_ref'] for r in rows],['ARM'])
        self.assertEqual(rows[0]['query_group_match'],0);self.assertFalse(rows[0]['vin_exact'])
        self.assertEqual(rows[0]['native_filter_pending'],['unit'])
        self.assertIsNotNone(oe_only_product(rows[0]))
