"""Chronology gate for independently recorded, pre-offer technical findings."""
from datetime import datetime
import re


def instant(value):
    try:
        value=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return value if value.tzinfo is not None else None
    except (ValueError,TypeError):return None


def findings(data):
    rows=data.get('preoffer_findings') or []
    if not isinstance(rows,list) or len(rows)>20:raise ValueError('Constatări de laborator invalide.')
    out=[]
    for row in rows:
        if not isinstance(row,dict):raise ValueError('Constatare invalidă.')
        if row.get('source') not in {'DSM finding record','Mechanic finding record'} or row.get('verified') is not True:
            raise ValueError('Constatarea trebuie verificată într-o sursă tehnică independentă.')
        if (not re.fullmatch(r'[A-Za-z0-9_:/.-]{1,120}',str(row.get('source_record_id') or ''))
                or not re.fullmatch(r'\d+',str(data.get('work_order_id') or ''))
                or str(row.get('work_order_id') or '')!=str(data.get('work_order_id') or '')):
            raise ValueError('Constatarea nu este legată de devizul de test.')
        recorded,version,cutoff=(instant(row.get(k)) for k in ('recorded_at','version_at','offer_created_at'))
        if None in (recorded,version,cutoff) or not recorded<=version<cutoff:
            raise ValueError('Nu este dovedită versiunea constatării anterioară ofertării.')
        note=str(row.get('text') or '').strip()
        if not note or len(note)>1500:raise ValueError('Text tehnic invalid.')
        # A diagnostic code (e.g. P0171) or a physical measurement is allowed.
        # Commercial codes, prices, quote hours and contact details are not.
        if re.search(r'\b(?:RON|LEI|EUR|TVA|pret\w*|preț\w*|tarif\w*|manoper\w*|cod\s*(?:OE|OEM|pies\w*)|\d+(?:[.,]\d+)?\s*(?:ore|ora|oră|h))\b|\b(?=[A-Z0-9]{7,17}\b)(?=[A-Z0-9]*\d)[A-Z0-9]+\b|\b(?:\d[ -]?){9,}\b',note,re.I):
            raise ValueError('Constatarea conține date comerciale, identificatori sau ore; necesită separare verificată.')
        out.append({k:row[k] for k in ('source','source_record_id','work_order_id','recorded_at','version_at','offer_created_at')}
                   |dict(text=note,verified=True))
    return out


def augment(payload,data):
    notes=findings(data)
    if notes:
        payload.update(initial_query=payload['query'],preoffer_findings=notes,
            query=payload['query']+'\nConstatare tehnică anterioară ofertării:\n'+'\n'.join(r['text'] for r in notes))
    return payload
