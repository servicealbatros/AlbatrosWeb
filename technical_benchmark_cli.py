"""Local-only preparation/reporting of real DSM benchmark cases.

Reads the history mirror with SQLite mode=ro. Never contacts a supplier or DSM.
Candidate selection is not a completed benchmark or proof of customer type.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

from technical_benchmark import compare, eligibility, number, select_cases, summary


# Sampling labels only, not a normative interpretation of a repair procedure.
GROUPS={
    'ulei_filtre':r'filtr|schimb.*ulei|ulei.*motor|revizie',
    'distributie':r'distribut|timing',
    'franare':r'fran|placut|etrier|disc.*fr',
    'suspensie':r'amortiz|bascul|bascule|pivot|bucse|suspens|bielet',
    'rulmenti':r'rulment|butuc',
    'directie':r'caset.*direct|cap.*bara|servodirect|geometr',
    'ambreiaj_transmisie':r'ambreiaj|volant|planetar|cuti.*vitez|cardan',
    'racire':r'termostat|radiator|pompa.*apa|antigel',
    'accesorii_motor':r'curea.*acces|intinzator|fulie',
    'motor_etansare':r'garnitur|simering|chiulas|capac.*culbut|baie.*ulei',
    'aprindere':r'bujii|bujie|bobin.*induct',
    'alimentare':r'inject|pompa.*combust|pompa.*inalt',
    'admisie_turbo':r'admis|turbina|turbocompres|intercooler',
    'evacuare':r'evacuar|egr|dpf|particule|esapament',
    'climatizare':r'climatiz|compresor.*ac|freon|aer.*condition',
    'electrica':r'alternator|electromotor|baterie|acumulator',
}


def operation_groups(document):
    text=' '.join(str(r.get('name') or '') for r in document.get('labors',[]))
    text=''.join(c for c in unicodedata.normalize('NFKD',text.lower()) if not unicodedata.combining(c))
    return [label for label,pattern in GROUPS.items() if re.search(pattern,text)]


def load_candidates(database):
    connection=sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro',uri=True)
    try:
        imported=connection.execute('select min(imported_at),max(imported_at) from transactions where complete=1').fetchone()
        documents=[]
        for (payload,) in connection.execute("select payload_json from transactions where complete=1 and status='billed'"):
            data=json.loads(payload)
            if str(data.get('document_type'))!='2':
                continue
            data['document_type']='2'
            # Explicit classification only; names/phones are never evidence.
            case={field:data.get(field) for field in ('transaction_id','document_code','vin','registered_car_vin',
                'vehicle','registration','service_date','status','document_type','parts','labors','customer_type','customer_type_evidence')}
            case['transaction_id']=str(case['transaction_id'])
            case['customer_type']=case.get('customer_type') or 'unknown'
            case['operation_groups']=operation_groups(data)
            case.update(reference_stage='final_work_order',advisor_original_offer_verified=False)
            other_issues=[issue for issue in eligibility(case) if issue!='individual_customer_not_verified']
            if other_issues or not case['operation_groups']:
                continue
            # Preserve only comparison fields; omit customer identities and prices.
            for name in ('parts','labors'):
                case[name]=[{k:r.get(k) for k in ('code','manufacturer','name','quantity','unit')} for r in case[name]]
            if any(not p.get('code') or not p.get('manufacturer') or number(p.get('quantity')) is None for p in case['parts']):
                continue
            if any(str(l.get('unit') or '').lower()!='h' or number(l.get('quantity')) is None for l in case['labors']):
                continue
            documents.append(case)
        return documents,dict(imported_from=imported[0],imported_to=imported[1])
    finally:
        connection.close()


def candidate_selection(documents,count):
    """Diverse provisional rows, including unknown PF status, clearly separated."""
    remaining=sorted(documents,key=lambda r:(str(r.get('service_date') or ''),r['transaction_id']),reverse=True)
    chosen=[];vins=set();counts=Counter();signatures=set()
    while len(chosen)<count:
        available=[r for r in remaining if r['vin'] not in vins and tuple(r['operation_groups']) not in signatures]
        if not available:
            break
        def score(row):
            groups=row['operation_groups']
            new=sum(g not in counts for g in groups)
            # Prefer a focused representative for each new family, rather than
            # selecting twenty major rebuilds merely because they have more rows.
            return (bool(new),new/len(groups)**2,
                    sum(1/(1+counts[g]) for g in groups)/len(groups),-len(row['labors']))
        row=max(available,key=score)
        chosen.append(dict(row,case_id=f'C{len(chosen)+1:02d}',cohort_status='candidate_pending_verification'))
        vins.add(row['vin']);counts.update(row['operation_groups']);signatures.add(tuple(row['operation_groups']))
        remaining.remove(row)
    return chosen


def blind_input(case):
    # No historical codes, quantities or hours: supplier results must be independent.
    return {k:case[k] for k in ('case_id','transaction_id','vin','registered_car_vin','vehicle','operation_groups') } | {
        'work_scope':[r.get('name') for r in case['labors']],
        'scope_status':'requires_exact_operation_selection',
        'source_result':None}


def save_json(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def public_report(manifest,results):
    lines=['# Test comparativ TecRMI / AutoTotal — 20 de devize','',
        '**Stare: preselecție locală; comparațiile reale cu furnizorul nu sunt executate.**','',
        'Referință: devize finale închise/facturate, conform alegerii utilizatorului. ',
        f"Copie DSM importată între {manifest['snapshot']['imported_from']} și {manifest['snapshot']['imported_to']} (marcaje din arhivă).",'',
        f"Candidați: {len(manifest['cases'])}. Eligibili confirmați persoane fizice: {manifest['eligible_selected']}/20.",
        'Tipul clientului nu este dedus din nume. Candidații fără dovadă explicită PF nu intră în lotul validat.',
        '', '| Caz | Document DSM | Familii de lucrări (preselecție) | PF confirmat | Comparație |',
        '|---|---|---|---|---|']
    by_id={r['case_id']:r for r in results}
    for row in manifest['cases']:
        pf='Da' if 'individual_customer_not_verified' not in eligibility(row) else 'De verificat'
        # Document identifiers only; never export a customer name, phone or VIN.
        doc=re.sub(r'[^A-Za-z0-9_-]','',str(row.get('document_code') or row['transaction_id']))
        status=by_id[row['case_id']]['status']
        lines.append(f"| {row['case_id']} | {doc} | {', '.join(row['operation_groups'])} | {pf} | {status} |")
    lines+=['','## Ce lipsește pentru rularea reală','',
        '- Confirmarea autoritativă în DSM a tipului persoană fizică pentru fiecare caz; copia locală nu păstrează această clasificare.',
        '- O sesiune de catalog disponibilă pentru cititorul tehnic și răspunsuri reale TecRMI/AutoTotal, cu identificarea exactă a vehiculului și operațiilor.',
        '- Sursa distinctă a pieselor/consumabilelor și a instrucțiunilor; existența orelor nu confirmă existența acestor date.',
        '', '## Reguli de comparație','',
        'Codurile sunt comparate împreună cu producătorul, cantitatea și unitatea. Alte mărci sau coduri echivalente necesită dovadă de aplicabilitate. ',
        'Orele se compară numai pentru același conținut al lucrării, fără însumarea dublă a operațiilor incluse. ',
        'Diferențele rămân de explicat; nu sunt declarate automat greșeli ale consilierului. Datele lipsă rămân necomparabile. ',
        'Intrările pentru catalog omit codurile, cantitățile și orele istorice ale consilierului. ',
        'Nu au fost trimise mesaje, comandate piese sau modificate DSM, programările ori producția.','']
    return '\n'.join(lines)


def prepare(database,output,count=20):
    documents,snapshot=load_candidates(database)
    candidates=candidate_selection(documents,count)
    eligible=select_cases(documents,count)
    manifest=dict(reference_stage='final_work_order',snapshot=snapshot,requested=count,
                  available_candidates=len(documents),eligible_selected=eligible['selected'],
                  eligible_cohort=eligible['cases'],cases=candidates)
    results=[compare(case,None) for case in candidates]
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    save_json(output/'cases.private.json',manifest)
    save_json(output/'catalogue-inputs.private.json',dict(cases=[blind_input(c) for c in candidates]))
    save_json(output/'comparison-status.json',dict(summary=summary(results,count),results=results))
    (output/'report.md').write_text(public_report(manifest,results),encoding='utf-8')
    return dict(candidates=len(candidates),eligible_confirmed=eligible['selected'],**summary(results,count))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--count',type=int,default=20)
    args=parser.parse_args()
    if not 1<=args.count<=100:
        parser.error('count must be between 1 and 100')
    print(json.dumps(prepare(args.database,args.output,args.count)))


if __name__=='__main__':
    main()
