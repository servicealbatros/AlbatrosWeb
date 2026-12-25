"""Read existing DSM mirror metadata only. Never starts an import."""
import json,re,sqlite3
from pathlib import Path

def pool(path,limit=800):
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
    try:
        rows=db.execute('SELECT id,header_json,payload_json FROM transactions WHERE complete=1 ORDER BY imported_at DESC').fetchall()
        docs=[];by_code={}
        for ident,head,payload in rows:
            try:h=json.loads(head or '{}');p=json.loads(payload or '{}')
            except ValueError:continue
            code=str(p.get('document_code') or h.get('transaction_head__code') or '')
            by_code.setdefault(code,[]).append(str(ident))
            docs.append((str(ident),h,p,code))
        out=[]
        for ident,h,p,code in docs:
            if str(p.get('document_type'))!='2' or p.get('status')!='billed':continue
            vin=str(p.get('vin') or '').upper()
            if not re.fullmatch('[A-HJ-NPR-Z0-9]{17}',vin) or vin!=str(p.get('registered_car_vin') or '').upper():continue
            parent=str(h.get('parent_transaction_code') or '')
            out.append(dict(id=ident,code=code,vin=vin,registration=p.get('registration'),vehicle=p.get('vehicle'),
                service_date=p.get('service_date'),description=p.get('description'),
                parent_code=parent,parent_type=h.get('parent_transaction_type'),parent_ids=by_code.get(parent,[]),
                parts_count=len(p.get('parts') or []),labor_count=len(p.get('labors') or [])))
            if len(out)>=limit:break
        return dict(candidates=out,total_complete_documents=len(docs),returned=len(out),read_only=True)
    finally:db.close()
