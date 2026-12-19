"""Read vehicle identity from an exact native appointment, never a plate guess."""
import asyncio
from contextlib import closing
import json
import re
import sqlite3
from datetime import datetime


def plate(value):
    return re.sub('[^A-Z0-9]', '', str(value or '').upper())


def known_label(value, registration=''):
    text = ' '.join(str(value or '').split())
    return bool(len(text.split()) >= 2 and plate(text) != plate(registration)
                and not re.match(r'^(?:APP-|PHDEV-|Programare DSM|Marcă/model)', text, re.I))


def compact_schedule(appointments):
    """Keep every vehicle in the 1,024-character approved WhatsApp variable."""
    def clean(value):
        return ' '.join(str(value or '').split())
    def shorten(value, limit):
        return value if len(value) <= limit else value[:limit-1].rstrip()+'…'
    for operation_limit, vehicle_limit, brief in ((160, 70, False), (60, 55, False), (0, 40, False), (0, 24, True), (0, 16, True)):
        entries = []
        for item in appointments:
            start, end = datetime.fromisoformat(item['start_at']), datetime.fromisoformat(item['end_at'])
            reference = re.search(r'\bAPP-\d+\b', str(item.get('job_number') or ''), re.I) or re.search(r'\bPHDEV-\d+\b', str(item.get('job_number') or ''), re.I)
            reference = reference[0] if reference else '#'+str(item.get('request_id') or item['id'])
            hours = f"{(end-start).total_seconds()/3600:g}".replace('.', ',')
            vehicle = shorten(clean(item.get('vehicle') or 'Marcă/model neconfirmate'), vehicle_limit)
            parts = [start.strftime('%H:%M') if brief else f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}",
                     reference, clean(item.get('registration')), vehicle]
            if operation_limit and item.get('operations'):
                parts.append(shorten(clean(item['operations']), operation_limit))
            parts.append(hours+' h' if brief else 'timp alocat '+hours+' ore')
            entries.append((' ' if brief else ' • ').join(filter(None, parts)))
        result = ' | '.join(entries)
        if len(result) <= 1000:
            return result
    raise ValueError('Programul este prea mare pentru șablonul WhatsApp; verificare la recepție necesară.')


def has_chassis(car):
    """Format/presence check only; this does not claim a VIN decode."""
    value = str(car.get('car_body_series') or '').strip().upper()
    return bool(re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}', value) and len(set(value)) > 1)


def label(car):
    make = ' '.join(str(car.get('car_brand__name') or '').split())
    model = ' '.join(str(car.get('car_model__name') or '').split())
    if not make or not model:
        raise ValueError('Marca și modelul nu sunt confirmate în fișa DSM.')
    result = model if model.casefold().startswith(make.casefold()+' ') else make+' '+model
    if not has_chassis(car):
        return result+' · date DSM de verificat (serie lipsă/incompletă)'
    year = str(car.get('car_manufacture_year') or '')
    if re.fullmatch(r'\d{4}', year) and 1886 <= int(year) <= 2100:
        result += ', '+year
    engine = ' '.join(str(car.get('car_engine') or '').split())
    if engine:
        result += ', '+engine[:100]
    return result


async def read_vehicle(native_id, registration, code=''):
    from dsm_booking_reconciliation import read_appointment
    from dsm_pre_reception import call
    if not str(native_id).isdigit() or not plate(registration):
        raise ValueError('Lipsește programarea DSM exactă.')
    detail = await read_appointment(str(native_id))
    car_id = str(detail.get('carId') or '')
    if (plate(detail.get('carNumber')) != plate(registration) or not car_id.isdigit() or int(car_id) <= 1
            or code.startswith('APP-') and detail.get('code') != code):
        raise ValueError('Identitatea programării DSM nu corespunde.')
    car = await call('/special/car/get_car', {'car_id': car_id})
    if str(car.get('car_id')) != car_id or plate(car.get('car_auto_number')) != plate(registration):
        raise ValueError('Fișa mașinii nu corespunde programării.')
    expected_vin = str(detail.get('carVin') or detail.get('car_body_series') or '').strip().upper()
    if expected_vin and expected_vin != str(car.get('car_body_series') or '').strip().upper():
        raise ValueError('Identitatea mașinii necesită verificare.')
    return {'vehicle': label(car), 'car_id': car_id, 'vin_present': has_chassis(car),
            'vehicle_status': 'native_profile' if has_chassis(car) else 'missing_chassis'}


async def enrich(rows, *, refresh=False):
    cache, warnings = {}, []
    semaphore = asyncio.Semaphore(3)
    async def resolve(row):
        if row.get('status') == 'anulat' or not refresh and known_label(row.get('vehicle'), row.get('registration')):
            return
        key = (str(row.get('dsm_native_appointment_id') or ''), str(row.get('registration') or ''),
               str(row.get('_vehicle_lookup_code') or row.get('dsm_appointment_id') or '').split('@')[0])
        if not key[0].isdigit():
            if refresh:
                row['vehicle_status'] = 'unconfirmed'
                row['vin_present'] = None
                if row.get('vehicle') and 'date DSM neverificate' not in row['vehicle']:
                    row['vehicle'] += ' · date DSM neverificate'
            return
        async def read():
            async with semaphore:
                try:
                    return await read_vehicle(*key)
                except Exception:
                    return None
        if key not in cache:
            cache[key] = asyncio.create_task(read())
        result = await cache[key]
        if result:
            row['vehicle'] = result['vehicle']
            row['vehicle_status'] = result.get('vehicle_status', 'native_profile')
            row['vin_present'] = result.get('vin_present')
        else:
            if refresh:
                row['vehicle'] = 'Marcă/model neconfirmate · verificare la recepție'
                row['vehicle_status'] = 'unconfirmed'
                row['vin_present'] = None
            warnings.append({'appointment': key[2], 'vehicle_status': 'unconfirmed'})
    await asyncio.gather(*(resolve(row) for row in rows))
    return warnings


async def enrich_appointments(db, appointments, *, persist=True, refresh=False):
    """Fill only vehicle labels; times, assignments, messages and updated_at stay intact."""
    before = {row['id']: (str(row.get('vehicle') or ''), str(row.get('dsm_native_appointment_id') or '')) for row in appointments}
    for row in appointments:
        if (refresh or not known_label(row.get('vehicle'), row.get('registration'))) and row.get('continued_from_id') and not row.get('dsm_native_appointment_id'):
            parent_id, seen = row['continued_from_id'], {row['id']}
            with closing(sqlite3.connect(db)) as conn:
                conn.row_factory = sqlite3.Row
                for _ in range(8):
                    if parent_id in seen:
                        break
                    seen.add(parent_id)
                    parent = conn.execute('SELECT * FROM scheduler_appointments WHERE id=?', (parent_id,)).fetchone()
                    if not parent or plate(parent['registration']) != plate(row.get('registration')):
                        break
                    parent = dict(parent)
                    if not refresh and known_label(parent.get('vehicle'), row.get('registration')):
                        row['vehicle'] = parent['vehicle']
                        break
                    if parent.get('dsm_native_appointment_id'):
                        row['dsm_native_appointment_id'] = parent['dsm_native_appointment_id']
                        row['_vehicle_lookup_code'] = str(parent.get('dsm_appointment_id') or '').split('@')[0]
                        break
                    parent_id = parent.get('continued_from_id')
                    if not parent_id:
                        break
        if not row.get('dsm_native_appointment_id'):
            try:
                native = json.loads(row.get('dsm_source_snapshot_json') or '{}')
                row['dsm_native_appointment_id'] = native.get('dsm_native_appointment_id') or ''
            except (ValueError, TypeError):
                pass
        if not known_label(row.get('vehicle'), row.get('registration')) and row.get('request_id') and not row.get('dsm_native_appointment_id'):
            with closing(sqlite3.connect(db)) as conn:
                cols = {r[1] for r in conn.execute('PRAGMA table_info(service_requests)')}
                if {'id', 'registration', 'vehicle'}.issubset(cols):
                    request = conn.execute('SELECT registration,vehicle FROM service_requests WHERE id=?', (row['request_id'],)).fetchone()
                    if request and plate(request[0]) == plate(row.get('registration')) and known_label(request[1], request[0]):
                        row['vehicle'] = request[1]
    warnings = await enrich(appointments, refresh=refresh)
    if not persist:
        return warnings
    with closing(sqlite3.connect(db)) as conn, conn:
        for row in appointments:
            old, native_id = before[row['id']]
            if row.get('vehicle') and (known_label(row['vehicle'], row.get('registration')) or refresh) and row['vehicle'] != old:
                changed = conn.execute('''UPDATE scheduler_appointments SET vehicle=? WHERE id=? AND registration=?
                    AND COALESCE(dsm_native_appointment_id,'')=? AND COALESCE(vehicle,'')=?''',
                    (row['vehicle'], row['id'], row.get('registration'), native_id, old)).rowcount
                if not changed:
                    row['vehicle'] = old  # A concurrent identity edit wins over this read.
    return warnings
