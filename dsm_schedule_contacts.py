"""Read contacts from exact native DSM appointments, never from plate search."""
import asyncio
import re


def digits(value):
    value = re.sub(r'\D', '', str(value or ''))
    if len(value) == 10 and value.startswith('0'):
        value = '40'+value[1:]
    return value if re.fullmatch(r'\d{10,15}', value) else ''


async def read_contact(native_id, registration, code=''):
    from dsm_booking_reconciliation import read_appointment, plate
    from dsm_pre_reception import call
    if not str(native_id).isdigit() or not plate(registration):
        raise ValueError('Lipsește legătura exactă cu programarea DSM.')
    detail = await read_appointment(str(native_id))
    client_id = str(detail.get('clientId') or '')
    if (plate(detail.get('carNumber')) != plate(registration)
            or not client_id.isdigit() or int(client_id) <= 1
            or code.startswith('APP-') and str(detail.get('code')) != code):
        raise ValueError('Clientul programării DSM nu poate fi asociat sigur acestei mașini.')
    phone = digits(detail.get('clientPhone'))
    name = str(detail.get('clientName') or '')
    if not phone:
        client = await call('/special/contact/get_client', {'contact_id': client_id, 'transaction_id': str(native_id)})
        known_id = str(client.get('contact_id') or '')
        if known_id and known_id != client_id:
            raise ValueError('Identitatea clientului din DSM nu corespunde programării.')
        mobiles = [m for m in client.get('mobile') or [] if isinstance(m,dict) and digits(m.get('val'))]
        checked = {digits(m['val']) for m in mobiles if m.get('checked') == 'checked'}
        numbers = {digits(m['val']) for m in mobiles}
        chosen = checked if len(checked)==1 else numbers
        if len(chosen) != 1:
            raise ValueError('Lipsește un telefon unic al clientului în DSM; verificare consilier necesară.')
        phone = chosen.pop()
        name = str(client.get('contact_name') or name)
    return {'phone': phone, 'customer_name': name, 'source': 'DSM', 'document_code': detail.get('code')}


async def enrich(rows):
    cache, warnings = {}, []
    limit = asyncio.Semaphore(3)
    async def resolve(row):
        key = (str(row.get('dsm_native_appointment_id') or ''), str(row.get('registration') or ''),
               str(row.get('dsm_appointment_id') or '').split('@')[0])
        if row.get('status')=='anulat':
            return
        async def read():
            async with limit:
                try:
                    return await read_contact(*key)
                except ValueError:
                    return {'contact_resolution': 'blocked'}
                except Exception:
                    return {'contact_resolution': 'unavailable'}
        if key not in cache:
            cache[key] = asyncio.create_task(read())
        result = await cache[key]
        if result.get('phone'):
            row.update(phone=result['phone'],customer_name=result['customer_name'],contact_resolution='verified')
        else:
            row['contact_resolution'] = result['contact_resolution']
            if result['contact_resolution']=='blocked':
                row['phone'] = ''
            warnings.append({'appointment':key[2], 'contact_status':result['contact_resolution']})
    await asyncio.gather(*(resolve(r) for r in rows))
    return warnings
