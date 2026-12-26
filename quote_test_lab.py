"""Isolated comparison laboratory. No production database or messaging imports.

References and robot runs live in a separate SQLite file. The robot callback
receives a frozen intake projection, never the advisor or invoice lines.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from technical_benchmark import key, number, unit


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


@contextmanager
def connect(path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path,timeout=15);db.row_factory=sqlite3.Row
    db.executescript('''
      CREATE TABLE IF NOT EXISTS lab_batches(id TEXT PRIMARY KEY,title TEXT NOT NULL,created_at TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS lab_cases(id TEXT PRIMARY KEY,batch_id TEXT NOT NULL,revision INTEGER NOT NULL,
        state TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS lab_runs(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,input_hash TEXT NOT NULL,
        input_json TEXT NOT NULL,state TEXT NOT NULL,result_json TEXT,created_at TEXT NOT NULL,finished_at TEXT);
      CREATE TABLE IF NOT EXISTS lab_reviews(id TEXT PRIMARY KEY,run_id TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL);
      CREATE UNIQUE INDEX IF NOT EXISTS lab_one_active_run ON lab_runs(case_id) WHERE state IN ('queued','running');
    ''')
    try:
        with db:yield db
    finally:db.close()


def validate_case(data):
    if not isinstance(data.get('references') or {},dict):raise ValueError('Referințe invalide.')
    vin=str(data.get('vin') or '').strip().upper()
    if not re.fullmatch('[A-HJ-NPR-Z0-9]{17}',vin):
        raise ValueError('VIN-ul trebuie să conțină 17 caractere valide.')
    intake=str(data.get('intake') or '').strip()
    if len(intake)>4000:raise ValueError('Solicitarea este prea lungă.')
    value={k:str(data.get(k) or '').strip()[:300] for k in ('registration','vehicle','work_group','intake_source','customer_type_evidence','work_order_id','work_order_code','operation_reference')}
    if value['work_order_id'] and not value['work_order_id'].isdigit():raise ValueError('ID deviz DSM invalid.')
    value.update(vin=vin,intake=intake,customer_type=data.get('customer_type') if data.get('customer_type') in {'individual','company'} else 'unknown',
                 references={})
    policy=data.get('parts_policy','mixed')
    if not isinstance(policy,str) or policy not in {'mixed','oe_only'}:raise ValueError('Politică de piese invalidă.')
    # Keep every existing mixed run's frozen projection unchanged.
    if policy=='oe_only':value['parts_policy']=policy
    from quote_test_identity import technical_identity
    value['technical_identity']=technical_identity(data.get('technical_identity'))
    from quote_test_preoffer import findings
    verified_findings=findings(data)
    if verified_findings:value['preoffer_findings']=verified_findings
    for stage in ('advisor','invoice'):
        doc=(data.get('references') or {}).get(stage)
        if doc is None:continue
        if not isinstance(doc,dict):raise ValueError('Document de referință invalid.')
        ref={k:str(doc.get(k) or '').strip()[:300] for k in ('id','code','source','date','scope_note')}
        ref['verified']=doc.get('verified') is True
        ref['scope_confirmed']=doc.get('scope_confirmed') is True
        ref['collection']=str(doc.get('collection') or '')[:40]
        ref['vin']=str(doc.get('vin') or '').strip().upper()
        if ref['vin']!=vin:raise ValueError('Documentul nu corespunde VIN-ului cazului.')
        if stage=='invoice' and ref['collection']!='invoice':
            raise ValueError('Factura trebuie identificată ca document fiscal, nu ca deviz facturat.')
        for field in ('parts','labors'):
            rows=doc.get(field)
            if rows is not None and (not isinstance(rows,list) or len(rows)>200):
                raise ValueError('Prea multe poziții în document.')
            ref[field]=None if rows is None else []
            for row in rows or []:
                if not isinstance(row,dict):raise ValueError('Poziție invalidă.')
                clean={k:str(row.get(k) or '').strip()[:300] for k in ('name','code','manufacturer','unit')}
                qty=number(row.get('quantity'))
                if qty is None:raise ValueError('Cantitate lipsă, negativă sau invalidă.')
                clean['quantity']=str(qty);ref[field].append(clean)
        value['references'][stage]=ref
    return value


def create_batch(path,title='Lot de comparație · 20 de devize'):
    ident=uuid4().hex
    with connect(path) as db:db.execute('INSERT INTO lab_batches VALUES (?,?,?)',(ident,title[:160],now()))
    return ident


def add_case(path,batch_id,data):
    case=validate_case(data);ident=uuid4().hex;stamp=now()
    with connect(path) as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM lab_batches WHERE id=?',(batch_id,)).fetchone():raise ValueError('Lot inexistent.')
        if db.execute('SELECT count(*) FROM lab_cases WHERE batch_id=?',(batch_id,)).fetchone()[0]>=20:
            raise ValueError('Un lot conține maximum 20 de cazuri.')
        for row in db.execute('SELECT payload FROM lab_cases WHERE batch_id=?',(batch_id,)):
            prior=json.loads(row[0])
            if prior['vin']==case['vin'] and prior['work_order_id']==case['work_order_id']:
                raise ValueError('Același deviz al acestui vehicul este deja în lot.')
        db.execute('INSERT INTO lab_cases VALUES (?,?,1,?,?,?,?)',
                   (ident,batch_id,'pending',encode(case),stamp,stamp))
    return ident


def read_case(path,ident):
    with connect(path) as db:
        row=db.execute('SELECT * FROM lab_cases WHERE id=?',(ident,)).fetchone()
        if not row:raise ValueError('Caz inexistent.')
        return dict(row)|{'data':json.loads(row['payload'])}


def update_case(path,ident,data,revision):
    value=validate_case(data)
    with connect(path) as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM lab_runs WHERE case_id=? AND state IN ('queued','running')",(ident,)).fetchone():
            raise ValueError('Așteaptă încheierea rulării înainte de modificare.')
        prior=db.execute('SELECT payload FROM lab_cases WHERE id=?',(ident,)).fetchone()
        if prior and any(json.loads(prior[0]).get(k)!=value.get(k) for k in ('vin','intake','preoffer_findings')):value['operation_reference']=''
        for row in db.execute('SELECT payload FROM lab_cases WHERE batch_id=(SELECT batch_id FROM lab_cases WHERE id=?) AND id<>?',(ident,ident)):
            other=json.loads(row[0])
            if other['vin']==value['vin'] and other['work_order_id']==value['work_order_id']:
                raise ValueError('Același deviz al acestui vehicul este deja în lot.')
        changed=db.execute("UPDATE lab_cases SET payload=?,revision=revision+1,state='pending',updated_at=? WHERE id=? AND revision=?",
                           (encode(value),now(),ident,revision)).rowcount
        if not changed:raise ValueError('Cazul s-a schimbat; reîncarcă datele.')


def blind_input(case):
    data=case['data']
    if not data['intake'] or not data['intake_source']:
        raise ValueError('Completează solicitarea inițială și sursa ei. Nu folosi lista finală de piese.')
    # Explicit projection: no prices, history, invoice, advisor codes or labor.
    payload=dict(case_id=case['id'],vin=data['vin'],registration=data['registration'],
                vehicle=data['vehicle'],query=data['intake'],intake_source=data['intake_source'],
                history_reuse=False,operation_reference=data['operation_reference'])
    # Existing immutable runs predate this optional field; preserve their hash.
    if data.get('technical_identity'):payload['technical_identity']=data['technical_identity']
    if data.get('parts_policy')=='oe_only':payload['parts_policy']='oe_only'
    from quote_test_preoffer import augment
    return augment(payload,data)


def begin_run(path,ident):
    case=read_case(path,ident);payload=blind_input(case)
    digest=hashlib.sha256(encode(payload).encode()).hexdigest();run_id=uuid4().hex
    try:
        with connect(path) as db:
            db.execute('BEGIN IMMEDIATE')
            # A reference edit racing the intake freeze must not publish a run.
            current=db.execute('SELECT revision FROM lab_cases WHERE id=?',(ident,)).fetchone()
            if not current or current[0]!=case['revision']:raise ValueError('Caz modificat; reîncearcă.')
            db.execute('INSERT INTO lab_runs VALUES (?,?,?,?,?,NULL,?,NULL)',
                       (run_id,ident,digest,encode(payload),'queued',now()))
            db.execute("UPDATE lab_cases SET state='queued',updated_at=? WHERE id=?",(now(),ident))
    except sqlite3.IntegrityError:
        raise ValueError('Acest caz are deja o rulare în curs.') from None
    return run_id,payload


def finish_run(path,run_id,result):
    with connect(path) as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT * FROM lab_runs WHERE id=? AND state='running'",(run_id,)).fetchone()
        if not row:return False
        intake=json.loads(row['input_json'])
        if result.get('vin')!=intake['vin']:
            result={'status':'error','error':'vehicle_identity_mismatch','vin':intake['vin']}
        # An interrupted worker cannot replace a finished result on retry.
        state='error' if result.get('status')=='error' else 'finished'
        db.execute('UPDATE lab_runs SET state=?,result_json=?,finished_at=? WHERE id=?',(state,encode(result),now(),run_id))
        db.execute('UPDATE lab_cases SET state=?,updated_at=? WHERE id=?',('error' if state=='error' else 'review',now(),row['case_id']))
    return True


def activate_run(path,run_id):
    with connect(path) as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT case_id FROM lab_runs WHERE id=? AND state='queued'",(run_id,)).fetchone()
        if not row:return False
        db.execute("UPDATE lab_runs SET state='running' WHERE id=?",(run_id,))
        db.execute("UPDATE lab_cases SET state='running' WHERE id=?",(row[0],))
    return True


def recover_interrupted(path):
    with connect(path) as db:
        for row in db.execute("SELECT id,case_id,input_json FROM lab_runs WHERE state IN ('queued','running')").fetchall():
            result=dict(status='error',vin=json.loads(row['input_json'])['vin'],error='test_interrupted',history_reuse=False)
            db.execute("UPDATE lab_runs SET state='error',result_json=?,finished_at=? WHERE id=?",(encode(result),now(),row['id']))
            db.execute("UPDATE lab_cases SET state='error' WHERE id=?",(row['case_id'],))


def latest_run(path,case_id):
    with connect(path) as db:
        row=db.execute('SELECT * FROM lab_runs WHERE case_id=? ORDER BY created_at DESC LIMIT 1',(case_id,)).fetchone()
        if not row:return None
        result=json.loads(row['result_json']) if row['result_json'] else None
        review=db.execute('SELECT payload FROM lab_reviews WHERE run_id=? ORDER BY created_at DESC LIMIT 1',(row['id'],)).fetchone()
        if result and review:
            value=json.loads(review[0]);result={**result,
                'frozen_prediction':{k:result.get(k) for k in ('parts','proposed_parts','technical_hours','scope_confirmed','source_evidence')},
                **{k:value[k] for k in ('parts','scope_confirmed','technical_hours')},
                'source_evidence':{**result['source_evidence'],'parts_reference':value['parts_reference']},
                'human_review':value['evidence'],'validation_kind':'human_reviewed_catalogue_candidates'}
        return dict(row)|{'result':result}


def review_run(path,case_id,run_id,review):
    shown=public_case(path,case_id)
    if not shown['run'] or shown['run']['id']!=run_id or shown['run']['state']!='finished' or shown['run']['stale']:
        raise ValueError('Rezultatul s-a schimbat sau este învechit. Recitește cazul.')
    case=read_case(path,case_id);run=latest_run(path,case_id);source=run['result'];evidence=source.get('source_evidence') or {}
    if not evidence.get('vehicle_identity_verified'):raise ValueError('Identitatea vehiculului nu este confirmată de catalog.')
    proof=str(review.get('evidence') or '').strip()
    if not proof or len(proof)>1000:raise ValueError('Notează sursa verificării cantităților, unităților și aplicabilității.')
    selected=review.get('parts')
    if not isinstance(selected,list) or not selected or len(selected)>200:raise ValueError('Selectează piesele confirmate din rezultatul robotului.')
    parts=[];indices=set();candidates=source.get('part_candidates') or []
    for row in selected:
        index=row.get('index')
        if type(index) is not int or not 0<=index<len(candidates) or index in indices:raise ValueError('Selecție de piese invalidă.')
        indices.add(index);candidate=candidates[index];q=number(row.get('quantity'));u=str(row.get('unit') or '')
        if not candidate.get('part_code') or not candidate.get('brand') or q is None or q<=0 or unit(u) is None:
            raise ValueError('Codul, marca, cantitatea pozitivă și unitatea trebuie confirmate.')
        if case['data'].get('parts_policy')=='oe_only' and (candidate.get('brand')!='OE' or candidate.get('vin_exact_oe_cross_reference') is not True):
            raise ValueError('Validarea OE cere un cod cu dovadă nativă de potrivire VIN pozitivă.')
        parts.append(dict(code=candidate['part_code'],manufacturer=candidate['brand'],quantity=str(q),unit=u,
                          name=candidate.get('title') or candidate.get('name') or candidate.get('requested_item') or ''))
    hours=source.get('technical_hours')
    variant=review.get('variant_index')
    if variant is not None:
        plan=source.get('operation_plan')
        if plan is not None and (not plan or any(p.get('status')!='selected' or not p.get('reference') for p in plan) or len({p['reference'] for p in plan})!=1):
            raise ValueError('Alege operațiile exacte înainte de validarea variantei de manoperă.')
        variants=(source.get('technical_details') or {}).get('variants') or []
        if type(variant) is not int or not 0<=variant<len(variants) or variants[variant].get('hours_status')!='available':
            raise ValueError('Varianta de manoperă nu are un timp normat confirmat.')
        hours=variants[variant]['technical_hours']
    if number(hours) is None:raise ValueError('Selectează și citește operația exactă TecRMI înainte de validare.')
    value=dict(parts=parts,technical_hours=hours,scope_confirmed=review.get('scope_confirmed') is True,
               evidence=proof,variant_index=variant,parts_reference='catalogue-run:'+run_id+':human-review')
    with connect(path) as db:
        db.execute('BEGIN IMMEDIATE')
        current=db.execute('SELECT revision FROM lab_cases WHERE id=?',(case_id,)).fetchone()
        newest=db.execute('SELECT id FROM lab_runs WHERE case_id=? ORDER BY created_at DESC LIMIT 1',(case_id,)).fetchone()
        if current[0]!=case['revision'] or newest[0]!=run_id:raise ValueError('Cazul s-a schimbat în timpul validării.')
        db.execute('INSERT INTO lab_reviews VALUES (?,?,?,?)',(uuid4().hex,run_id,encode(value),now()))


def total_hours(rows):
    if rows is None:return None
    if not rows:return '0'
    if any(str(r.get('unit','')).lower() not in {'h','hour','hours','ore','ora'} or number(r.get('quantity')) is None for r in rows):return None
    return str(sum((number(r['quantity']) for r in rows),Decimal(0)))


def comparison(data,result):
    refs=data['references'];robot=result if result and result.get('status')!='error' else {}
    evidence=robot.get('source_evidence') or {}
    independent=bool(robot.get('vin')==data['vin'] and robot.get('history_reuse') is False
        and evidence.get('provider')=='TecRMI via AutoTotal' and evidence.get('captured_at')
        and evidence.get('vehicle_identity_verified') is True)
    stages={'robot':robot if independent else None,
            **{s:d if d.get('verified') and d.get('source') and d.get('id') else None for s,d in refs.items()}}
    groups={};issues=[];oe_only=data.get('parts_policy')=='oe_only'
    from quote_test_quality import explicit_oe
    for stage in ('robot','advisor','invoice'):
        doc=stages.get(stage)
        rows=None if doc is None else doc.get('parts')
        if stage=='robot' and not evidence.get('parts_reference'):rows=None
        if rows is None:issues.append(stage+'_parts_missing');continue
        if oe_only:
            original_rows=rows
            rows=[r for r in rows if explicit_oe(r)]
            if stage!='robot' and original_rows and not rows:issues.append(stage+'_oe_reference_missing')
            if stage=='robot' and len(rows)!=len(original_rows):issues.append('robot_oe_policy_violation')
        for r in rows:
            ident=(key(r.get('code')),key('OE' if oe_only else r.get('manufacturer')),unit(r.get('unit')))
            if not all(ident) or number(r.get('quantity')) is None:
                issues.append(stage+'_part_identity_or_unit_missing');continue
            row=groups.setdefault(ident,dict(code=r.get('code'),manufacturer='OE' if oe_only else r.get('manufacturer'),name=r.get('name'),unit=r.get('unit'),robot=None,advisor=None,invoice=None))
            row[stage]=str((number(row[stage]) or Decimal(0))+number(r['quantity']))
    # Show the frozen prediction beside the reference without treating a
    # proposed/default quantity or an unknown UOM as a validated catalogue row.
    for prediction in robot.get('proposed_parts') or []:
        code,brand=key(prediction.get('code')),key(prediction.get('manufacturer'))
        if oe_only:
            if brand!='OE' or prediction.get('vin_cross_reference') is not True:continue
            brand='OE'
        if not code or not brand:continue
        matching=[r for r in groups.values() if key(r['code'])==code and key(r['manufacturer'])==brand]
        if not matching:
            ident=(code,brand,unit(prediction.get('unit')) or 'proposal_unverified')
            matching=[groups.setdefault(ident,dict(code=prediction['code'],manufacturer=prediction['manufacturer'],
                name=prediction.get('name'),unit=prediction.get('unit') or '',robot=None,advisor=None,invoice=None))]
        for row in matching:
            row['proposal']=dict(quantity=prediction.get('quantity'),unit=prediction.get('unit'),validated=False)
    for row in groups.values():
        values=[row[k] for k in ('robot','advisor','invoice')]
        row['status']='same' if all(v is not None for v in values) and len({number(v) for v in values})==1 else 'review'
        row['invoice_addition']=bool(row['invoice'] is not None and row['advisor'] is None and stages.get('advisor'))
    hours={s:total_hours((stages.get(s) or {}).get('labors')) for s in ('advisor','invoice')}
    norm=number(robot.get('technical_hours')) if independent and evidence.get('hours_reference') else None
    hours['robot']=str(norm) if norm is not None else None
    scope=bool(independent and robot.get('scope_confirmed') and all((stages.get(s) or {}).get('scope_confirmed') for s in ('advisor','invoice')))
    hours['invoice_delta']=str(number(hours['invoice'])-norm) if scope and norm is not None and hours['invoice'] is not None else None
    hours['scope_confirmed']=scope
    if not independent:issues.append('independent_robot_result_missing')
    if not scope:issues.append('work_scope_not_confirmed')
    if any(hours.get(s) is None for s in ('robot','advisor','invoice')):issues.append('labour_data_missing')
    cohort_ok=data['customer_type']=='individual' and bool(data['customer_type_evidence'])
    if not cohort_ok:issues.append('individual_customer_not_verified')
    comparable=not issues  # Explicit empty part lists are valid for labour-only work.
    return dict(parts=list(groups.values()),hours=hours,issues=sorted(set(issues)),
                parts_comparison='oe_code_quantity_unit_no_aftermarket_brand_score' if oe_only else 'code_brand_quantity_unit',
                fully_comparable=comparable,
                differences=sum(r['status']=='review' for r in groups.values()),
                reference_additions=sum(r['invoice_addition'] for r in groups.values()),
                status='differences' if comparable and (any(r['status']=='review' for r in groups.values()) or number(hours['invoice_delta'])!=0)
                       else 'compared' if comparable else 'incomplete')


def public_case(path,ident):
    case=read_case(path,ident);run=latest_run(path,ident);data=case['data']
    result=(run or {}).get('result')
    stale=False
    if run:
        try:stale=hashlib.sha256(encode(blind_input(case)).encode()).hexdigest()!=run['input_hash']
        except ValueError:stale=True
        if stale:result=None
    # Public laboratory responses contain no contact details or complete VIN.
    details={k:v for k,v in data.items() if k not in {'vin','references'}}
    details['vin_masked']='•'*11+data['vin'][-6:]
    details['references']={s:{k:v for k,v in d.items() if k!='vin'} for s,d in data['references'].items()}
    view=dict(id=ident,batch_id=case['batch_id'],revision=case['revision'],state=case['state'],data=details,
                run=None if not run else {**{k:run[k] for k in ('id','state','created_at','finished_at','input_hash')},'stale':stale},
                robot=None if not result else {k:v for k,v in result.items() if k not in {'vin','raw','vehicle'}},
                comparison=comparison(data,result))
    from quote_test_quality import per_case
    view['quality']=per_case(view)
    from quote_test_coverage import coverage
    view['coverage']=coverage(data,result,{**(run or {}),'stale':stale})
    if run and not stale:
        with connect(path) as con:
            previous=con.execute("SELECT id,state,result_json,created_at FROM lab_runs WHERE case_id=? AND input_hash=? AND id!=? AND state='finished' AND result_json IS NOT NULL AND created_at<? ORDER BY created_at DESC LIMIT 1",
                (ident,run['input_hash'],run['id'],run['created_at'])).fetchone()
        if previous:
            prior=json.loads(previous['result_json'])
            view['progress']=dict(previous_run_id=previous['id'],previous_created_at=previous['created_at'],
                same_frozen_input=True,previous=coverage(data,prior,dict(previous)),current=view['coverage'])
    return json.loads(encode(view).replace(data['vin'],details['vin_masked']))


def dashboard(path,*,preview=False):
    with connect(path) as db:
        batches=[dict(r) for r in db.execute('SELECT * FROM lab_batches ORDER BY created_at DESC')]
        ids=[r[0] for r in db.execute('SELECT id FROM lab_cases ORDER BY created_at DESC')]
    cases=[public_case(path,i) for i in ids]
    from quote_test_quality import batch_goal
    return dict(batches=batches,cases=cases,quality_targets={b['id']:batch_goal([c for c in cases if c['batch_id']==b['id']],preview=preview) for b in batches},metrics=dict(cases=len(cases),
        running=sum(c['state'] in {'running','queued'} for c in cases),compared=sum(c['comparison']['fully_comparable'] for c in cases),
        needs_review=sum(c['state'] not in {'running','queued'} and not c['comparison']['fully_comparable'] for c in cases)),
        mode='isolated_test',messages_enabled=False,production_writes=False)
