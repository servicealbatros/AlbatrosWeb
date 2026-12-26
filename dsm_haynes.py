"""Haynes reads through the separately authenticated mechanic account.

Contract: saved DSM client haynes.js / haynes-implement.js. No frontend
handlers are executed: some information icons also select commercial rows.
Only the existing-document GET and two catalogue POSTs below are exposed.
"""
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import json
import os
import re
from urllib.parse import urlsplit

SOURCE = 'HaynesPro — DSM mecanic, numai citire'
BASE = 'https://apps.dsmpro.ro'
POST_ROOT = '/client_receptionist/transactions/'
SUPPORTED = {'timing_belt','timing_chain','clutch','engine_oil','oil_filter','air_filter','fuel_filter','cabin_filter',
             'shock_front','shock_rear','brake_pads_front','brake_pads_rear','brake_discs_front','brake_discs_rear'}
MESSAGES = {
    'login_required': 'Conectează contul de mecanic în sesiunea separată din Render. Sesiunea locală nu este transferată.',
    'human_verification_required': 'DSM cere verificarea de securitate în sesiunea Render. Citirea s-a oprit, fără ocolirea verificării.',
    'read_forbidden': 'DSM nu a autorizat citirea. Nicio cerere alternativă nu a fost trimisă.',
    'provider_unavailable': 'DSM nu a răspuns la citirea Haynes.',
    'source_contract_changed': 'Formatul citirii Haynes nu mai corespunde contractului verificat.',
    'vehicle_mismatch': 'VIN-ul devizului nu corespunde mașinii cerute. Timpii nu au fost utilizați.',
    'vehicle_not_identified': 'Devizul nu are varianta Haynes identificată. Conectorul nu modifică identificarea din DSM.',
    'source_refused': 'Haynes nu a confirmat citirea pentru acest deviz.',
}


class ReadError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def identifier(value):
    value = str(value or '')
    if not re.fullmatch(r'[1-9][0-9]{0,15}', value):
        raise ValueError('ID invalid')
    return value


def vin_value(value):
    value = str(value or '').strip().upper()
    if not re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}', value):
        raise ValueError('VIN invalid')
    return value


def norm(value):
    from automotive_vocabulary import normalize_technical_text
    return normalize_technical_text(str(value or ''))


def hours(value):
    # Native JSON numbers or plain decimal hours only; never prices/minutes.
    if isinstance(value, bool) or not re.fullmatch(r'\d{1,3}(?:[.,]\d{1,4})?', str(value)):
        return None
    try:
        n = Decimal(str(value).replace(',', '.'))
        return float(n) if n.is_finite() and 0 < n <= 200 else None
    except InvalidOperation:
        return None


def barrier(value, status=200):
    value = str(value or '').casefold()
    if any(s in value for s in ('performing security verification', 'verify you are human',
                                'cf-chl-', 'just a moment...', 'checking your browser')):
        return 'human_verification_required'
    if status in (301, 302, 303, 307, 308, 401) or re.search(r'<input[^>]+type=["\']password', value):
        return 'login_required'
    if status in (403, 429):
        return 'read_forbidden'
    if status != 200:
        return 'provider_unavailable'
    return None


def allowed_read(method, path, data, transaction_id):
    """Deny arbitrary paths, parameters and all DSM write operations."""
    ident = identifier(transaction_id)
    if method == 'GET':
        return not data and path in {
            f'/special/transaction/index/{ident}',
            f'/special/transaction/get_transaction/{ident}',
        }
    if method != 'POST' or not isinstance(data, dict):
        return False
    if path == f'{POST_ROOT}haynes_repair_time_search/{ident}':
        return (set(data) == {'haynes_rt_search'} and isinstance(data['haynes_rt_search'], str)
                and 2 <= len(data['haynes_rt_search']) <= 160)
    if path == f'{POST_ROOT}haynes_repair_info/{ident}':
        try:
            return (set(data) == {'node_id', 'id_repair_type', 'typecategory', 'filter_category'}
                    and identifier(data['node_id']) and identifier(data['id_repair_type'])
                    and data['typecategory'] == data['filter_category'] == 'CAR') is True
        except ValueError:
            return False
    return False


class Csrf(HTMLParser):
    value = ''

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta' and attrs.get('name') == 'csrf-token':
            self.value = attrs.get('content', '')


class Client:
    def __init__(self, request, transaction_id):
        self.request, self.ident = request, identifier(transaction_id)
        self.csrf = ''

    async def read(self, method, path, data=None, *, html=False):
        if not allowed_read(method, path, data, self.ident):
            raise ReadError('read_forbidden')
        response = await self.request.fetch(BASE + path, method=method,
            **({'form': data} if data is not None else {}),
            headers={'Accept': 'text/html' if html else 'application/json',
                     'X-Requested-With': 'XMLHttpRequest', 'X-CSRF-TOKEN': self.csrf},
            max_redirects=0, timeout=25000)
        text = await response.text()
        reason = barrier(text, response.status)
        if reason:
            raise ReadError(reason)
        if html:
            parser = Csrf(); parser.feed(text); self.csrf = parser.value
            return None
        try:
            return json.loads(text)
        except ValueError:
            raise ReadError('source_contract_changed') from None


def document_identity(payload, ident, expected_vin):
    if not isinstance(payload, dict) or not isinstance(payload.get('transaction'), dict):
        raise ReadError('source_contract_changed')
    head = payload['transaction']
    if str(head.get('transaction_head__id') or '') != ident:
        raise ReadError('source_contract_changed')
    if str(head.get('car_body_series') or '').strip().upper() != expected_vin:
        raise ReadError('vehicle_mismatch')
    try:
        model = identifier(head.get('car_haynes_model_id'))
        repair = identifier(head.get('car_haynes_submodel_id'))
    except ValueError:
        raise ReadError('vehicle_not_identified') from None
    # Only non-personal, technical identity is returned to the caller.
    return dict(model_id=model, repair_type_id=repair,
                vehicle=' '.join(str(head.get(k) or '') for k in ('car_brand__name', 'car_model__name')).strip())


def source_data(payload):
    if (not isinstance(payload, dict) or type(payload.get('status')) is not int
            or payload['status'] != 1 or str(payload.get('transaction_finished',0)) in {'1','True'}
            or str(payload.get('haynes_incomplete',0)) in {'1','True'}):
        raise ReadError('source_refused')
    if not isinstance(payload.get('data'), dict):
        raise ReadError('source_contract_changed')
    return payload['data']


def catalogue_rows(payload, identity):
    data = source_data(payload)
    roots = data.get('repair_times_search')
    if not isinstance(roots, list):
        raise ReadError('source_contract_changed')
    rows = []

    def visit(node, path, depth=0):
        if not isinstance(node, dict) or depth > 7:
            return
        name = str(node.get('name') or '').strip()
        children = node.get('nodes')
        if isinstance(children, list):
            for child in children:
                visit(child, path + ([name] if name else []), depth + 1)
            return
        value = hours(node.get('time_value'))
        try:
            ident = identifier(node.get('id'))
        except ValueError:
            return
        if (not name or value is None or str(node.get('id_model')) != identity['model_id']
                or str(node.get('id_repair_type')) != identity['repair_type_id']
                or node.get('typeCategory') != 'CAR'):
            return
        rows.append(dict(source_work_id=ident, operation=name, technical_hours=value,
                         source_time_raw=node['time_value'], time_unit='h', category_path=path,
                         model_id=identity['model_id'], repair_type_id=identity['repair_type_id']))
    for root in roots:
        visit(root, [])
    return rows


def query_terms(operations):
    queries = []
    for op in operations:
        if op['id'] not in SUPPORTED:
            continue
        ident = op['id']
        if ident.startswith('brake_pads'): terms = ['plăcuţe', 'plăcuţă', 'placute']
        elif ident.startswith('brake_discs'): terms = ['discuri', 'disc']
        elif ident.startswith('shock_'): terms = ['amortiz']
        elif ident in {'engine_oil','oil_filter','air_filter','cabin_filter','fuel_filter'}: terms = ['filtru']
        elif ident.startswith('timing_'): terms = ['distrib']
        elif ident == 'clutch': terms = ['ambreiaj']
        else: terms = (op.get('haynes_queries') or [op['canonical']])[:2]
        for term in terms:
            if term not in queries:
                queries.append(term)
    return queries[:20]


def resolve(operations, rows, gearbox=''):
    from technician_request_worker_v6_time_parse_fix import tecrmi_row_matches_request
    resolved, unresolved = [], []
    for op in operations:
        if op['id'] not in SUPPORTED:
            unresolved.append(dict(op,reason='operation_scope_not_supported'))
            continue
        eligible = []
        for row in rows:
            label = norm(row['operation'])
            if not re.search(r'\b(?:inlocu\w*|schimb\w*)\b',label):
                continue
            if op['id'].startswith('shock_') and any(w in label for w in ('flans','rulment','scut','zgomot','impact','arc-')):
                continue
            if op['id'] == 'clutch' and (not any(w in label for w in ('kit','set ','ansamblu')) or any(w in label for w in ('disc de','cilindru','pedal'))):
                continue
            if 'manual' in label and 'manual' not in norm(gearbox):
                continue
            if any(w in label for w in ('automata','dublu ambreiaj')) and not any(w in norm(gearbox) for w in ('automat','dct','dsg')):
                continue
            if op['id'] in {'engine_oil','oil_filter','air_filter','fuel_filter','cabin_filter'} and any(w in label for w in (
                'carter','carcasa','flans','brida','senzor','conduct','suport','racitor','cutie','particule','incalzire aditionala')):
                continue
            # Native JSON already carries the time and work ID. Do not feed it
            # to the Inter Cars text parser (which expects a different format).
            alias = re.sub(r'plăcuţă(?= de frână spate)', 'plăcuţe', row['operation'])
            clean = norm(alias)
            if not tecrmi_row_matches_request(op, clean):
                continue
            if op['id'].startswith(('brake_discs_','shock_')) and 'ambelor' not in clean:
                continue
            if op['id'].startswith('brake_pads_') and any(w in clean for w in ('stanga','dreapta','tuturor')):
                continue
            axle = 'fata' if op['id'].endswith('_front') else 'spate' if op['id'].endswith('_rear') else None
            if axle and ((axle not in clean) or ('spate' if axle=='fata' else 'fata') in clean):
                continue
            eligible.append(row)
        matching = eligible
        if len(matching) != 1:
            unresolved.append(dict(op, reason='exact_native_operation_not_confirmed'))
        else:
            resolved.append(dict(op, **matching[0], haynes_operation=matching[0]['operation'], selected_time_source=SOURCE))
    return resolved, unresolved


async def extract(client, expected_vin, operations, *, gearbox=''):
    expected_vin = vin_value(expected_vin)
    ident = client.ident
    await client.read('GET', f'/special/transaction/index/{ident}', html=True)
    before = await client.read('GET', f'/special/transaction/get_transaction/{ident}')
    identity = document_identity(before, ident, expected_vin)
    unique = {}
    for query in query_terms(operations):
        payload = await client.read('POST', f'{POST_ROOT}haynes_repair_time_search/{ident}', {'haynes_rt_search': query})
        for row in catalogue_rows(payload, identity):
            previous = unique.get(row['source_work_id'])
            if previous and (previous['operation'],previous['technical_hours']) != (row['operation'],row['technical_hours']):
                raise ReadError('source_contract_changed')
            unique[row['source_work_id']] = row
    rows = list(unique.values())
    resolved, unresolved = resolve(operations, rows, gearbox)
    for row in resolved:
        payload = await client.read('POST', f'{POST_ROOT}haynes_repair_info/{ident}',
            dict(node_id=row['source_work_id'], id_repair_type=identity['repair_type_id'], typecategory='CAR', filter_category='CAR'))
        detail = source_data(payload)
        row['included_operations'] = detail.get('included_info') or []
        row['additional_operations'] = detail.get('to_follow_info') or []
    # Read the same document again; do not make a result ready after any change.
    after = await client.read('GET', f'/special/transaction/get_transaction/{ident}')
    document_identity(after, ident, expected_vin)
    unchanged = before.get('transaction') == after.get('transaction') and before.get('transaction_rows') == after.get('transaction_rows')
    if not unchanged:
        return dict(status='needs_verification', source=SOURCE, resolved_operations=[], unresolved_operations=operations,
                    message='Devizul s-a schimbat în timpul citirii; timpii nu au fost validați.', dsm_unchanged=False)
    total = resolved[0]['technical_hours'] if len(resolved) == 1 and not unresolved else None
    return dict(status='ready' if total is not None else 'needs_verification', source=SOURCE, read_only=True,
                vehicle_identity=identity, detected_operations=operations, resolved_operations=resolved,
                unresolved_operations=unresolved, native_candidates=rows, technical_hours=total, time_unit='h',
                compound_calculation_pending=len(resolved)>1, dsm_unchanged=True,
                message='Timpi citiți din contul de mecanic. Operațiile multiple nu sunt însumate fără dovada suprapunerilor.')


@asynccontextmanager
async def reader_context():
    """Owned server browser only. Never attach to/export a person's Edge session."""
    from mechanic_browser import vault
    if not os.getenv('ALBATROS_PROVIDER_STATE_KEY') or not os.getenv('ALBATROS_BROWSER_PROFILE_DIR'):
        raise ReadError('login_required')
    saved = vault().load()
    if not saved:
        raise ReadError('login_required')
    from playwright.async_api import async_playwright
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(headless=True, args=['--no-sandbox','--disable-dev-shm-usage'])
        try:
            ctx = await browser.new_context(storage_state=saved['state'], service_workers='block')
            # There are no pages or UI handlers in this reader; requests pass Client's allowlist.
            yield ctx
        finally:
            await browser.close()


async def read_times(transaction_id, vin, query, *, gearbox=''):
    from technician_request_worker_v6_time_parse_fix import detect_operations
    ident, vin = identifier(transaction_id), vin_value(vin)
    operations = detect_operations(query)
    if not operations:
        return dict(status='needs_verification', read_only=True, source=SOURCE, resolved_operations=[],
                    message='Solicitarea nu a fost asociată unei operații tehnice.')
    try:
        async with reader_context() as context:
            return await extract(Client(context.request, ident), vin, operations, gearbox=gearbox)
    except ReadError as error:
        return dict(status=error.code, source=SOURCE, read_only=True, detected_operations=operations,
                    resolved_operations=[], unresolved_operations=operations, technical_hours=None,
                    message=MESSAGES.get(error.code, MESSAGES['source_contract_changed']))
    except Exception:
        return dict(status='provider_unavailable', source=SOURCE, read_only=True, technical_hours=None,
                    resolved_operations=[], unresolved_operations=operations, message=MESSAGES['provider_unavailable'])
