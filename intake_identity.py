"""Factual identification states; a name/model/plate is not a confirmed VIN."""
import re
from dsm_history_cache import valid_vin


def has_vin(value):
    return valid_vin(str(value or '').strip().upper())


def lookup_status(vehicle):
    if vehicle.get('confirmed') and has_vin(vehicle.get('vin')):return 'confirmed'
    if vehicle.get('found') is False:return 'not_found'
    vins={str(r.get('vin') or '').upper() for r in vehicle.get('transactions') or [] if has_vin(r.get('vin'))}
    return 'incomplete' if vehicle.get('found') is True and not vins else 'unconfirmed'


def document_message(flow):
    plate=str(flow.get('registration') or '')
    status=flow.get('dsm_lookup_status')
    if status=='not_found':intro=f'Nu am găsit în istoricul service-ului mașina cu numărul {plate}.'
    elif status=='incomplete':intro=f'Am găsit o fișă pentru {plate}, dar datele ei nu confirmă seria de șasiu (VIN).'
    elif status=='unavailable':intro='Verificarea în istoricul service-ului nu s-a încheiat.'
    else:intro='Datele disponibile nu confirmă încă seria de șasiu (VIN) a mașinii.'
    retained=[]
    if flow.get('customer_name'):retained.append('numele')
    if plate:retained.append('numărul mașinii')
    if flow.get('pending_symptom'):retained.append('lucrarea solicitată')
    saved=(' Am păstrat '+', '.join(retained)+'.') if retained else ''
    return intro+saved+' Pentru identificare, trimiteți, vă rog, o fotografie clară a talonului.'


def claims_vehicle_identified(text):
    text=str(text or '').lower()
    return bool(re.search(r'am\s+(?:identificat|g[aă]sit|confirmat).{0,55}(?:ma[șs]in|vehicul|autoturism)',text))


def document_followup(flow,body,document_received=False):
    import unicodedata
    text=unicodedata.normalize('NFKD',str(body).casefold()).encode('ascii','ignore').decode().strip(' .!')
    if document_received:
        return 'Fotografia este înregistrată pentru această cerere. Consilierul verifică datele care nu au putut fi confirmate.'
    if text in {'ok','bine','multumesc','merci','da','am inteles'}:
        return 'Mulțumesc. Continuăm identificarea când primesc talonul.'
    retained=[]
    if flow.get('customer_name'):retained.append('numele')
    if flow.get('registration'):retained.append('numărul mașinii')
    if flow.get('pending_symptom'):retained.append('lucrarea solicitată')
    saved='Am păstrat '+', '.join(retained)+'. ' if retained else 'Am păstrat detaliile transmise. '
    return saved+'Pentru confirmarea VIN-ului mai am nevoie de talon.'
