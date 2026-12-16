"""Clear reception wording without adding a diagnosis or a repair action."""
import re
import unicodedata

PARTS = {
    'termostat': ('termostatul', 'necesar'),
    'modul abs': ('modulul ABS', 'necesar'),
    'pompa abs': ('pompa ABS', 'necesară'),
    'pompa de apa': ('pompa de apă', 'necesară'),
    'pompa apa': ('pompa de apă', 'necesară'),
    'baterie': ('bateria', 'necesară'),
    'alternator': ('alternatorul', 'necesar'),
    'electromotor': ('electromotorul', 'necesar'),
    'filtru ulei': ('filtrul de ulei', 'necesar'),
    'filtru aer': ('filtrul de aer', 'necesar'),
    'filtru combustibil': ('filtrul de combustibil', 'necesar'),
    'filtru habitaclu': ('filtrul de habitaclu', 'necesar'),
    'placute fata': ('plăcuțele de frână față', 'necesare'),
    'placute spate': ('plăcuțele de frână spate', 'necesare'),
    'discuri fata': ('discurile de frână față', 'necesare'),
    'discuri spate': ('discurile de frână spate', 'necesare'),
}

ADVISOR_NOTE = 'Pentru ofertă, răspundeți la acest mesaj cu „Doresc ofertă”. Cererea va fi preluată de consilierul de service.'


def wording(registration, text):
    content = str(text or '').strip()
    normalized = unicodedata.normalize('NFKD',content).encode('ascii','ignore').decode().casefold().strip(' .')
    names = re.split(r'\s*(?:[,;+]|\bsi\b)\s*', normalized)
    parts = [PARTS.get(name) for name in names]
    lead = f'În urma verificării mașinii dumneavoastră ({registration}), '
    if parts and all(parts):
        labels = [p[0] for p in parts]
        joined = ' și '.join(labels) if len(labels)<3 else ', '.join(labels[:-1])+' și '+labels[-1]
        verb = 'sunt necesare' if len(labels)>1 else ('sunt '+parts[0][1] if parts[0][1]=='necesare' else 'este '+parts[0][1])
        body = lead+verb+' '+joined+'.'
    else:
        # Preserve uncertainty, negations, and any technical explanation verbatim.
        content = re.sub(r'\b(abs|esp|egr|dpf|ecu)\b',lambda m:m[0].upper(),content,flags=re.I)
        body = lead+'vă comunicăm următoarele constatări:\n\n'+content
    return 'Bună ziua!\n\n'+body+'\n\n'+ADVISOR_NOTE+'\n\nEchipa Service Albatros.'


def template_body(text):
    body = re.sub(r'^\s*Bun[ăa] ziua!\s*','',str(text),flags=re.I)
    body = re.sub(r'\s*(?:Echipa\s+)?Service Albatros\.?\s*$','',body,flags=re.I).strip()
    if body.endswith(ADVISOR_NOTE):
        body = body[:-len(ADVISOR_NOTE)].rstrip()
    previous_note='Pentru ofertă și detalii privind reparația, vă rugăm să contactați consilierul de service.'
    if body.endswith(previous_note):body=body[:-len(previous_note)].rstrip()
    return body
