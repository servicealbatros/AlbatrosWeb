"""Read-only vehicle questions from recognised technicians, including tomorrow."""
from contextlib import closing
from datetime import datetime, timedelta
import re
import sqlite3
import unicodedata

from dsm_schedule_vehicles import plate, known_label, enrich_appointments


def fold(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', str(text or '').lower()) if not unicodedata.combining(c))


def explicit_question(text):
    return bool(re.search(r'\b(?:ce masina|care (?:e|este) masina|ce model|ce autoturism|marca|modelul|detalii|informatii|info|identifica)\b', fold(text)))


def is_query(text):
    bare = str(text or '').strip().strip('?!.,')
    return explicit_question(text) or bool(re.fullmatch(r'(?:#\s*\d+|(?:APP|PHDEV)\s*-?\s*\d+)', bare, re.I)
        or re.fullmatch(r'[A-Za-z]{1,3}[ \t-]*\d{1,6}(?:[ \t-]*[A-Za-z]){0,3}', bare) and 5 <= len(plate(bare)) <= 10)


def has_plate(text, registration):
    value = plate(registration)
    if not value:
        return False
    return bool(re.search(r'(?<![A-Z0-9])'+'[ \t-]*'.join(map(re.escape, value))+r'(?![A-Z0-9])', text, re.I))


def candidates(db, technician_id, text, reference, matches_reference, now=None):
    from mechanic_schedule_clock import local_time
    current = local_time(now or datetime.now()).replace(tzinfo=None)
    question = fold(text)
    day = (current+timedelta(days=1)).date() if 'maine' in question else current.date() if 'azi' in question or 'astazi' in question else None
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("""SELECT * FROM scheduler_appointments
            WHERE status!='anulat' AND COALESCE(source,'')!='yard_capacity_exercise' ORDER BY start_at""")]
    rows = [r for r in rows if (matches_reference(r, reference) if reference else has_plate(text, r.get('registration')))]
    if day:
        rows = [r for r in rows if str(r['start_at'])[:10] == day.isoformat()]
    else:
        active = [r for r in rows if r['status'] != 'finalizat' and (str(r['end_at'])[:10] >= current.date().isoformat() or r['status'] in {'in_lucru', 'neterminat'})]
        rows = active or rows
    own = [r for r in rows if int(r.get('technician_id') or 0) == technician_id]
    rows = own or rows
    # Daily slices of the same APP identify one car; different jobs need clarification.
    grouped = {}
    for row in rows:
        app_code = re.search(r'\bAPP-\d+\b', str(row.get('dsm_appointment_id') or '')+' '+str(row.get('job_number') or ''), re.I)
        root = app_code[0].upper() if app_code else str(row.get('dsm_native_appointment_id') or row['id'])
        grouped.setdefault((root, plate(row.get('registration'))), row)
    return list(grouped.values())


async def answer(db, technician_id, text, reference, matches_reference):
    rows = candidates(db, technician_id, text, reference, matches_reference)
    if not rows:
        return 'Nu am identificat programarea. Trimite numărul complet de înmatriculare sau codul APP/devizului, de exemplu „Detalii APP-123”.'
    if len(rows) > 1:
        choices = '\n'.join(f"• {r['start_at'][:10]} · {r.get('job_number') or '#'+str(r['id'])}" for r in rows[:5])
        return 'Am găsit mai multe programări. Trimite codul APP pentru mașina dorită:\n'+choices
    row = rows[0]
    await enrich_appointments(db, rows, refresh=True)
    vehicle = str(row.get('vehicle') or '').strip()
    if not vehicle or plate(vehicle) == plate(row.get('registration')):
        vehicle = 'Marca și modelul nu sunt confirmate în fișă; verificare la recepție necesară.'
    elif not known_label(vehicle, row.get('registration')):
        vehicle += ' · model neconfirmat în fișă'
    start, end = datetime.fromisoformat(row['start_at']), datetime.fromisoformat(row['end_at'])
    return (f"{row.get('registration') or 'Fără număr'} · {vehicle}\n"
            f"Programare: {row.get('job_number') or '#'+str(row['id'])}\n"
            f"{start.strftime('%d.%m.%Y %H:%M')}–{end.strftime('%H:%M')}\n"
            f"Lucrare: {row.get('operations') or 'Lucrarea nu este completată; verifică la recepție.'}")
