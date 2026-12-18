"""Advisor reception checklist. DSM is read-only; only this report is cached."""
import asyncio
import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from dsm_reception_audit import audit
from dsm_reception_photos import category as photo_category, enrich as enrich_photos, IMAGE_EXTENSIONS

TASKS = {}
ERRORS = {}
ATTEMPTS = {}
TTL = 300
SCHEMA_VERSION = 5
SIGNED = {'signed', 'complete', 'completed'}
DOCUMENTS = {
    'handover': ('Proces-verbal predare-primire', ('minutes_of_handing_over_and_receipt_car', 'vehicle_handover', 'handover_protocol', 'delivery_reception', 'proces verbal de predare primire autovehicul')),
    'work_order': ('Comandă de lucru', ('work_order_form', 'service_order', 'work_order', 'working_order', 'repair_order', 'comanda de lucru')),
}


def normalized(value):
    return re.sub(r'[^a-z0-9]+', ' ', unicodedata.normalize('NFKD', str(value)).encode('ascii', 'ignore').decode().lower()).strip()


def state(value):
    if isinstance(value, dict):
        value = next((value[k] for k in ('record_status__code', 'sms_feedback', 'status', 'state') if value.get(k)), '')
    return str(value or '').strip().lower()


def classify(row):
    checks = []
    native = row.get('document_states') or {}
    pictures = row.get('pictures')
    gallery_known = isinstance(pictures, (list, dict))
    pictures = list(pictures.values()) if isinstance(pictures, dict) else pictures or []
    pictures = [p for p in pictures if isinstance(p, dict)]
    gdpr = row.get('gdpr')
    gdpr_state = ('ok' if gdpr == 'signed' else 'missing' if gdpr == 'missing_signed_agreement'
                  else 'registered' if row.get('gdpr_file_present') in (True, 1, '1') else 'review')
    checks.append(dict(key='gdpr', label='Acord GDPR', state=gdpr_state,
        detail='Semnat electronic în DSM' if gdpr_state == 'ok' else
               'Acord înregistrat în DSM; semnătura pe document se verifică în DSM' if gdpr_state == 'registered' else
               'Acord GDPR lipsă' if gdpr_state == 'missing' else 'Stare GDPR neconfirmată'))
    for key, (label, aliases) in DOCUMENTS.items():
        # DSM currently returns unprefixed codes; older versions include the
        # transaction kind. Signatures from another document type never approve this order.
        match = []
        for document, evidence in native.items():
            document = str(document)
            typed = re.match(r'^(\d+)_(.+)$', document)
            if typed:
                if typed[1] != '2':
                    continue
                document = typed[2]
            if normalized(document) in {normalized(a) for a in aliases}:
                match.append((document, state(evidence)))
        saved = any(any(normalized(a) in normalized(p.get('picture', '')) for a in aliases)
                    for p in pictures if str(p.get('extension', '')).lower() == 'pdf')
        signed = any(s in SIGNED for k, s in match)
        status = 'ok' if signed else 'review' if saved else 'missing' if gallery_known else 'review'
        checks.append(dict(key=key, label=label, state=status,
            detail='Semnat în DSM' if signed else 'PDF existent; semnătură de verificat' if saved else
                   'Trimis, dar semnătura nu este confirmată' if match else
                   'Document semnat negăsit pe deviz' if gallery_known else 'Documente neconfirmate'))
    images = [p for p in pictures if str(p.get('extension', '')).lower() in IMAGE_EXTENSIONS]
    categories = [photo_category(row['id'], p, row.get('photo_evidence')) for p in images]
    odo = any(kind == 'km' for kind, source in categories)
    km = 'ok' if odo else 'review' if images or not gallery_known else 'missing'
    checks.append(dict(key='km', label='Poză kilometraj', state=km,
        detail=('Fotografie verificată vizual în galeria DSM' if ('km', 'visual') in categories else 'Fotografie etichetată kilometraj în DSM') if odo else 'Fotografii existente, kilometraj de verificat' if images else 'Fotografie lipsă' if gallery_known else 'Galerie neconfirmată'))
    other = [kind for kind, source in categories if kind != 'km']
    for angle, label in [('front', 'Fotografie unghi față'), ('rear', 'Fotografie unghi spate')]:
        tagged = any(kind == angle for kind, source in categories)
        status = 'ok' if tagged else 'review' if other or not gallery_known else 'missing'
        checks.append(dict(key=angle, label=label, state=status,
            detail=('Fotografie verificată vizual în galeria DSM' if (angle, 'visual') in categories else 'Fotografie etichetată în DSM') if tagged else 'Fotografii existente; unghiul trebuie verificat vizual în DSM' if other else 'Fotografie lipsă' if gallery_known else 'Galerie neconfirmată'))
    from pre_arrival_policy import saved_date
    itp = row.get('itp') or {}
    raw_date = str(itp.get('value') or '').strip()
    parsed = saved_date(raw_date)
    empty = not raw_date or raw_date.startswith('0000-00-00')
    itp_state = 'review' if itp.get('known') is not True else 'ok' if parsed else 'missing' if empty else 'review'
    checks.append(dict(key='itp', label='Data expirării ITP', state=itp_state,
        detail='Completată în Date Mașină: '+parsed.strftime('%d.%m.%Y') if itp_state == 'ok' else
               'Data ITP nu este completată în Date Mașină' if itp_state == 'missing' else 'Data ITP nu a putut fi confirmată în Date Mașină'))
    missing = [c['label'] for c in checks if c['state'] == 'missing']
    review = [c['label'] for c in checks if c['state'] in {'review', 'registered'}]
    return {k: row.get(k) for k in ('id', 'code', 'registration', 'opened_at')} | {
        'checks': checks, 'missing': missing, 'review': review,
        'photo_read_error_types': sorted({e['error_type'] for e in (row.get('photo_evidence') or {}).values() if e.get('error_type')}),
        'status': 'missing' if missing else 'review' if review else 'complete',
        'dsm_url': 'https://s.servicemanager.q-service.ro/special/transaction/index/'+str(row['id'])}


def path(root):
    return Path(root) / 'dsm_reception_review.json'


def cached(root):
    try:
        report = json.loads(path(root).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        report = {'checked_at': None, 'rows': [], 'counts': None, 'errors': []}
    key = str(Path(root).resolve())
    report['refreshing'] = key in TASKS and not TASKS[key].done()
    report['refresh_error'] = ERRORS.get(key)
    return report


async def refresh(root):
    key = str(Path(root).resolve())
    ATTEMPTS[key] = time.monotonic()
    try:
        raw = await audit()
        if raw.get('errors'):
            raise ValueError('Unele devize nu au putut fi citite. Ultimul raport complet este păstrat.')
        await enrich_photos(raw['rows'], root)
        rows = [classify(r) for r in raw['rows']]
        report = {'schema_version': SCHEMA_VERSION, 'checked_at': raw['checked_at'], 'rows': rows, 'errors': [],
                  'counts': {**{s: sum(r['status'] == s for r in rows) for s in ('missing', 'review', 'complete')},
                             'total': len(rows)}, 'read_only': True}
        target = path(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.tmp')
        temporary.write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
        temporary.replace(target)
        ERRORS.pop(key, None)
    except Exception:
        ERRORS[key] = 'Nu am putut actualiza complet datele DSM. Raportul anterior este păstrat; verifică sesiunea DSM și încearcă din nou.'


def start(root, force=False):
    key = str(Path(root).resolve())
    current = cached(root)
    if current['refreshing']:
        return current
    if not force and key in ERRORS and time.monotonic() - ATTEMPTS.get(key, 0) < 60:
        return current
    fresh = False
    if current.get('checked_at') and current.get('schema_version') == SCHEMA_VERSION:
        try:
            fresh = (datetime.now(timezone.utc)-datetime.fromisoformat(current['checked_at'])).total_seconds() < TTL
        except ValueError:
            pass
    if force or not fresh:
        TASKS[key] = asyncio.create_task(refresh(root))
        current['refreshing'] = True
    return current
