"""Warranty register and final inspections from explicitly registered workshop staff."""
import re
import sqlite3
import unicodedata

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from offer_send_evidence import phone_key
from registration_text import extract as extract_plate
from dsm_schedule_vehicles import plate
from vehicle_ready import connection

router = APIRouter()
STAFF = {'bogdan': 'Bogdan', 'diana': 'Diana'}
STATUSES = {'open': 'Nouă', 'in_progress': 'În lucru', 'closed': 'Rezolvată'}


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS workshop_staff (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT, active INTEGER NOT NULL DEFAULT 0,
        updated_by TEXT, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    conn.executemany('INSERT OR IGNORE INTO workshop_staff(id,name) VALUES(?,?)', STAFF.items())
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS workshop_staff_phone ON workshop_staff(phone) WHERE phone IS NOT NULL AND phone!=''")
    conn.execute('''CREATE TABLE IF NOT EXISTS workshop_warranties (
        id INTEGER PRIMARY KEY, registration TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL, author_id TEXT NOT NULL, created_by TEXT NOT NULL,
        origin TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', resolution TEXT NOT NULL DEFAULT '',
        version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS workshop_warranty_events (
        id INTEGER PRIMARY KEY, warranty_id INTEGER NOT NULL, actor TEXT NOT NULL,
        status TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    conn.execute('CREATE INDEX IF NOT EXISTS workshop_warranty_status ON workshop_warranties(status,id)')
    from warranty_journal import schema as journal_schema
    journal_schema(conn)


def staff_listing(db):
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        return [dict(id=r['id'], name=r['name'], active=bool(r['active']),
                     phone_registered=bool(r['phone']), masked_phone='•••• '+r['phone'][-4:] if r['phone'] else '')
                for r in conn.execute('SELECT * FROM workshop_staff ORDER BY name')]


def save_staff(db, ident, data, actor):
    if ident not in STAFF or not isinstance(data, dict) or type(data.get('active')) is not bool:
        raise ValueError('Selectează Bogdan sau Diana și confirmă activarea numărului.')
    target = phone_key(data.get('phone'))
    if data['active'] and not target:
        raise ValueError('Completează numărul de WhatsApp al persoanei.')
    with connection(db) as conn:
        conn.execute('BEGIN IMMEDIATE')
        schema(conn)
        if target:
            if conn.execute('SELECT 1 FROM workshop_staff WHERE phone=? AND id!=?', (target, ident)).fetchone():
                raise ValueError('Numărul este deja înregistrat pentru altă persoană.')
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='scheduler_technicians'").fetchone():
                if any(phone_key(r[0]) == target for r in conn.execute('SELECT phone FROM scheduler_technicians')):
                    raise ValueError('Numărul aparține deja unui profil de mecanic. Verifică identitatea înainte de înregistrare.')
        conn.execute('''UPDATE workshop_staff SET phone=COALESCE(NULLIF(?,''),phone),active=?,
            updated_by=?,updated_at=CURRENT_TIMESTAMP WHERE id=?''', (target, int(data['active']), actor, ident))
    return next(row for row in staff_listing(db) if row['id'] == ident)


def staff_for_sender(db, sender):
    target = phone_key(sender)
    if not target:
        return None
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        rows = conn.execute('SELECT id,name FROM workshop_staff WHERE active=1 AND phone=?', (target,)).fetchall()
        return dict(rows[0]) if len(rows) == 1 else None


def create(db, data, actor, origin='dashboard'):
    registration = plate(data.get('registration'))
    description = str(data.get('description') or '').strip()
    reference = str(data.get('reference') or '').strip().upper()
    author = data.get('author_id')
    if not re.fullmatch(r'[A-Z0-9]{5,10}', registration) or not re.search(r'\d', registration):
        raise ValueError('Completează numărul de înmatriculare al mașinii.')
    if not 3 <= len(description) <= 4000 or author not in STAFF:
        raise ValueError('Completează problema (3–4000 de caractere) și persoana care o înregistrează.')
    if reference and not re.fullmatch(r'(?:APP|PHDEV)-\d{1,12}', reference):
        raise ValueError('Codul trebuie să fie APP-… sau PHDEV-…; îl poți lăsa necompletat.')
    with connection(db) as conn:
        schema(conn)
        duplicate = conn.execute('''SELECT id FROM workshop_warranties WHERE registration=? AND description=?
            AND author_id=? AND status!='closed' AND reference=?''', (registration, description, author, reference)).fetchone()
        if duplicate:
            return {'id': duplicate[0], 'duplicate': True}
        cur = conn.execute('''INSERT INTO workshop_warranties(registration,reference,description,author_id,created_by,origin)
            VALUES(?,?,?,?,?,?)''', (registration, reference, description, author, actor, origin))
        conn.execute('INSERT INTO workshop_warranty_events(warranty_id,actor,status,note) VALUES(?,?,?,?)',
                     (cur.lastrowid, actor, 'open', description))
        return {'id': cur.lastrowid, 'duplicate': False}


def update(db, ident, data, actor):
    status, note = data.get('status'), str(data.get('resolution') or '').strip()
    if status not in STATUSES or type(data.get('version')) is not int or len(note) > 4000:
        raise ValueError('Stare sau observații invalide. Reîncarcă garanția.')
    if status == 'closed' and not note:
        raise ValueError('Notează rezolvarea înainte de închiderea garanției.')
    with connection(db) as conn:
        schema(conn)
        if status == 'closed':
            logs = conn.execute('SELECT worked_minutes,parts FROM warranty_journal_messages WHERE warranty_id=? AND voided=0', (ident,)).fetchall()
            if not any(r[0] is not None for r in logs) or not any(r[1] for r in logs):
                raise ValueError('Completează orele lucrate și piesele înainte de închidere. Poți declara 0 ore și „Fără piese” dacă nu s-a intervenit.')
        changed = conn.execute('''UPDATE workshop_warranties SET status=?,resolution=?,version=version+1,
            updated_at=CURRENT_TIMESTAMP WHERE id=? AND version=?''', (status, note, ident, data['version'])).rowcount
        if not changed:
            raise ValueError('Garanția s-a modificat sau nu mai există. Reîncarcă lista.')
        conn.execute('INSERT INTO workshop_warranty_events(warranty_id,actor,status,note) VALUES(?,?,?,?)',
                     (ident, actor, status, note))
    return {'ok': True}


def listing(db, status='', query='', month='', warranty_id=None):
    from warranty_journal import month_value, enrich_rows, summary, today
    month = month_value(month)
    if status not in {'', 'active', *STATUSES} or len(query) > 120:
        raise ValueError('Filtru invalid.')
    where, params = [], []
    if warranty_id is not None:
        if type(warranty_id) is not int or warranty_id <= 0:
            raise ValueError('Garanție selectată invalidă.')
        where.append('w.id=?'); params.append(warranty_id)
    if status == 'active':
        where.append("w.status!='closed'")
    elif status:
        where.append('w.status=?'); params.append(status)
    if query:
        where.append('(w.registration LIKE ? OR w.description LIKE ? OR w.reference LIKE ?)')
        params += ['%'+query+'%']*3
    clause = ' WHERE '+' AND '.join(where) if where else ''
    with connection(db) as conn:
        conn.row_factory = sqlite3.Row
        schema(conn)
        total = conn.execute('SELECT COUNT(*) FROM workshop_warranties w'+clause, params).fetchone()[0]
        rows = [dict(r) for r in conn.execute('''SELECT w.*,s.name AS author_name FROM workshop_warranties w
            JOIN workshop_staff s ON s.id=w.author_id'''+clause+' ORDER BY w.id DESC LIMIT 500', params)]
        for row in rows:
            row['events'] = [dict(e) for e in conn.execute('''SELECT actor,status,note,created_at
                FROM workshop_warranty_events WHERE warranty_id=? ORDER BY id''', (row['id'],))]
        pending = conn.execute("SELECT COUNT(*) FROM workshop_warranties WHERE status!='closed'").fetchone()[0]
        enrich_rows(conn, rows, month)
        monthly = summary(conn, month)
    return {'rows': rows, 'total': total, 'pending': pending, 'staff': staff_listing(db),
            'monthly': monthly, 'today': today().isoformat()}


def fold(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', str(text).lower()) if not unicodedata.combining(c))


def handle_message(db, sender, body, matches, source_id=None):
    staff = staff_for_sender(db, sender)
    if not staff:
        return None
    text = fold(body)
    reference_match = re.search(r'\b(APP|PHDEV)\s*-?\s*(\d{1,12})\b', body, re.I)
    reference = reference_match[1].upper()+'-'+reference_match[2] if reference_match else ''
    without_reference = re.sub(r'\b(?:APP|PHDEV)\s*-?\s*\d+\b', '', body, flags=re.I)
    registration = extract_plate(without_reference)
    if not registration:
        argument = re.sub(r'^\s*(?:(?:am\s+)?(?:masina\s+)?verificat(?:a)?|garant(?:ie|ii|ia))\b[\s:—–-]*', '', fold(without_reference))
        extended = re.match(r'^([a-z]{1,3})[ \t-]*(\d{1,6})[ \t-]*([a-z]{0,3})(?![a-z0-9])', argument)
        if extended and extended[1] not in {'cam', 'am', 'zi', 'azi', 'in', 'si', 'cu', 'de', 'din', 'pe', 'sa'} and extended[3] not in {'ore', 'ora', 'min', 'h'}:
            registration = ''.join(extended.groups()).upper()
    actor = 'workshop-staff:'+staff['id']
    case = 'workshop-staff:'+staff['id']
    help_text = ('Pentru o garanție: „PH12ABC garanție”, apoi problema, orele și piesele. '
                 'Pentru controlul final: „PH12ABC verificat”, „Verificat PH12ABC” sau „Verificat APP-123”.')
    acknowledgement = fold(without_reference)
    if registration:
        identifier = '[ \\t-]*'.join(map(re.escape, registration.lower()))
        acknowledgement = re.sub(r'(?<![a-z0-9])'+identifier+r'(?![a-z0-9])', '', acknowledgement)
    acknowledgement = ' '.join(acknowledgement.strip(' \t\r\n—–:-,;.!').split())
    positive = re.fullmatch(r'(?:am verificat|(?:masina )?(?:este )?verificat(?:a)?|verificat(?:a)? masina)', acknowledgement)
    references = {(m[1].upper(), m[2]) for m in re.finditer(r'\b(APP|PHDEV)\s*-?\s*(\d{1,12})\b', body, re.I)}
    from warranty_journal import receive
    journal_reply = receive(db, staff, body, registration, reference, source_id, inspection=bool(positive))
    if journal_reply:
        return journal_reply
    if positive and len(references) <= 1 and '?' not in body and not re.search(r'\b(?:nu|inca|neverificat\w*)\b', text):
        from warranty_journal import clear_focus
        clear_focus(db, staff['id'])
        if not reference and not registration:
            return {'message': 'Pentru ce mașină ai efectuat controlul final? '+help_text, 'case_id': case}
        from vehicle_ready import listing as ready_listing, verify
        with connection(db) as conn:
            conn.row_factory = sqlite3.Row
            candidates = [dict(r) for r in conn.execute("SELECT * FROM scheduler_appointments WHERE status='finalizat' AND COALESCE(source,'')!='yard_capacity_exercise'")]
        candidates = [r for r in candidates if (matches(r, reference) if reference else True)
                      and (plate(r.get('registration')) == registration if registration else True)]
        if len(candidates) != 1:
            return {'message': 'Nu pot confirma o singură lucrare terminată. Trimite codul APP exact; nu am bifat nicio mașină.', 'case_id': case}
        row = candidates[0]
        ready = ready_listing(db, int(row['id']))
        if not ready:
            return {'message': 'Mașina nu poate fi bifată încă: verifică în Dashboard confirmarea mecanicului și controlul strângerilor.', 'case_id': case}
        item = ready[0]
        if item['inspected']:
            return {'message': f"{item['registration']} este deja verificată de {item['engineer_name']}. Bifa a rămas neschimbată.", 'case_id': 'inspection:'+str(row['id'])}
        try:
            verify(db, int(row['id']), {'verified': True, 'engineer_name': staff['name'], 'updated_at': item['updated_at']}, actor)
        except ValueError as exc:
            return {'message': str(exc), 'case_id': case}
        return {'message': f"{item['registration']} · {item['job_number']} — mașină verificată de {staff['name']}. Bifa este salvată în Dashboard. Recepția poate verifica mesajul către client.",
                'case_id': 'inspection:'+str(row['id'])}
    return {'message': 'Nu am înregistrat o garanție și nu am bifat vreo mașină. '+help_text, 'case_id': case}


def require_dashboard(request):
    if not getattr(request.state, 'dashboard_user', None):
        raise HTTPException(401, 'Autentificare necesară.')


@router.get('/cereri/garantii', response_class=HTMLResponse)
def page(request: Request):
    require_dashboard(request)
    from app import BASE
    return HTMLResponse((BASE/'static'/'warranties.html').read_text(encoding='utf-8'))


@router.get('/api/dashboard/warranties')
def get_warranties(request: Request, status: str = 'active', q: str = '', month: str = '', warranty_id: int | None = None):
    require_dashboard(request)
    from app import DB_PATH
    try:
        return JSONResponse(listing(DB_PATH, status, q, month, warranty_id), headers={'Cache-Control': 'no-store'})
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get('/api/dashboard/warranties/count')
def count_warranties(request: Request):
    require_dashboard(request)
    from app import DB_PATH
    with connection(DB_PATH) as conn:
        schema(conn)
        pending = conn.execute("SELECT COUNT(*) FROM workshop_warranties WHERE status!='closed'").fetchone()[0]
    return JSONResponse({'pending': pending}, headers={'Cache-Control': 'no-store'})


@router.post('/api/dashboard/warranties')
async def new_warranty(request: Request):
    from app import DB_PATH, _require_local_vehicle_action
    _require_local_vehicle_action(request, request.headers.get('X-Human-Action'), 'manage-warranty')
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(422, 'Date invalide.')
    try:
        return create(DB_PATH, data, request.state.dashboard_user)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post('/api/dashboard/warranties/{ident}')
async def edit_warranty(ident: int, request: Request):
    from app import DB_PATH, _require_local_vehicle_action
    _require_local_vehicle_action(request, request.headers.get('X-Human-Action'), 'manage-warranty')
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(422, 'Date invalide.')
    try:
        return update(DB_PATH, ident, data, request.state.dashboard_user)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get('/api/dashboard/workshop-staff')
def get_staff(request: Request):
    require_dashboard(request)
    from app import DB_PATH
    return JSONResponse({'staff': staff_listing(DB_PATH)}, headers={'Cache-Control': 'no-store'})


@router.post('/api/dashboard/warranties/{ident}/messages')
async def append_message(ident: int, request: Request):
    from app import DB_PATH, _require_local_vehicle_action
    from warranty_journal import append
    _require_local_vehicle_action(request, request.headers.get('X-Human-Action'), 'manage-warranty')
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(422, 'Date invalide.')
    try:
        return append(DB_PATH, ident, data, request.state.dashboard_user)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post('/api/dashboard/warranties/{ident}/messages/{entry}/void')
async def void_message(ident: int, entry: int, request: Request):
    from app import DB_PATH, _require_local_vehicle_action
    from warranty_journal import void
    _require_local_vehicle_action(request, request.headers.get('X-Human-Action'), 'correct-warranty-entry')
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(422, 'Date invalide.')
    try:
        return void(DB_PATH, ident, entry, data.get('reason'), request.state.dashboard_user)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/api/dashboard/master/workshop-staff/{ident}')
async def edit_staff(ident: str, request: Request):
    from app import DB_PATH, _master_access
    _master_access(request)
    if request.headers.get('X-Human-Action') != 'register-workshop-staff':
        raise HTTPException(403, 'Confirmă înregistrarea numărului persoanei.')
    try:
        return save_staff(DB_PATH, ident, await request.json(), getattr(request.state, 'dashboard_user', '') or 'administrator')
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
