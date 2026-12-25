"""Synthetic SQLite fixtures only; no live DSM or supplier access."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase

from technical_benchmark_cli import blind_input, candidate_selection, operation_groups, prepare
from test_technical_benchmark import fixture


class PreparationTests(TestCase):
    def test_blind_catalogue_input_hides_historical_codes_quantities_hours(self):
        case=fixture();case['vehicle']='Synthetic vehicle';case['labors'][0]['name']='Inlocuit frane'
        result=blind_input(case)
        self.assertNotIn('parts',result)
        self.assertNotIn('labors',result)
        self.assertNotIn('01-ABC',json.dumps(result))
        self.assertEqual(result['work_scope'],['Inlocuit frane'])

    def test_sampling_reads_labour_names_not_customer_or_part_names(self):
        case=fixture();case['customer_name']='distributie';case['parts'][0]['name']='termostat'
        case['labors'][0]['name']='Înlocuit plăcuțe frână față'
        self.assertEqual(operation_groups(case),['franare'])

    def test_preselection_is_diverse_and_does_not_infer_individuals(self):
        rows=[]
        for i,groups in enumerate((['franare'],['racire'],['franare','racire']),1):
            row=fixture(i);row.update(customer_type='unknown',operation_groups=groups)
            rows.append(row)
        result=candidate_selection(rows,3)
        self.assertEqual(len(result),3)
        self.assertEqual([len(r['operation_groups']) for r in result],[1,1,2])
        self.assertTrue(all(r['customer_type']=='unknown' for r in result))

    def test_preparation_does_not_write_db_or_leak_customer_identity_into_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);database=root/'source.sqlite3';case=fixture()
            case.update(customer_type='unknown',customer_type_evidence=None,vehicle='Synthetic vehicle',
                        document_code='TEST-1',service_date='2026-01-01',customer_name='PRIVATE NAME',customer_phone='PRIVATE PHONE')
            case['labors'][0]['name']='Inlocuit placute frana'
            con=sqlite3.connect(database)
            con.execute('create table transactions(payload_json text, complete int, status text, imported_at text)')
            con.execute('insert into transactions values (?,1,?,?)',(json.dumps(case),'billed','2026-01-02T10:00:00'))
            con.commit();con.close()
            before=hashlib.sha256(database.read_bytes()).hexdigest()
            result=prepare(database,root/'out',1)
            self.assertEqual(before,hashlib.sha256(database.read_bytes()).hexdigest())
            self.assertEqual(result['eligible_confirmed'],0)
            self.assertEqual(result['fully_compared'],0)
            report=(root/'out'/'report.md').read_text(encoding='utf-8')
            self.assertNotIn(case['vin'],report)
            self.assertNotIn(case['customer_name'],report)
            self.assertNotIn(case['customer_phone'],report)
            private=(root/'out'/'cases.private.json').read_text(encoding='utf-8')
            self.assertNotIn(case['customer_name'],private)
            self.assertNotIn(case['customer_phone'],private)
