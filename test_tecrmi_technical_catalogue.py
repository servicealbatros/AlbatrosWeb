"""Synthetic technical catalogue only; no supplier calls or production writes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, MagicMock, patch

import autototal_request_worker as auto
import tecrmi_request_worker as worker
from tecrmi_technical_catalogue import catalogue, operation_details, read_technical, search

VIN = 'WVWZZZ1KZ6W000001'  # Synthetic fixture, not a customer's vehicle.
FAMILIES = ['Filtru ulei', 'Ulei motor', 'Distribuție curea', 'Distribuție lanț',
            'Frânare plăcuțe', 'Frânare discuri', 'Suspensie', 'Direcție', 'Ambreiaj',
            'Cutie de transfer', 'Motor chiulasă', 'Răcire', 'Alimentare', 'Evacuare',
            'Alternator', 'Climatizare', 'Operație nouă din catalog']


def tree():
    return [dict(text='Mecanică', mainGroupIdField=0, children=[dict(text=name,
        subGroupIdField=3, children=[dict(text=name+' înlocuire', mainGroupIdField=None,
            subGroupIdField=None, itemMpIdField=i, korIdField=10)])]) for i,name in enumerate(FAMILIES)]


class CatalogueTests(TestCase):
    def test_entire_source_tree_is_supported_without_a_vocabulary_whitelist(self):
        rows = catalogue(tree(), '123')
        self.assertEqual(len(rows), len(FAMILIES))
        self.assertEqual({r['description'] for r in rows}, {name+' înlocuire' for name in FAMILIES})
        self.assertTrue(all(r['main_id']==0 and r['sub_id']==3 for r in rows))
        self.assertEqual(len({r['reference'] for r in rows}),len(FAMILIES))

    def test_search_is_accent_insensitive_and_never_chooses_a_variant(self):
        rows = catalogue(tree(), '123')
        self.assertEqual(len(search(rows,'FRANARE')),2)
        self.assertEqual(len(search(rows,'filtre ulei')),1)
        self.assertEqual(len(search(rows,'distributie')),2)

    def test_exact_hours_and_missing_details_have_independent_states(self):
        row=catalogue(tree(),'123')[0]
        result=operation_details(row,[dict(workTimeField='1,25',workIdField=77)])
        self.assertEqual(result['technical_hours'],1.25)
        self.assertEqual(result['status'],'needs_verification')
        self.assertIsNone(result['variants'][0]['required_parts']['items'])
        self.assertNotIn('labour_price_ron',str(result))
        self.assertNotIn('booking_hours',str(result))

    def test_source_lists_are_kept_without_inventing_quantities_or_repair_steps(self):
        source=dict(workTimeField=2,requiredParts=[{'name':'Piesă test'}],
            consumables=[],repairSteps=['Pas din fixture'],ExclusiveWorkPositions=[{'workTimeField':1}],
            OptionalExclusivePositions=[{'workTimeField':.5}])
        result=operation_details(catalogue(tree(),'123')[0],[source])
        self.assertEqual(result['status'],'ready')
        self.assertEqual(result['technical_hours'],2)
        variant=result['variants'][0]
        self.assertEqual(variant['required_parts']['items'],[{'name':'Piesă test'}])
        self.assertNotIn('quantity',variant['required_parts']['items'][0])
        self.assertEqual(variant['consumables']['items'],[])
        only_labour=operation_details(catalogue(tree(),'123')[0],[{'workTimeField':2,'ExclusiveWorkPositions':['labour step']}])
        self.assertEqual(only_labour['variants'][0]['repair_steps']['status'],'not_exposed')

    def test_multiple_variants_are_not_silently_replaced_by_maximum_time(self):
        result=operation_details(catalogue(tree(),'123')[0],[{'workTimeField':1},{'workTimeField':4}])
        self.assertEqual(result['status'],'needs_selection')
        self.assertIsNone(result['technical_hours'])
        self.assertEqual([r['technical_hours'] for r in result['variants']],[1,4])

    def test_invalid_times_and_unknown_units_are_not_published_as_hours(self):
        for value in (None,True,-1,'nan','inf','1:30'):
            result=operation_details(catalogue(tree(),'123')[0],[{'workTimeField':value}])
            self.assertIsNone(result['technical_hours'])
        result=operation_details(catalogue(tree(),'123')[0],[{'workTimeField':12,'timeUnit':'AW'}])
        self.assertIsNone(result['technical_hours'])


class ReaderTests(IsolatedAsyncioTestCase):
    async def run_reader(self, *, reference=None, request_id=10, vin=VIN):
        with TemporaryDirectory() as folder:
            identity=Path(folder)/'vehicle.json'
            identity.write_text(json.dumps(dict(request_id=10,vin=VIN,vehicle={'autototal_type_id':'123'})))
            expressions=[]
            async def evaluate(ws,ident,expression,await_promise=False):
                expressions.append(expression)
                if '/car/repair/getRepairTime' in expression:
                    return json.dumps([{'workIdField':77,'workTimeField':1.25}])
                if '/car/repair/getProd' in expression:
                    return json.dumps([{'itemMpIdField':122,'genArtNoField':7,'genCritNoField':0,'genCritValueField':''}])
                return json.dumps(tree())
            context=MagicMock();context.__aenter__=AsyncMock(return_value=object());context.__aexit__=AsyncMock(return_value=False)
            with patch.object(auto,'_autototal_target',return_value={'url':'https://www3.eoriginal.ro/','webSocketDebuggerUrl':'ws://test'}) as target, \
                 patch.object(auto.websockets,'connect',return_value=context),patch.object(auto,'_evaluate',AsyncMock(side_effect=evaluate)):
                result=await read_technical(request_id,identity,vin,query='',reference=reference)
            return result,expressions,target.call_count

    async def test_source_ids_allow_an_operation_outside_the_old_fixed_vocabulary(self):
        rows=catalogue(tree(),'123')
        result,expressions,_=await self.run_reader(reference=rows[-1]['reference'])
        self.assertEqual(result['technical_hours'],1.25)
        self.assertEqual(result['operation']['description'],FAMILIES[-1]+' înlocuire')
        demand=result['variants'][0]['native_parts_demand']
        self.assertEqual(demand['work_id'],77)
        self.assertEqual(demand['parsed']['categories'][0]['generic_article_id'],7)
        self.assertIsNone(demand['parsed']['categories'][0]['required_quantity'])
        self.assertTrue(any('/car/repair/getProd' in x and '"wID": 77' in x and '"typeID": "123"' in x for x in expressions))
        for expression in expressions:
            self.assertNotIn('basket',expression)
            self.assertNotIn('invoice',expression)

    async def test_catalogue_listing_does_not_read_times_or_search_products(self):
        result,expressions,_=await self.run_reader()
        self.assertEqual(result['operation_count'],len(FAMILIES))
        self.assertEqual(result['status'],'needs_selection')
        self.assertEqual(len(expressions),1)

    async def test_wrong_identity_and_stale_or_other_vehicle_reference_are_rejected(self):
        with self.assertRaises(ValueError):
            await self.run_reader(request_id=11)
        other=catalogue(tree(),'999')[0]['reference']
        with self.assertRaises(ValueError):
            await self.run_reader(reference=other)


class TechnicalWorkerTests(TestCase):
    def test_technical_mode_uses_separate_output_and_skips_commercial_detection(self):
        with TemporaryDirectory() as folder:
            output=Path(folder)/'times.json'
            output.write_text('{"commercial":"unchanged"}')
            args=['worker','10',VIN,'operație complet nouă',str(output),str(Path(folder)/'parts.json'),'--technical-only']
            with patch.object(worker.sys,'argv',args), \
                 patch.object(worker,'standalone_identity',AsyncMock(return_value={})), \
                 patch('tecrmi_technical_catalogue.read_technical',AsyncMock(return_value={'status':'needs_selection'})) as read, \
                 patch.object(worker,'detect_operations',side_effect=AssertionError('fixed vocabulary called')):
                worker.main()
            self.assertEqual(json.loads(output.read_text()),{'commercial':'unchanged'})
            self.assertEqual(json.loads(output.with_name('times_technical.json').read_text())['status'],'needs_selection')
            read.assert_awaited_once()
