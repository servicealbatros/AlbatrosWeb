"""Scoped laptop worker: receive native Haynes norms, never browser credentials."""
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
import uuid
import zipfile
from typing import Annotated, Literal
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from dsm_haynes import resolve, query_terms, hours

WORKER_PATHS = {'/api/haynes-local/pair','/api/haynes-local/claim','/api/haynes-local/result','/api/haynes-local/preview','/api/haynes-local/heartbeat'}
SOURCE = 'HaynesPro — citire locală din contul de mecanic'
BASE = Path(__file__).parent


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Identity(Strict):
    transaction_id: str = Field(pattern=r'^[1-9][0-9]{0,15}$')
    vin: str = Field(pattern=r'^[A-HJ-NPR-Z0-9]{17}$')
    model_id: str = Field(pattern=r'^[1-9][0-9]{0,15}$')
    repair_type_id: str = Field(pattern=r'^[1-9][0-9]{0,15}$')
    vehicle: str = Field(default='',max_length=160)


class Pair(Strict):
    code: str = Field(min_length=30,max_length=80)
    label: str = Field(min_length=1,max_length=60)
    document: Identity


class Heartbeat(Strict):
    document: Identity


class NewJob(Strict):
    worker_id: str = Field(min_length=30,max_length=40)
    query: str = Field(min_length=3,max_length=1200)
    gearbox: str = Field(default='',max_length=100)


class NativeRow(Strict):
    source_work_id: str = Field(pattern=r'^[1-9][0-9]{0,15}$')
    operation: str = Field(min_length=3,max_length=400)
    source_time_raw: str = Field(pattern=r'^\d{1,3}(?:[.,]\d{1,4})?$')
    technical_hours: float = Field(gt=0,le=200,allow_inf_nan=False)
    time_unit: Literal['h']
    model_id: str = Field(pattern=r'^[1-9][0-9]{0,15}$')
    repair_type_id: str = Field(pattern=r'^[1-9][0-9]{0,15}$')
    category_path: list[Annotated[str, Field(max_length=120)]] = Field(default_factory=list,max_length=8)


class Included(Strict):
    description: str = Field(min_length=1,max_length=400)
    value: float | None = Field(default=None,ge=0,le=200,allow_inf_nan=False)
    id: str = Field(default='',max_length=40)


class Details(Strict):
    source_work_id: str = Field(pattern=r'^[1-9][0-9]{0,15}$')
    included_operations: list[Included] = Field(default_factory=list,max_length=100)
    additional_operations: list[Included] = Field(default_factory=list,max_length=100)


class LocalResult(Strict):
    status: Literal['read','login_required','human_verification_required','read_forbidden',
                    'provider_unavailable','source_contract_changed','vehicle_mismatch','vehicle_not_identified','document_changed']
    before: Identity | None = None
    after: Identity | None = None
    before_sha256: str = Field(default='',max_length=64)
    after_sha256: str = Field(default='',max_length=64)
    rows: list[NativeRow] = Field(default_factory=list,max_length=3000)
    details: list[Details] = Field(default_factory=list,max_length=100)


class Completion(Strict):
    job_id: str = Field(min_length=30,max_length=40)
    lease_token: str = Field(min_length=30,max_length=80)
    result: LocalResult


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def verified_result(job, result):
    if result.status != 'read':
        return dict(status=result.status,source=SOURCE,read_only=True,technical_hours=None,resolved_operations=[])
    before,after=result.before,result.after
    if (before is None or after is None or before != after or before.vin != job['document']['vin']
            or before.transaction_id != job['document']['transaction_id']
            or (before.model_id,before.repair_type_id) != (job['document']['model_id'],job['document']['repair_type_id'])):
        raise HTTPException(409,'Identitatea vehiculului nu corespunde lucrării cerute.')
    if (not re.fullmatch('[a-f0-9]{64}',result.before_sha256)
            or result.before_sha256 != result.after_sha256):
        raise HTTPException(409,'Documentul s-a schimbat în timpul citirii.')
    unique={}
    for model in result.rows:
        row=model.model_dump()
        if (row['model_id'],row['repair_type_id']) != (before.model_id,before.repair_type_id):
            raise HTTPException(409,'Rând Haynes din altă variantă de vehicul.')
        if hours(row['source_time_raw']) != row['technical_hours']:
            raise HTTPException(422,'Unitatea sau timpul sursă nu este confirmat.')
        if row['source_work_id'] in unique and unique[row['source_work_id']] != row:
            raise HTTPException(409,'Timpi contradictorii pentru aceeași operație.')
        unique[row['source_work_id']]=row
    found,missing=resolve(job['operations'],list(unique.values()),job.get('gearbox',''))
    details={}
    for detail in result.details:
        if detail.source_work_id not in unique or detail.source_work_id in details:
            raise HTTPException(409,'Detaliile nu corespund operațiilor citite.')
        details[detail.source_work_id]=detail
    for row in found:
        detail=details.get(row['source_work_id'])
        row['included_operations']=[x.model_dump() for x in detail.included_operations] if detail else []
        row['additional_operations']=[x.model_dump() for x in detail.additional_operations] if detail else []
        row['details_verified']=detail is not None
        row['selected_time_source']=SOURCE
    total=found[0]['technical_hours'] if len(found)==1 and not missing else None
    complete=total is not None and all(row['details_verified'] for row in found)
    return dict(status='ready' if complete else 'needs_verification',source=SOURCE,read_only=True,
                resolved_operations=found,unresolved_operations=missing,native_candidates=list(unique.values()),
                technical_hours=total,time_unit='h',compound_calculation_pending=len(found)>1,
                dsm_unchanged=True,local_session=True)


class Store:
    def __init__(self,path):self.path=Path(path)

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=10);db.row_factory=sqlite3.Row
        try:
            db.executescript('''CREATE TABLE IF NOT EXISTS pairing(hash TEXT PRIMARY KEY,expires REAL);
              CREATE TABLE IF NOT EXISTS workers(id TEXT PRIMARY KEY,token_hash TEXT UNIQUE,label TEXT,expires REAL,
                revoked INTEGER DEFAULT 0,last_seen REAL,document TEXT);
              CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,worker_id TEXT,status TEXT,input TEXT,result TEXT,
                lease_hash TEXT,lease_expires REAL,result_hash TEXT,created REAL,finished REAL);''')
            with db:yield db
        finally:db.close()

    def code(self):
        code=secrets.token_urlsafe(24)
        with self.db() as db:
            db.execute('DELETE FROM pairing WHERE expires<?',(time.time(),))
            db.execute('INSERT INTO pairing VALUES (?,?)',(digest(code),time.time()+120))
        return dict(code=code,expires_in=120)

    def pair(self,body):
        now=time.time();token=secrets.token_urlsafe(32);ident=str(uuid.uuid4())
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT expires FROM pairing WHERE hash=?',(digest(body.code),)).fetchone()
            if not row or row['expires']<now:raise HTTPException(403,'Codul de conectare nu este valid sau a expirat.')
            db.execute('DELETE FROM pairing WHERE hash=?',(digest(body.code),))
            db.execute('INSERT INTO workers VALUES (?,?,?,?,0,?,?)',
                       (ident,digest(token),body.label,now+8*3600,now,body.document.model_dump_json()))
        return dict(worker_id=ident,token=token,expires_in=8*3600)

    def worker(self,db,authorization):
        if not authorization.startswith('Bearer '):raise HTTPException(401,'Conectare laptop necesară.')
        token=authorization[7:]
        if not 30<=len(token)<=80:raise HTTPException(401,'Conectare laptop necesară.')
        row=db.execute('SELECT * FROM workers WHERE token_hash=?',(digest(token),)).fetchone()
        if not row or row['revoked'] or row['expires']<time.time():raise HTTPException(401,'Reconectează laptopul.')
        return row

    def heartbeat(self,auth,document):
        with self.db() as db:
            row=self.worker(db,auth)
            db.execute('UPDATE workers SET last_seen=?,document=? WHERE id=?',(time.time(),document.model_dump_json(),row['id']))
        return dict(ok=True)

    def enqueue(self,body,*,offer_binding=None):
        from technician_request_worker_v6_time_parse_fix import detect_operations
        operations=detect_operations(body.query)
        if not operations:raise HTTPException(422,'Nu am identificat lucrarea solicitată.')
        if not query_terms(operations):raise HTTPException(422,'Lucrarea nu este încă acoperită de cititorul Haynes local.')
        with self.db() as db:
            worker=db.execute('SELECT * FROM workers WHERE id=?',(body.worker_id,)).fetchone()
            if not worker or worker['revoked'] or worker['expires']<time.time() or time.time()-worker['last_seen']>90:
                raise HTTPException(409,'Laptopul nu este conectat. Activează extensia în fila DSM.')
            ident=str(uuid.uuid4());payload=dict(query=body.query,gearbox=body.gearbox,
                document=json.loads(worker['document']),operations=operations,queries=query_terms(operations))
            if offer_binding is not None:payload['offer']=offer_binding
            db.execute('INSERT INTO jobs(id,worker_id,status,input,created) VALUES (?,?,?,?,?)',
                       (ident,worker['id'],'queued',json.dumps(payload,ensure_ascii=False),time.time()))
        return dict(id=ident,status='queued')

    def for_offer(self,request_id):
        if not self.path.exists():return None
        with self.db() as db:
            row=db.execute("SELECT * FROM jobs WHERE json_extract(input,'$.offer.request_id')=? ORDER BY created DESC LIMIT 1",(int(request_id),)).fetchone()
            if not row:return None
            data=dict(id=row['id'],worker_id=row['worker_id'],status=row['status'],input=json.loads(row['input']),
                      result=json.loads(row['result']) if row['result'] else None)
            worker=db.execute('SELECT * FROM workers WHERE id=?',(row['worker_id'],)).fetchone()
            data['worker_connected']=bool(worker and not worker['revoked'] and worker['expires']>time.time() and time.time()-worker['last_seen']<90)
            if row['status']=='running' and row['lease_expires']<time.time():data['status']='expired'
            return data

    def supersede_offer(self,request_id):
        if not self.path.exists():return
        with self.db() as db:
            db.execute("UPDATE jobs SET input=json_set(input,'$.offer.superseded',1) WHERE json_extract(input,'$.offer.request_id')=?",(int(request_id),))

    def claim(self,auth):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE');worker=self.worker(db,auth);now=time.time()
            db.execute('UPDATE workers SET last_seen=? WHERE id=?',(now,worker['id']))
            # Expired jobs require an explicit new search; no automatic retry against a refused source.
            db.execute("UPDATE jobs SET status='expired' WHERE worker_id=? AND status='running' AND lease_expires<?",(worker['id'],now))
            if db.execute("SELECT 1 FROM jobs WHERE worker_id=? AND status='running'",(worker['id'],)).fetchone():
                return dict(job=None)
            row=db.execute("SELECT * FROM jobs WHERE worker_id=? AND status='queued' ORDER BY created LIMIT 1",(worker['id'],)).fetchone()
            if not row:return dict(job=None)
            lease=secrets.token_urlsafe(32)
            db.execute("UPDATE jobs SET status='running',lease_hash=?,lease_expires=? WHERE id=?",(digest(lease),now+300,row['id']))
            payload=json.loads(row['input'])
            return dict(job=dict({k:payload[k] for k in ('query','gearbox','document','operations','queries')},id=row['id'],lease_token=lease))

    def finish(self,auth,body):
        payload=body.result.model_dump_json();result_hash=digest(payload)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE');worker=self.worker(db,auth)
            row=db.execute('SELECT * FROM jobs WHERE id=? AND worker_id=?',(body.job_id,worker['id'])).fetchone()
            if not row or not secrets.compare_digest(row['lease_hash'] or '',digest(body.lease_token)):
                raise HTTPException(409,'Rezultatul nu aparține acestei rulări.')
            if row['result_hash']==result_hash:return dict(ok=True,duplicate=True)
            if row['status']!='running' or row['lease_expires']<time.time():raise HTTPException(409,'Rularea a expirat sau a fost încheiată.')
            result=verified_result(json.loads(row['input']),body.result)
            db.execute('UPDATE jobs SET status=?,result=?,result_hash=?,finished=? WHERE id=?',
                (result['status'],json.dumps(result,ensure_ascii=False),result_hash,time.time(),row['id']))
        return dict(ok=True,status=result['status'])

    def preview(self,auth,body):
        with self.db() as db:
            worker=self.worker(db,auth)
            row=db.execute('SELECT * FROM jobs WHERE id=? AND worker_id=?',(body.job_id,worker['id'])).fetchone()
            if (not row or row['status']!='running' or row['lease_expires']<time.time()
                    or not secrets.compare_digest(row['lease_hash'] or '',digest(body.lease_token))):
                raise HTTPException(409,'Rularea nu mai este activă.')
            result=verified_result(json.loads(row['input']),body.result)
        return dict(work_ids=sorted({r['source_work_id'] for r in result.get('resolved_operations',[])}))

    def workers(self):
        if not self.path.exists():return []
        with self.db() as db:
            return [dict(id=r['id'],label=r['label'],connected=not r['revoked'] and r['expires']>time.time() and time.time()-r['last_seen']<90,
                document=json.loads(r['document'])) for r in db.execute('SELECT * FROM workers ORDER BY last_seen DESC')]

    def overview(self):
        workers=self.workers()
        with self.db() as db:
            jobs=[dict(id=r['id'],worker_id=r['worker_id'],status=r['status'],input=json.loads(r['input']),
                result=json.loads(r['result']) if r['result'] else None,created=r['created']) for r in db.execute('SELECT * FROM jobs ORDER BY created DESC LIMIT 50')]
        return dict(workers=workers,jobs=jobs)

    def revoke(self,ident):
        with self.db() as db:
            db.execute('UPDATE workers SET revoked=1 WHERE id=?',(ident,))
            db.execute("UPDATE jobs SET status='revoked' WHERE worker_id=? AND status IN ('queued','running')",(ident,))
        return dict(ok=True)


def store():
    return Store(Path(os.getenv('ALBATROS_DATA_DIR','data'))/'haynes_local.sqlite3')


async def limited_json(request,model,max_bytes=1_000_000):
    chunks=[];size=0
    async for chunk in request.stream():
        size+=len(chunk)
        if size>max_bytes:raise HTTPException(413,'Rezultat prea mare.')
        chunks.append(chunk)
    try:return model.model_validate_json(b''.join(chunks))
    except Exception:raise HTTPException(422,'Formatul datelor nu este valid.') from None


def register_routes(app,authorize):
    @app.get('/acuratete/haynes-local')
    async def page(request:Request):
        authorize(request)
        return FileResponse(BASE/'static/haynes_local.html',headers={'Cache-Control':'no-store'})

    @app.get('/api/dashboard/master/haynes-local')
    async def overview(request:Request):
        authorize(request);return store().overview()

    @app.post('/api/dashboard/master/haynes-local/pairing')
    async def code(request:Request):
        authorize(request);return store().code()

    @app.post('/api/dashboard/master/haynes-local/jobs')
    async def enqueue(body:NewJob,request:Request):
        authorize(request);return store().enqueue(body)

    @app.post('/api/dashboard/master/haynes-local/revoke/{worker_id}')
    async def revoke(worker_id:str,request:Request):
        authorize(request);return store().revoke(worker_id)

    @app.get('/api/dashboard/master/haynes-local/extension')
    async def extension(request:Request):
        authorize(request);output=io.BytesIO()
        with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
            for name in ('manifest.json','background.js','reader.js','popup.html','popup.js','README.md'):
                archive.write(BASE/'haynes_mechanic_bridge'/name,arcname=name)
        return Response(output.getvalue(),media_type='application/zip',headers={'Content-Disposition':'attachment; filename=albatros-haynes-local.zip','Cache-Control':'no-store'})

    @app.post('/api/haynes-local/pair')
    async def pair(request:Request):
        from security import POLICY
        client=request.client.host if request.client else 'unknown'
        if not POLICY.rate_limiter.allow('haynes-pair:'+client,8,300):raise HTTPException(429,'Încearcă mai târziu.')
        return store().pair(await limited_json(request,Pair,8000))

    @app.post('/api/haynes-local/heartbeat')
    async def heartbeat(request:Request):
        body=await limited_json(request,Heartbeat,8000)
        return store().heartbeat(request.headers.get('authorization',''),body.document)

    @app.post('/api/haynes-local/claim')
    async def claim(request:Request):
        return store().claim(request.headers.get('authorization',''))

    @app.post('/api/haynes-local/result')
    async def finish(request:Request):
        return store().finish(request.headers.get('authorization',''),await limited_json(request,Completion))

    @app.post('/api/haynes-local/preview')
    async def preview(request:Request):
        return store().preview(request.headers.get('authorization',''),await limited_json(request,Completion))
