"""Master-only laboratory routes; isolated persistence and read-only workers."""
import asyncio
import csv
import io
import json
import os
from pathlib import Path
import sys

from fastapi import BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
import quote_test_lab as lab

LOCK=asyncio.Lock()
SOURCE_BARRIERS={}


def completed_result(result,return_code):
    if result.get('status')!='error' and (return_code!=0 or result.get('stage')!='completed'):
        return dict(result,status='error',error='test_interrupted',interrupted_stage=result.get('stage'),
                    candidate_policy_unfinished=True)
    return result


class BatchInput(BaseModel):
    title:str=Field(default='Comparație ofertare · 20 de devize',min_length=1,max_length=160)


class RecheckInput(BaseModel):
    refresh_if_available:bool=True


class CaseInput(BaseModel):
    data:dict
    revision:int=Field(default=1,ge=1)


class ReviewInput(BaseModel):
    run_id:str=Field(max_length=32)
    evidence:str=Field(min_length=1,max_length=1000)
    scope_confirmed:bool=False
    parts:list[dict]=Field(max_length=200)
    variant_index:int|None=Field(default=None,ge=0)


class OperationInput(BaseModel):
    reference:str=Field(min_length=1,max_length=300)


class ProbeInput(BaseModel):
    cases:list[dict]=Field(min_length=1,max_length=20)


async def run_worker(db,root,run_id,payload):
    async with LOCK:
        from autototal_traffic import Traffic, TrafficStopped
        traffic=Traffic(root.parent)
        try:
            traffic.assert_ready()
            async with traffic.case(run_id):
                return await _run_worker(db,root,run_id,payload)
        except TrafficStopped as exc:
            lab.activate_run(db,run_id)
            lab.finish_run(db,run_id,dict(vin=payload['vin'],status='error',stage='source_unavailable',
                error=exc.reason,reason=exc.reason,history_reuse=False,
                parts_policy=payload.get('parts_policy','mixed'),skipped_provider_reads=True))


async def _run_worker(db,root,run_id,payload):
    if not lab.activate_run(db,run_id):return
    batch_id=lab.read_case(db,payload['case_id'])['batch_id']
    if batch_id in SOURCE_BARRIERS:
        reason=SOURCE_BARRIERS[batch_id]
        lab.finish_run(db,run_id,dict(vin=payload['vin'],status='error',stage='source_unavailable',error=reason,
            reason=reason,history_reuse=False,parts_policy=payload.get('parts_policy','mixed'),
            worker_revision=os.getenv('RENDER_GIT_COMMIT','unknown'),skipped_provider_reads=True))
        return
    run_root=(root/'runs'/run_id).resolve();run_root.mkdir(parents=True,exist_ok=True)
    (run_root/'input.json').write_text(json.dumps(payload),encoding='utf-8')
    env=dict(os.environ)
    for key in list(env):
        if key.startswith(('WHATSAPP_','META_')) or key in {'OPENAI_API_KEY','ALBATROS_WORKER_RUN_TOKEN','ADMIN_API_TOKEN','RECEPTION_BRIDGE_SECRET','ALBATROS_PROVIDER_STATE_KEY'}:env.pop(key,None)
    env.update(ALBATROS_DATA_DIR=str(run_root),ALBATROS_OFFERING_DIR=str(run_root),ROBOT_ENABLED='false',
               ALBATROS_AUTOTOTAL_CONTROL_DIR=str(root.parent),ALBATROS_QUOTE_TEST_RUN_ID=run_id)
    proc=None
    try:
        from browser_resources import browser_activity
        async with browser_activity():
            proc=await asyncio.create_subprocess_exec(sys.executable,str(Path(__file__).with_name('quote_test_worker.py')),str(run_root),
                env=env,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(proc.wait(),timeout=1500)
        result=json.loads((run_root/'result.json').read_text(encoding='utf-8'))
        result=completed_result(result,proc.returncode)
    except (Exception,asyncio.CancelledError):
        if proc and proc.returncode is None:
            proc.kill();await proc.wait()
        result=dict(status='error',vin=payload['vin'],error='test_interrupted',history_reuse=False)
    from autototal_traffic import SOURCE_STOPS,Traffic
    reasons={result.get(k) for k in ('error','reason','technical_error_category','catalogue_error_category')
             if isinstance(result.get(k),str)}
    reasons.update(f.get('category') for f in result.get('parts_read_failures') or [] if isinstance(f.get('category'),str))
    barrier=next((x for x in sorted(reasons) if x in SOURCE_STOPS),None)
    if barrier:
        SOURCE_BARRIERS[batch_id]=barrier
        Traffic(root.parent).trip(barrier)
    lab.finish_run(db,run_id,result)


def install(app,data_root,require_master):
    root=Path(data_root)/'quote_test_lab';db=root/'laboratory.sqlite3'
    lab.recover_interrupted(db)
    def access(request,mutation=False):
        require_master(request)
        if mutation and request.headers.get('x-human-action')!='quote-test-lab':
            raise HTTPException(403,'Acțiune de laborator neconfirmată.')
    def handle(fn,*args):
        try:return fn(*args)
        except ValueError as exc:raise HTTPException(409,str(exc)) from None

    def source_ready(*,queue=False):
        from autototal_traffic import Traffic
        state=Traffic(data_root).status()
        if not state['allowed']:
            raise HTTPException(409,dict(reason=state['reason'],message='AutoTotal este oprit. Este necesară verificarea explicită a sursei sau eliberarea bugetului de citiri.'))
        if queue:
            with lab.connect(db) as con:
                if con.execute("SELECT 1 FROM lab_runs WHERE state IN ('queued','running') LIMIT 1").fetchone():
                    raise HTTPException(409,'Există deja teste active; nu se adaugă un lot suprapus.')

    @app.get('/acuratete/teste')
    def page(request:Request):
        access(request)
        return FileResponse(Path(__file__).parent/'static'/'quote_test_lab.html',headers={'Cache-Control':'no-store'})

    @app.get('/static/quote_test_comparison.js')
    def comparison_script(request:Request):
        access(request)
        return FileResponse(Path(__file__).parent/'static'/'quote_test_comparison.js',media_type='application/javascript',headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/quote-tests')
    def listing(request:Request):
        access(request);value=lab.dashboard(db,preview=os.getenv('ALBATROS_QUOTE_LAB_PREVIEW')=='true')
        value['preview']=os.getenv('ALBATROS_QUOTE_LAB_PREVIEW')=='true'
        from autototal_traffic import Traffic
        value['source_traffic']=Traffic(data_root).status()
        return JSONResponse(value,headers={'Cache-Control':'no-store'})

    @app.post('/api/dashboard/master/quote-tests/source/recheck')
    async def recheck_source(data:RecheckInput,request:Request):
        access(request,True)
        from autototal_traffic import Traffic
        import time
        stopped=Traffic(data_root).status().get('stopped') or {}
        if stopped.get('retry_at',0)>time.time():
            return JSONResponse(dict(status='recheck_cooldown',previous_status=stopped['reason'],
                retry_after_seconds=int(stopped['retry_at']-time.time())+1,status_requests=0,catalogue_queries=0))
        from browser_resources import busy_reason,browser_activity
        from quote_test_source_recovery import recheck
        async with LOCK:
            with lab.connect(db) as con:
                if con.execute("SELECT 1 FROM lab_runs WHERE state IN ('queued','running') LIMIT 1").fetchone():
                    raise HTTPException(409,'Există teste active; verificarea sesiunii este amânată.')
            if busy_reason(data_root,include_queued=False):raise HTTPException(409,'Există activitate în browser; verificarea este amânată.')
            async with browser_activity():
                value=await recheck(root,refresh_if_available=data.refresh_if_available)
        from autototal_traffic import Traffic,SOURCE_STOPS
        traffic=Traffic(data_root)
        if value.get('status')=='connected':
            if traffic.recovered(value['checked_at']):SOURCE_BARRIERS.clear()
            else:value=dict(value,status='recovery_not_released',traffic=traffic.status())
        elif value.get('status') in SOURCE_STOPS:
            traffic.trip(value['status'],observed_at=value.get('checked_at'))
        return JSONResponse(value,headers={'Cache-Control':'no-store'})

    @app.post('/api/dashboard/master/quote-tests/reference-probe')
    async def probe_references(data:ProbeInput,request:Request):
        access(request,True)
        from quote_test_dsm import probe
        from browser_resources import browser_activity
        try:
            async with browser_activity():result=await asyncio.wait_for(probe(data.cases),timeout=150)
        except ValueError as exc:raise HTTPException(409,str(exc)) from None
        except Exception:raise HTTPException(503,'Citirea documentelor de referință nu s-a încheiat.') from None
        return JSONResponse({'documents':result},headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/quote-tests/candidate-pool')
    def candidate_pool(request:Request,limit:int=800):
        access(request)
        from quote_test_candidates import pool
        source=Path(data_root)/'dsm_history.sqlite3'
        if not source.exists():raise HTTPException(409,'Copia de istoric nu este disponibilă.')
        return JSONResponse(pool(source,max(20,min(limit,2000))),headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/quote-tests/source-contract')
    async def source_contract(request:Request):
        access(request);source_ready(queue=True)
        from quote_test_source_contract import inspect
        source_url=None
        from urllib.parse import urlsplit
        for folder in sorted((root/'runs').glob('*'),reverse=True):
            try:identity=json.loads((folder/'identity.json').read_text(encoding='utf-8'))
            except (OSError,ValueError):continue
            url=(identity.get('vehicle') or {}).get('url') or ''
            if urlsplit(url).hostname=='www3.eoriginal.ro' and urlsplit(url).path.startswith('/auto/vin/'):
                source_url=url;break
        try:result=await asyncio.wait_for(inspect(source_url),timeout=70)
        except Exception:raise HTTPException(503,'Contractul sursei nu a putut fi citit.') from None
        return JSONResponse({'assets':result},headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/quote-tests/live-candidate-pool')
    async def live_pool(request:Request,offset:int=0):
        access(request)
        if not 0<=offset<=10000:raise HTTPException(400,'Pagină invalidă.')
        from quote_test_dsm import live_candidates
        try:result=await asyncio.wait_for(live_candidates(offset),timeout=30)
        except Exception:raise HTTPException(503,'Lista DSM nu a putut fi citită.') from None
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/quote-tests/cases/{case_id}/source-capabilities')
    async def source_capabilities(case_id:str,request:Request):
        access(request);source_ready(queue=True);run=handle(lab.latest_run,db,case_id)
        if not run:raise HTTPException(409,'Lipsește rezultatul tehnic.')
        result=run.get('result') or {};pairs=[]
        for detail in result.get('operation_details') or []:
            try:tid=json.loads(detail['operation']['reference'])[0]
            except (KeyError,ValueError,TypeError):continue
            for v in detail.get('variants') or []:
                if v.get('work_id') is not None:pairs.append((tid,v['work_id']))
        if not pairs:raise HTTPException(409,'Lipsesc ID-urile operațiilor din sursă.')
        from quote_test_source_contract import probe
        case=handle(lab.read_case,db,case_id)
        try:result=await asyncio.wait_for(probe(pairs[0][0],[w for t,w in pairs if t==pairs[0][0]],parts_policy=case['data'].get('parts_policy','mixed')),timeout=70)
        except Exception:raise HTTPException(503,'Citirea capabilităților tehnice nu s-a încheiat.') from None
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    @app.post('/api/dashboard/master/quote-tests/batches')
    def batch(data:BatchInput,request:Request):
        access(request,True);return {'id':lab.create_batch(db,data.title)}

    @app.post('/api/dashboard/master/quote-tests/batches/{batch_id}/cases')
    def add(batch_id:str,data:CaseInput,request:Request):
        access(request,True);return {'id':handle(lab.add_case,db,batch_id,data.data)}

    @app.post('/api/dashboard/master/quote-tests/cases/{case_id}')
    def update(case_id:str,data:CaseInput,request:Request):
        access(request,True)
        original=handle(lab.read_case,db,case_id)['data']
        value=dict(data.data)
        value.setdefault('vin',original['vin'])
        for doc in (value.get('references') or {}).values():doc.setdefault('vin',original['vin'])
        handle(lab.update_case,db,case_id,value,data.revision);return {'ok':True}

    @app.get('/api/dashboard/master/quote-tests/cases/{case_id}')
    def detail(case_id:str,request:Request):
        access(request);return handle(lab.public_case,db,case_id)

    @app.get('/api/dashboard/master/quote-tests/cases/{case_id}/native-source-snapshots')
    def native_source_snapshots(case_id:str,request:Request):
        access(request);run=handle(lab.latest_run,db,case_id)
        if not run:return {'records':[],'complete':False}
        folder=root/'runs'/run['id']/'native-source-snapshots';records=[]
        for path in sorted(folder.glob('*.json'))[:240]:
            try:record=json.loads(path.read_text(encoding='utf-8'))
            except (OSError,ValueError):continue
            if record.get('binding_sha256')!=run['input_hash']:
                raise HTTPException(409,'Captura tehnică nu aparține intrării sigilate.')
            records.append(record)
        return JSONResponse(dict(records=records,complete=run['state'] in {'finished','error'},
            binding_sha256=run['input_hash'],kind='native_technical_responses_only'),headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/quote-tests/cases/{case_id}/identity-diagnostic')
    def identity_diagnostic(case_id:str,request:Request):
        access(request);run=handle(lab.latest_run,db,case_id)
        if not run:raise HTTPException(409,'Lipsește rularea de catalog.')
        path=root/'runs'/run['id']/'identity.json'
        try:payload=json.loads(path.read_text(encoding='utf-8'))
        except (OSError,ValueError):raise HTTPException(409,'Identificarea nu este încă disponibilă.') from None
        from quote_test_identity import diagnostics
        return JSONResponse(diagnostics(payload),headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/quote-tests/cases/{case_id}/native-facts')
    async def native_facts(case_id:str,request:Request):
        access(request);source_ready(queue=True);case=handle(lab.read_case,db,case_id)
        from quote_test_native_facts import probe
        from browser_resources import browser_activity
        try:
            async with browser_activity():
                result=await asyncio.wait_for(probe(case['data']['vin'],case['data']['intake'],case['data']['vehicle']),timeout=170)
        except Exception:raise HTTPException(503,'Citirea faptelor native nu s-a încheiat.') from None
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/quote-tests/cases/{case_id}/progress')
    def progress(case_id:str,request:Request):
        access(request);handle(lab.read_case,db,case_id)
        run=handle(lab.latest_run,db,case_id)
        if not run:return {'state':'pending'}
        # A run ID comes exclusively from our database, never a caller path.
        folder=root/'runs'/run['id'];value={};catalogue={}
        for filename,destination in [('result.json',value),('catalogue.json',catalogue)]:
            try:destination.update(json.loads((folder/filename).read_text(encoding='utf-8')))
            except (OSError,ValueError):pass
        from quote_test_worker import failure_category
        shown={k:value.get(k) for k in ('stage','status','exception_type','locations','blocked_read_count','blocked_paths','catalogue_error_category','last_read','identity_status','labour_status','technical_error_category','technical_exception','parts_status','parts_phase','catalogue_assets','article_schemas')}
        shown.update(state=run['state'],catalogue_status=catalogue.get('status'),
                     products_captured=len(value.get('part_candidates') or catalogue.get('products') or []),operations_captured=len(value.get('operations') or []))
        if catalogue.get('status')=='error':shown['catalogue_error_category']=failure_category(catalogue.get('message'))
        return JSONResponse(shown,headers={'Cache-Control':'no-store'})

    @app.post('/api/dashboard/master/quote-tests/cases/{case_id}/read-advisor')
    async def read_advisor(case_id:str,request:Request):
        access(request,True)
        from quote_test_dsm import read_advisor
        from browser_resources import browser_activity
        case=handle(lab.read_case,db,case_id)
        try:
            async with browser_activity():doc=await asyncio.wait_for(read_advisor(case['data']),timeout=90)
        except ValueError as exc:raise HTTPException(409,str(exc)) from None
        except Exception:raise HTTPException(503,'Citirea DSM nu s-a încheiat. Datele anterioare sunt păstrate.') from None
        value=dict(case['data']);value['references']={**value['references'],'advisor':doc}
        handle(lab.update_case,db,case_id,value,case['revision'])
        return lab.public_case(db,case_id)

    @app.post('/api/dashboard/master/quote-tests/cases/{case_id}/run')
    async def run(case_id:str,request:Request,background_tasks:BackgroundTasks):
        access(request,True)
        if os.getenv('ALBATROS_QUOTE_LAB_PREVIEW')=='true':
            raise HTTPException(409,'Previzualizare locală. Rularea din catalog va folosi sesiunile robotului în Render.')
        source_ready(queue=True)
        run_id,payload=handle(lab.begin_run,db,case_id)
        background_tasks.add_task(run_worker,db,root,run_id,payload)
        return JSONResponse({'run_id':run_id,'state':'queued'},status_code=202)

    @app.post('/api/dashboard/master/quote-tests/cases/{case_id}/review')
    def review(case_id:str,data:ReviewInput,request:Request):
        access(request,True);handle(lab.review_run,db,case_id,data.run_id,data.model_dump())
        return lab.public_case(db,case_id)

    @app.post('/api/dashboard/master/quote-tests/cases/{case_id}/operation')
    def operation(case_id:str,data:OperationInput,request:Request):
        access(request,True);case=handle(lab.read_case,db,case_id);run=handle(lab.latest_run,db,case_id)
        if not run or data.reference not in {o['reference'] for o in (run.get('result') or {}).get('operations') or []}:
            raise HTTPException(409,'Operația nu aparține rezultatului acestui caz.')
        value=dict(case['data'],operation_reference=data.reference)
        handle(lab.update_case,db,case_id,value,case['revision']);return {'ok':True}

    @app.post('/api/dashboard/master/quote-tests/batches/{batch_id}/run')
    async def run_batch(batch_id:str,request:Request,background_tasks:BackgroundTasks):
        access(request,True)
        if os.getenv('ALBATROS_QUOTE_LAB_PREVIEW')=='true':raise HTTPException(409,'Previzualizare locală. Rularea din catalog se face în Render.')
        with lab.connect(db) as con:ids=[r[0] for r in con.execute('SELECT id FROM lab_cases WHERE batch_id=?',(batch_id,))]
        source_ready(queue=True)
        queued=[];skipped=[]
        for ident in ids:
            try:run_id,payload=lab.begin_run(db,ident)
            except ValueError as exc:skipped.append(dict(case_id=ident,reason=str(exc)));continue
            queued.append(run_id);background_tasks.add_task(run_worker,db,root,run_id,payload)
        return JSONResponse(dict(queued=len(queued),skipped=skipped),status_code=202)

    @app.get('/api/dashboard/master/quote-tests/export.csv')
    def export(request:Request):
        access(request);state=lab.dashboard(db);out=io.StringIO();writer=csv.writer(out)
        writer.writerow(['Lot','Masina','Deviz DSM','Stare test','Ore robot','Ore oferta consilier','Ore factura','Diferenta ore confirmata','Pozitii diferite','Lipsuri','Validare robot','Repere oferta consilier','Coduri gasite oferta','Procent coduri gasite oferta','Procent confirmate oferta','Repere factura','Coduri gasite factura','Procent coduri gasite factura','Procent confirmate factura'])
        for c in state['cases']:
            d=c['data'];cmp=c['comparison'];h=cmp['hours']
            values=[c['batch_id'],d['registration'],d['work_order_code'],cmp['status'],h['robot'],h['advisor'],h['invoice'],h['invoice_delta'],cmp['differences'],'; '.join(cmp['issues']),(c.get('robot') or {}).get('validation_kind','nevalidat')]
            for stage in ('advisor','invoice'):
                diagnostic=c['coverage']['references'][stage]
                values.extend(diagnostic[k] for k in ('total','found','found_percent','confirmed_percent'))
            # Neutralize spreadsheet formulas in text originating from DSM/imports.
            writer.writerow(["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for v in values])
        return Response('\ufeff'+out.getvalue(),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="comparatii-ofertare.csv"','Cache-Control':'no-store'})

    @app.post('/api/dashboard/master/quote-tests/batches/{batch_id}/prepare')
    def prepare(batch_id:str,request:Request):
        access(request,True)
        from technical_benchmark_cli import load_candidates,candidate_selection
        # Only the existing mirror is read; no import/synchronization is started.
        source=Path(data_root)/'dsm_history.sqlite3'
        if not source.exists():raise HTTPException(409,'Copia de istoric DSM nu este disponibilă în acest mediu.')
        rows,snapshot=load_candidates(source)
        with lab.connect(db) as con:
            if con.execute('SELECT 1 FROM lab_cases WHERE batch_id=?',(batch_id,)).fetchone():
                raise HTTPException(409,'Lotul conține deja cazuri; pregătirea nu le suprascrie.')
        selected=candidate_selection(rows,20);ids=[]
        for c in selected:
            ids.append(handle(lab.add_case,db,batch_id,dict(vin=c['vin'],registration=c.get('registration') or '',vehicle=c['vehicle'],
                work_group=', '.join(c['operation_groups']),work_order_id=c['transaction_id'],work_order_code=c['document_code'],
                intake='',intake_source='',customer_type='unknown',references={})))
        return dict(created=len(ids),ids=ids,snapshot=snapshot,
                    message='Candidați pregătiți. Completează solicitarea inițială și documentele de referință; niciun test nu este declarat executat.')
