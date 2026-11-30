"""Read-only evidence for GDPR signatures and reception galleries on open orders."""
import json
from datetime import datetime, timezone

from dsm_open_orders_readonly import _evaluate, _open_order_refs
from dsm_gdpr import signature, SIGNED


def summarize(payload):
    head = payload['transaction']
    electronic = payload.get('electronic') or {}
    state = signature(payload, '2')
    present = electronic.get('has_gdpr')
    if state in SIGNED and present in (True, 1, '1'):
        gdpr = 'signed'
    elif present in (False, 0, '0') and state not in SIGNED:
        gdpr = 'missing_signed_agreement'
    elif present in (True, 1, '1'):
        gdpr = 'file_requires_signature_review'
    else:
        gdpr = 'unverified'
    pictures = payload.get('pictures')
    return {'id': str(head['transaction_head__id']), 'code': head.get('transaction_head__code'),
            'registration': head.get('car_auto_number'), 'opened_at': head.get('transaction_head__date'),
            'gdpr': gdpr, 'native_signature': state, 'gdpr_file_present': present,
            'pictures': pictures, 'gallery_urls': payload.get('gallery_urls'),
            'gallery_verified': isinstance(pictures, (list, dict)),
            'gallery_empty': isinstance(pictures, (list, dict)) and not pictures}


async def audit():
    refs = await _open_order_refs()
    rows, errors, skipped = [], [], []
    for offset in range(0, len(refs), 4):
        ids = [r['transaction_id'] for r in refs[offset:offset+4]]
        values = await _evaluate('''(async()=>{
          if(location.protocol!=='https:'||!['s.servicemanager.q-service.ro','apps.dsmpro.ro','appm.dsmpro.ro'].includes(location.hostname))throw Error('Domeniu DSM nepermis');
          return JSON.stringify(await Promise.all(__IDS__.map(async id=>{
            try {
              const r=await fetch('/special/transaction/get_transaction/'+id,{credentials:'same-origin',signal:AbortSignal.timeout(12000)});
              if(!r.ok||r.url.includes('/login'))throw Error('DSM authentication/read failure');
              const p=await r.json(), h=p.transaction;
              if(String(h?.transaction_head__id)!==id)throw Error('DSM identity mismatch');
              return {transaction:{transaction_head__id:h.transaction_head__id,transaction_head__code:h.transaction_head__code,
                transaction_head__type:h.transaction_head__type,transaction_head__status:h.transaction_head__status,
                car_auto_number:h.car_auto_number,transaction_head__date:h.transaction_head__date},
                electronic:{has_gdpr:p.electronic?.has_gdpr},sms_or_qrcode_sended:p.sms_or_qrcode_sended,
                pictures:p.pictures??null,gallery_urls:p.gallery_urls??null};
            }catch(e){return {id,error:String(e.message||'Read failed')};}
          })));
        })()'''.replace('__IDS__', json.dumps(ids)))
        if not isinstance(values, list) or len(values) != len(ids):
            raise ValueError('Răspuns DSM incomplet; auditul nu poate fi confirmat.')
        for value in values:
            if value.get('error'):
                errors.append(value)
                continue
            h = value['transaction']
            if str(h.get('transaction_head__type')) != '2' or h.get('transaction_head__status') != 'working':
                skipped.append(str(h['transaction_head__id']))
                continue
            rows.append(summarize(value))
    return {'checked_at': datetime.now(timezone.utc).isoformat(), 'read_only': True,
            'listed': len(refs), 'checked': len(rows), 'rows': rows, 'errors': errors, 'skipped': skipped}
