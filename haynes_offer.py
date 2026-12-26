"""Persist a native read against its offer; merge only into unchanged, empty labour.

The immutable read lives in the bridge database. Every offer read projects it
into the draft, without a second writer racing the advisor's draft JSON file.
Saving the offer materializes the same rows through the normal draft route.
"""
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from fastapi import HTTPException
from pydantic import Field
from haynes_local_bridge import Strict, NewJob, digest, store
from dsm_haynes import vin_value

FIELDS=dict(operation='',labour_operations=[],additional_operation='',additional_hours=0,
            technical_hours=0,expected_hours=0,booking_hours=0,labour_price_ron=0,hourly_rate_ron=200,
            labour_reviewed=False)
ACTIVE={'queued','running'}
MESSAGES={
    'queued':'Cererea de timpi este trimisă laptopului.',
    'running':'Robotul citește timpii din Haynes pe laptop.',
    'ready':'Timpii Haynes sunt disponibili pentru ofertă.',
    'needs_verification':'Timpii găsiți necesită verificarea operațiilor lipsă sau a suprapunerilor.',
    'login_required':'Reconectează contul DSM de mecanic pe laptop.',
    'human_verification_required':'Rezolvă manual verificarea de securitate pe laptop.',
    'vehicle_mismatch':'Mașina din fila DSM nu corespunde ofertei.',
    'vehicle_not_identified':'Mașina nu are identificarea Haynes confirmată în deviz.',
    'document_changed':'Devizul s-a schimbat în timpul citirii. Reia explicit căutarea.',
    'read_forbidden':'Furnizorul a refuzat citirea; robotul s-a oprit.',
    'source_contract_changed':'Formatul Haynes nu mai corespunde cititorului; timpul nu este completat.',
    'provider_unavailable':'Citirea nu s-a încheiat. Verifică sesiunea de pe laptop.',
    'worker_unavailable':'Laptopul s-a deconectat. Reconectează extensia și reia explicit căutarea.',
    'expired':'Citirea a expirat. Reconectează laptopul și reia căutarea.',
    'revoked':'Conectarea laptopului a fost oprită.'}
MESSAGES['request_changed']='Cererea s-a schimbat sau a fost arhivată. Timpii vechi nu completează oferta actuală.'


class Start(Strict):
    query: str = Field(default='',max_length=1200)
    worker_id: str = Field(default='',max_length=40)
    gearbox: str = Field(default='',max_length=100)


def archived_request(db_path,request_id):
    path=Path(db_path)
    if not path.exists():return False
    # Inspect existing membership without running the archival synchronizer.
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='request_archive'").fetchone():return False
        return bool(db.execute('SELECT 1 FROM request_archive WHERE request_id=?',(request_id,)).fetchone())


def is_archived(core,request_id):
    return archived_request(core.DB_PATH,request_id) if hasattr(core,'DB_PATH') else request_id in core._archive_ids()


def request_hash(row):
    return digest(json.dumps([int(row['id']),str(row.get('vin') or '').strip().upper(),str(row.get('symptom') or ''),str(row.get('status') or '')],ensure_ascii=False))


def labour_hash(draft):
    # Empty forms saved while a read runs have the same baseline as an empty draft.
    values={k:draft.get(k,default) for k,default in FIELDS.items()}
    for k,default in FIELDS.items():
        if isinstance(default,(int,float)) and not isinstance(default,bool):
            try:values[k]=float(values[k])
            except (TypeError,ValueError):values[k]=str(values[k])
    return digest(json.dumps(values,sort_keys=True,ensure_ascii=False,separators=(',',':')))


def empty_labour(draft):
    return (not draft.get('labour_reviewed') and not draft.get('operation') and not draft.get('labour_operations')
            and not draft.get('additional_operation')
            and not any(draft.get(k) for k in ('technical_hours','expected_hours','booking_hours','labour_price_ron','additional_hours')))


def matching_workers(row,bridge=None):
    bridge=bridge or store()
    if not bridge.path.exists():return []
    vin=str(row.get('vin') or '').strip().upper()
    return [w for w in bridge.workers() if w['connected'] and w['document']['vin']==vin]


def start(core,request_id,body,bridge=None):
    bridge=bridge or store();row=core._request_by_id(request_id)
    if not row:raise HTTPException(404,'Cererea nu a fost găsită.')
    if is_archived(core,request_id) or str(row.get('status') or '').lower() in {'anulat','cancelled','canceled'}:
        raise HTTPException(409,'Cererea este anulată sau arhivată. Restaureaz-o înainte de ofertare.')
    if row.get('source')=='dsm_accepted_offer':raise HTTPException(409,'Oferta DSM importată nu este o ciornă editabilă.')
    try:vin_value(row.get('vin'))
    except Exception:raise HTTPException(409,'Confirmă VIN-ul ofertei înainte de extragerea timpilor.') from None
    workers=matching_workers(row,bridge)
    if body.worker_id:workers=[w for w in workers if w['id']==body.worker_id]
    if len(workers)!=1:
        raise HTTPException(409,'Conectează un singur laptop Haynes la un deviz al aceleiași mașini, din Master → Haynes de pe laptop.')
    query=(body.query or str(row.get('symptom') or '')).strip()
    if len(query)<3:raise HTTPException(422,'Completează lucrarea pentru care dorești timpii Haynes.')
    core._require_brake_axle({**row,'symptom':query})
    raw=core._load_offer_drafts().get(str(request_id)) or {}
    binding=dict(request_id=request_id,request_sha256=request_hash(row),draft_sha256=labour_hash(raw),empty=empty_labour(raw))
    old=bridge.for_offer(request_id)
    if (old and old['status'] in ACTIVE and old['worker_id']==workers[0]['id']
            and old['input'].get('offer')==binding and old['input']['query']==query and old['input']['gearbox']==body.gearbox):
        return dict(ok=True,id=old['id'],status=old['status'],pipeline='haynes_local_offer',duplicate=True)
    job=bridge.enqueue(NewJob(worker_id=workers[0]['id'],query=query,gearbox=body.gearbox),offer_binding=binding)
    return dict(ok=True,**job,pipeline='haynes_local_offer',offer_url=f'/oferta/{request_id}')


def current(request_id,row,bridge=None):
    job=(bridge or store()).for_offer(request_id)
    if not job:return None
    binding=job['input']['offer']
    if binding.get('superseded'):return None
    if not row or request_hash(row)!=binding.get('request_sha256'):
        return dict(job,status='request_changed')
    if job['status']=='queued' and not job['worker_connected']:return dict(job,status='worker_unavailable')
    return job


def catalogue(request_id,row,bridge=None):
    job=current(request_id,row,bridge)
    if not job:return None
    status=job['status'];result=dict(job.get('result') or {})
    ready=status=='ready' and result.get('status')=='ready'
    return dict(result,request_id=request_id,vin=row.get('vin') if row else '',symptom=job['input']['query'],
        source=result.get('source') or 'HaynesPro — DSM mecanic, laptop',
        status='ready' if ready else 'running' if status in ACTIVE else 'needs_verification',
        detected_operations=job['input']['operations'],
        # Unverified compound norms must never reach the legacy auto-sum path.
        resolved_operations=result.get('resolved_operations',[]) if ready else [],
        unresolved_operations=[] if ready else job['input']['operations'],
        technical_hours=result.get('technical_hours') if ready else 0,
        message=MESSAGES.get(status,'Datele cererii s-au schimbat. Reia căutarea pentru oferta actuală.'))


def project(request_id,raw,row,defaults,bridge=None):
    job=current(request_id,row,bridge)
    if not job:return raw,'not_started'
    if job['status']=='request_changed':return raw,'request_changed'
    if job['status']!='ready':return raw,'waiting' if job['status'] in ACTIVE else 'needs_verification'
    result=catalogue(request_id,row,bridge)
    if result['status']!='ready' or len(result.get('resolved_operations',[]))!=1:return raw,'needs_verification'
    native=result['resolved_operations'][0]
    saved=raw.get('labour_operations') or []
    if (len(saved)==1 and saved[0].get('id')==native['id']
            and saved[0].get('name')==(native.get('haynes_operation') or native['canonical'])
            and saved[0].get('source')==native['selected_time_source']
            and saved[0].get('hours')==native['technical_hours'] and raw.get('technical_hours')==native['technical_hours']):
        return raw,'already_in_draft'
    binding=job['input']['offer']
    if not binding['empty'] or labour_hash(raw)!=binding['draft_sha256'] or not empty_labour(raw):
        return raw,'advisor_values_kept'
    technical=defaults(result)
    try:hourly=float(raw['hourly_rate_ron'] if raw.get('hourly_rate_ron') is not None else technical['hourly_rate_ron'])
    except (TypeError,ValueError):return raw,'needs_verification'
    if not math.isfinite(hourly) or hourly<=0 or native['technical_hours']>100:return raw,'needs_verification'
    labour=dict(operation=technical['operation'],technical_hours=technical['technical_hours'],
        expected_hours=technical['expected_hours'],booking_hours=technical['booking_hours'],hourly_rate_ron=hourly,
        labour_price_ron=round(technical['expected_hours']*hourly,2),labour_reviewed=False,
        labour_operations=[dict(id=r['id'],name=r.get('haynes_operation') or r['canonical'],hours=r['technical_hours'],
            source=r['selected_time_source'],status='confirmed',source_work_id=r['source_work_id']) for r in result['resolved_operations']],
        haynes_local_job_id=job['id'])
    from offer_pricing import labour_pricing
    labour.update(labour_pricing(labour['labour_price_ron'],vat_percent=raw.get('labour_vat_percent')))
    return dict(raw,**labour),'added_to_draft'


def view(core,request_id,bridge=None):
    row=core._request_by_id(request_id)
    if not row:raise HTTPException(404,'Cererea nu a fost găsită.')
    if is_archived(core,request_id):row=dict(row,status='archived')
    bridge=bridge or store();job=current(request_id,row,bridge)
    raw=core._load_offer_drafts().get(str(request_id)) or {}
    draft,application=project(request_id,raw,row,core._partial_tech_defaults,bridge)
    result=(job or {}).get('result') or {};status=(job or {}).get('status') or 'not_started'
    return dict(ok=True,id=job['id'] if job else None,status=status,application=application,
        message=MESSAGES.get(status,'Conectează laptopul și pornește extragerea timpilor din Haynes.'),
        connected_laptops=len(matching_workers(row,bridge)),
        operations=result.get('resolved_operations',[]),missing_operations=result.get('unresolved_operations',[]),
        draft_patch={k:draft[k] for k in (*FIELDS,'haynes_local_job_id') if k in draft} if application=='added_to_draft' else None)
