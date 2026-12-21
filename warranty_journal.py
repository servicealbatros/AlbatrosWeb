"""Append-only warranty messages, explicit work time, parts and monthly totals."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import re
import sqlite3
import unicodedata
from zoneinfo import ZoneInfo

from vehicle_ready import connection


def today():
    return datetime.now(ZoneInfo('Europe/Bucharest')).date()


def fold(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', str(value).lower()) if not unicodedata.combining(c))


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS warranty_journal_messages (
        id INTEGER PRIMARY KEY, warranty_id INTEGER NOT NULL, author_id TEXT NOT NULL, actor TEXT NOT NULL,
        origin TEXT NOT NULL, body TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '',
        worked_minutes INTEGER, parts TEXT NOT NULL DEFAULT '', work_date TEXT NOT NULL,
        needs_review INTEGER NOT NULL DEFAULT 0, source_id TEXT UNIQUE,
        voided INTEGER NOT NULL DEFAULT 0, void_reason TEXT, voided_by TEXT, voided_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK(worked_minutes IS NULL OR worked_minutes>=0))''')
    conn.execute('CREATE INDEX IF NOT EXISTS warranty_journal_month ON warranty_journal_messages(work_date,warranty_id)')
    conn.execute('''CREATE TABLE IF NOT EXISTS warranty_journal_focus (
        staff_id TEXT PRIMARY KEY, warranty_id INTEGER NOT NULL, expires_at TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS warranty_journal_receipts (
        source_id TEXT PRIMARY KEY, staff_id TEXT NOT NULL, original TEXT NOT NULL, response TEXT NOT NULL)''')


def prepare(conn):
    from workshop_warranties import schema as parent_schema
    conn.row_factory = sqlite3.Row
    parent_schema(conn)


def work_date(value=''):
    try:
        result = date.fromisoformat(value) if value else today()
    except (ValueError, TypeError):
        raise ValueError('Data lucrării trebuie să fie o dată calendaristică validă.')
    if result > today():
        raise ValueError('Înregistrează doar timpul deja lucrat; data este în viitor.')
    return result.isoformat()


def minutes_from_hours(value):
    try:
        number = Decimal(str(value).strip().replace(',', '.')) * 60
    except InvalidOperation:
        raise ValueError('Scrie durata exactă, de exemplu 2,5 ore sau 90 minute.')
    return exact_minutes(number)


def exact_minutes(number):
    if not number.is_finite() or number < 0 or number > 24*60 or number != number.to_integral_value():
        raise ValueError('Durata unei intervenții trebuie să fie între 0 și 24 ore, în minute întregi.')
    return int(number)


def duration(body, *, bare=False):
    text = fold(body)
    label = re.search(r'\b(?:ore|timp|durata)\s*:', text)
    if label:
        text = text[label.start():]
    if bare and re.fullmatch(r'\s*\d+(?:[.,]\d+)?\s*', text):
        return minutes_from_hours(text)
    values = list(re.finditer(r'(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(ore|ora|h|minute|minut|min)(?=\s|$|\d|[.,;:])', text))
    signalled = bool(values or re.search(r'\b(?:ore|ora|h|minute|minut|min|timp|durata|lucrat)\b', text))
    if not signalled:
        return None
    if re.search(r'[-−]\s*\d|\d\s*(?:-|–|pana la|sau)\s*\d|\b(?:nu|n.am|maine|voi lucra|vom lucra|va lucra|urmeaza|de lucrat|estim\w*|aprox\w*|circa|cam|vreo|intre|pana la)\b', text):
        raise ValueError('Precizează timpul efectiv lucrat, fără intervale sau estimări.')
    if not values:
        labelled = re.search(r'\b(?:ore|timp|durata)\s*:\s*(\d+(?:[.,]\d+)?)\b', text)
        if labelled:
            return minutes_from_hours(labelled[1])
        raise ValueError('Scrie durata exactă: „2,5 ore”, „1h30min” sau „90 minute”.')
    hours = [m for m in values if m[2] in {'ore', 'ora', 'h'}]
    mins = [m for m in values if m[2] not in {'ore', 'ora', 'h'}]
    if len(hours) > 1 or len(mins) > 1:
        raise ValueError('Trimite o singură durată pentru fiecare intervenție.')
    result = Decimal(0)
    for match in values:
        amount = Decimal(match[1].replace(',', '.'))
        result += amount * (60 if match[2] in {'ore', 'ora', 'h'} else 1)
    return exact_minutes(result)


def month_value(value=''):
    value = value or today().strftime('%Y-%m')
    if not re.fullmatch(r'\d{4}-\d{2}', value):
        raise ValueError('Selectează luna în formatul an-lună.')
    try:
        date.fromisoformat(value+'-01')
    except ValueError:
        raise ValueError('Lună invalidă.')
    return value


def summary(conn, month):
    total = conn.execute('''SELECT COALESCE(SUM(worked_minutes),0),COUNT(DISTINCT CASE
        WHEN worked_minutes IS NOT NULL THEN warranty_id END),COALESCE(SUM(needs_review),0)
        FROM warranty_journal_messages WHERE voided=0 AND substr(work_date,1,7)=?''', (month,)).fetchone()
    breakdown = [dict(r) for r in conn.execute('''SELECT w.id,w.registration,w.status,
        SUM(m.worked_minutes) AS worked_minutes FROM warranty_journal_messages m
        JOIN workshop_warranties w ON w.id=m.warranty_id
        WHERE m.voided=0 AND m.worked_minutes IS NOT NULL AND substr(m.work_date,1,7)=?
        GROUP BY w.id ORDER BY worked_minutes DESC,w.id''', (month,))]
    return {'month': month, 'worked_minutes': total[0], 'cases_with_hours': total[1],
            'needs_review': total[2], 'rows': breakdown}


def enrich_rows(conn, rows, month):
    from workshop_warranties import STAFF
    for row in rows:
        entries = [dict(r) for r in conn.execute('''SELECT id,author_id,actor,origin,body,reply,worked_minutes,
            parts,work_date,needs_review,voided,void_reason,voided_by,voided_at,created_at
            FROM warranty_journal_messages WHERE warranty_id=? ORDER BY id''', (row['id'],))]
        for entry in entries:
            entry['author_name'] = STAFF.get(entry['author_id'], 'Recepție')
        row['messages'] = entries
        row['worked_minutes'] = sum(e['worked_minutes'] or 0 for e in entries if not e['voided'])
        row['month_minutes'] = sum(e['worked_minutes'] or 0 for e in entries if not e['voided'] and e['work_date'].startswith(month))
        row['has_hours'] = any(e['worked_minutes'] is not None and not e['voided'] for e in entries)
        row['has_parts'] = any(e['parts'] and not e['voided'] for e in entries)
        row['needs_review'] = any(e['needs_review'] and not e['voided'] for e in entries)


def prompt(conn, row):
    entries = conn.execute('SELECT worked_minutes,parts,needs_review FROM warranty_journal_messages WHERE warranty_id=? AND voided=0', (row['id'],)).fetchall()
    if not row['description']:
        return 'Descrie problema și intervenția în garanție.'
    if not any(r['worked_minutes'] is not None for r in entries):
        return 'Câte ore s-au lucrat? Scrie, de exemplu, „2,5 ore”. Se adaugă doar timpul acestei intervenții.'
    if not any(r['parts'] for r in entries):
        return 'Ce piese s-au folosit? Scrie „Piese: …” sau „Fără piese”.'
    total = sum(r['worked_minutes'] or 0 for r in entries)
    if any(r['needs_review'] for r in entries):
        return f'Total înregistrat: {total//60} h {total%60:02d} min. Există mesaje cu durată de clarificat în Dashboard.'
    return f'Date complete: {total//60} h {total%60:02d} min înregistrate. Poți adăuga alte intervenții, cu timpul suplimentar și piesele lor.'


def remember(conn, key, staff, original, response):
    if key:
        conn.execute('INSERT INTO warranty_journal_receipts VALUES(?,?,?,?)', (key, staff, original, json.dumps(response)))
    return response


def receipt(conn, key, staff, original):
    if not key:
        return None
    row = conn.execute('SELECT * FROM warranty_journal_receipts WHERE source_id=?', (key,)).fetchone()
    if not row:
        return None
    if row['staff_id'] != staff or row['original'] != original:
        raise ValueError('Mesajul are un identificator deja folosit. Verifică istoricul înainte de a-l retrimite.')
    return json.loads(row['response'])


def receive(db, staff, body, registration, reference, source_id=None, *, inspection=False):
    text = fold(body)
    trigger = bool(re.search(r'\bgarant(?:ie|ii|ia)\b', text))
    # Final inspections keep their separate exact-job and fastening checks.
    if inspection:
        return None
    scope_text = re.split(r'\bpiese(?:\s+folosite)?\s*[:=\-]', body, maxsplit=1, flags=re.I)[0]
    from mechanic_vehicle_info import has_plate
    if registration and not has_plate(scope_text, registration):
        registration = None
    if reference and reference not in {m[1].upper()+'-'+m[2] for m in re.finditer(r'\b(APP|PHDEV)\s*-?\s*(\d+)\b', scope_text, re.I)}:
        reference = ''
    explicit = re.search(r'\bgarant(?:ie|ii|ia)\s*#\s*(\d+)\b', text)
    key = 'wa:'+str(source_id) if source_id else None
    actor = 'workshop-staff:'+staff['id']
    case = 'workshop-staff:'+staff['id']
    with connection(db) as conn:
        conn.execute('BEGIN IMMEDIATE')
        prepare(conn)
        previous = receipt(conn, key, staff['id'], body)
        if previous:
            return previous
        def finish(message, ident=None):
            return remember(conn, key, staff['id'], body, {'message': message, 'case_id': 'warranty:'+str(ident) if ident else case})
        if explicit and not 0 < int(explicit[1]) <= 9223372036854775807:
            return finish('Numărul garanției nu este valid. Selectează garanția din Dashboard sau scrie numărul mașinii.')
        if trigger and not registration and not explicit and re.search(r'\bgarant(?:ie|ia) noua\b', text):
            return finish('Pentru o garanție nouă, scrie și numărul mașinii. Nu am adăugat ore la garanția precedentă.')
        references = {(m[1].upper(), m[2]) for m in re.finditer(r'\b(APP|PHDEV)\s*-?\s*(\d+)\b', scope_text, re.I)}
        from registration_text import PATTERN
        registrations = {''.join(m.groups()).upper() for m in PATTERN.finditer(scope_text)}
        if len(references) > 1 or len(registrations) > 1:
            return finish('Mesajul indică mai multe lucrări sau mașini. Trimite separat datele fiecărei garanții; nu am adăugat ore.')
        row = None
        if explicit:
            row = conn.execute('SELECT * FROM workshop_warranties WHERE id=?', (int(explicit[1]),)).fetchone()
            if not row or registration and row['registration'] != registration:
                return finish('Nu am asociat mesajul: numărul garanției sau al mașinii nu corespunde.')
        elif trigger or registration:
            if not registration:
                row = conn.execute('''SELECT w.* FROM warranty_journal_focus f JOIN workshop_warranties w ON w.id=f.warranty_id
                    WHERE f.staff_id=? AND f.expires_at>CURRENT_TIMESTAMP AND w.status!='closed' ''', (staff['id'],)).fetchone()
                if not row:
                    return finish('Scrie numărul mașinii: „PH12ABC garanție”, apoi problema, orele și piesele.')
            options = conn.execute("SELECT * FROM workshop_warranties WHERE registration=? AND status!='closed'"+
                                   (' AND reference=?' if reference else ''), (registration, reference) if reference else (registration,)).fetchall()
            new = bool(re.search(r'\bgarant(?:ie|ia) noua\b', text))
            if len(options) > 1 and not new:
                choices = ', '.join('#'+str(r['id']) for r in options)
                return finish('Există mai multe garanții pentru această mașină: '+choices+'. Trimite „Garanție #număr …”.')
            row = row or (options[0] if options and not new else None)
            if row is None:
                if not trigger:
                    return finish('Nu există o garanție deschisă pentru mașină. Începe cu „'+registration+' garanție”.')
                ident = conn.execute('''INSERT INTO workshop_warranties(registration,reference,description,author_id,created_by,origin)
                    VALUES(?,?,'',?,?,'whatsapp')''', (registration, reference, staff['id'], actor)).lastrowid
                conn.execute("INSERT INTO workshop_warranty_events(warranty_id,actor,status,note) VALUES(?,?,'open','')", (ident, actor))
                row = conn.execute('SELECT * FROM workshop_warranties WHERE id=?', (ident,)).fetchone()
        else:
            focus = conn.execute('''SELECT w.* FROM warranty_journal_focus f JOIN workshop_warranties w ON w.id=f.warranty_id
                WHERE f.staff_id=? AND f.expires_at>CURRENT_TIMESTAMP AND w.status!='closed' ''', (staff['id'],)).fetchone()
            if not focus:
                return None
            row = focus
        ident = row['id']
        if reference and reference != row['reference']:
            return finish('Codul din mesaj diferă de garanția selectată. Scrie numărul mașinii și „garanție”; nu am adăugat ore.', ident)
        if text.strip(' .!') in {'stop', 'anuleaza', 'gata', 'multumesc'}:
            conn.execute('DELETE FROM warranty_journal_focus WHERE staff_id=?', (staff['id'],))
            return finish(f'Conversația pentru garanția #{ident} este oprită. Datele rămân în Dashboard; starea garanției se gestionează acolo.', ident)
        stage = prompt(conn, row)
        content = re.sub(r'\bgaran[țt](?:ie|ii|ia)(?:\s*#\s*\d+)?(?:\s+nou[aă])?\b', '', body, flags=re.I)
        if registration:
            pattern = '[ \\t-]*'.join(map(re.escape, registration.lower()))
            content = re.sub(r'(?<![a-z0-9])'+pattern+r'(?![a-z0-9])', '', content, flags=re.I)
        content = re.sub(r'\b(?:APP|PHDEV)\s*-?\s*\d+\b', '', content, flags=re.I).strip(' \t\r\n—–:-,;')
        if content and len(content) < 3 and not (stage.startswith('Câte ore') and re.fullmatch(r'\d+(?:[.,]\d+)?', content)):
            return finish('Descrie problema în câteva cuvinte; nu am înregistrat ore sau piese.', ident)
        parts_match = re.search(r'\bpiese(?:\s+folosite)?\s*[:=\-]\s*(.*)', content, re.I | re.S)
        time_text = content[:parts_match.start()] if parts_match else content
        parts = parts_match[1].strip() if parts_match else ''
        if re.search(r'\b(?:fara piese|nu s.au folosit piese|nicio piesa|niciuna)\b', fold(content)):
            parts = 'Fără piese'
            time_text = re.sub(r'\b(?:fara piese|nu s.au folosit piese|nicio piesa|niciuna)\b', '', fold(time_text))
        stamp = re.search(r'\bdata\s*:\s*(\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4})', content, re.I)
        selected_date = ''
        if stamp:
            selected_date = stamp[1]
            if '.' in selected_date:
                try:
                    selected_date = datetime.strptime(selected_date, '%d.%m.%Y').date().isoformat()
                except ValueError:
                    selected_date = 'invalid'
            time_text = re.sub(re.escape(stamp[0]), '', time_text, flags=re.I)
            parts = re.sub(re.escape(stamp[0]), '', parts, flags=re.I).strip(' ;,')
        minutes, problem = None, ''
        try:
            selected_date = work_date(selected_date)
            minutes = duration(time_text, bare=stage.startswith('Câte ore'))
            if minutes is not None and not source_id:
                raise ValueError('Nu pot confirma înregistrarea orelor. Trimite durata într-un mesaj nou; orele nu au fost adăugate.')
            recorded = conn.execute('SELECT COALESCE(SUM(worked_minutes),0) FROM warranty_journal_messages WHERE warranty_id=? AND voided=0', (ident,)).fetchone()[0]
            if minutes is not None and recorded and re.search(r'\b(?:total|pana acum)\b', fold(time_text)):
                raise ValueError('Există deja ore înregistrate. Trimite doar timpul suplimentar sau corectează în Dashboard; nu am adăugat totalul încă o dată.')
        except ValueError as exc:
            minutes, problem = None, str(exc)
            selected_date = today().isoformat()
        if not parts and minutes is None and not problem and stage.startswith('Ce piese') and not trigger:
            parts = content
        description = re.split(r'\b(?:ore|timp|durata|piese|data)\s*:', content, maxsplit=1, flags=re.I)[0].strip(' \t\r\n—–:-,;')
        if (not row['description'] and description and re.search(r'[a-z]', fold(description)) and not problem
                and not re.search(r'\b(?:ore|ora|h|minute|minut|min|timp|durata|lucrat|fara piese)\b', fold(description))
                and not stage.startswith('Ce piese')):
            conn.execute('UPDATE workshop_warranties SET description=?,version=version+1,updated_at=CURRENT_TIMESTAMP WHERE id=?', (description, ident))
        entry = conn.execute('''INSERT INTO warranty_journal_messages(warranty_id,author_id,actor,origin,body,
            worked_minutes,parts,work_date,needs_review,source_id) VALUES(?,?,?,'whatsapp',?,?,?,?,?,?)''',
            (ident, staff['id'], actor, body, minutes, parts, selected_date, int(bool(problem)), key)).lastrowid
        expiry = (datetime.now(timezone.utc)+timedelta(hours=8)).strftime('%Y-%m-%d %H:%M:%S')
        conn.execute('''INSERT INTO warranty_journal_focus VALUES(?,?,?) ON CONFLICT(staff_id)
            DO UPDATE SET warranty_id=excluded.warranty_id,expires_at=excluded.expires_at''', (staff['id'], ident, expiry))
        row = conn.execute('SELECT * FROM workshop_warranties WHERE id=?', (ident,)).fetchone()
        response = f'Garanția #{ident} pentru {row["registration"]} este înregistrată în Dashboard. '
        if minutes is not None:
            response += f'Am adăugat {minutes//60} h {minutes%60:02d} min pentru {selected_date}. '
        if problem:
            response += 'Mesajul este păstrat, cu durata de clarificat. '+problem+' '
        response += prompt(conn, row)
        conn.execute('UPDATE warranty_journal_messages SET reply=? WHERE id=?', (response, entry))
        return finish(response, ident)


def append(db, ident, data, actor):
    from workshop_warranties import STAFF
    key = str(data.get('request_key') or '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{10,100}', key):
        raise ValueError('Reîncarcă formularul pentru identificarea intervenției.')
    author, body, parts = data.get('author_id'), str(data.get('message') or '').strip(), str(data.get('parts') or '').strip()
    hours = data.get('hours')
    minutes = minutes_from_hours(hours) if hours not in (None, '') else None
    selected_date = work_date(data.get('work_date') or '')
    if author not in STAFF or len(body) > 4000 or len(parts) > 4000 or not (body or parts or minutes is not None):
        raise ValueError('Completează mesajul, timpul sau piesele și persoana care raportează.')
    original = json.dumps({'warranty_id': ident, **data}, sort_keys=True)
    source = 'dashboard:'+key
    with connection(db) as conn:
        conn.execute('BEGIN IMMEDIATE'); prepare(conn)
        previous = receipt(conn, source, author, original)
        if previous:
            return previous
        warranty = conn.execute('SELECT description FROM workshop_warranties WHERE id=?', (ident,)).fetchone()
        if not warranty:
            raise ValueError('Garanția nu există.')
        entry = conn.execute('''INSERT INTO warranty_journal_messages(warranty_id,author_id,actor,origin,body,
            worked_minutes,parts,work_date,source_id) VALUES(?,?,?,'dashboard',?,?,?,?,?)''',
            (ident, author, actor, body, minutes, parts, selected_date, source)).lastrowid
        if not warranty['description'] and len(body) >= 3:
            conn.execute('UPDATE workshop_warranties SET description=?,version=version+1 WHERE id=?', (body, ident))
        conn.execute('UPDATE workshop_warranties SET updated_at=CURRENT_TIMESTAMP WHERE id=?', (ident,))
        return remember(conn, source, author, original, {'ok': True, 'id': entry})


def void(db, ident, entry, reason, actor):
    reason = str(reason or '').strip()
    if not 3 <= len(reason) <= 1000:
        raise ValueError('Notează motivul anulării înregistrării (3–1000 de caractere).')
    with connection(db) as conn:
        prepare(conn)
        row = conn.execute('SELECT * FROM warranty_journal_messages WHERE id=? AND warranty_id=?', (entry, ident)).fetchone()
        if not row:
            raise ValueError('Mesajul nu aparține acestei garanții.')
        if not row['voided']:
            conn.execute('''UPDATE warranty_journal_messages SET voided=1,void_reason=?,voided_by=?,voided_at=CURRENT_TIMESTAMP
                WHERE id=? AND warranty_id=? AND voided=0''', (reason, actor, entry, ident))
    return {'ok': True}


def clear_focus(db, staff_id):
    with connection(db) as conn:
        prepare(conn)
        conn.execute('DELETE FROM warranty_journal_focus WHERE staff_id=?', (staff_id,))
