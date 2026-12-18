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
            'document_states': payload.get('sms_or_qrcode_sended') or {},
            'available_documents': payload.get('documents') or {},
            'pictures': pictures, 'gallery_urls': payload.get('gallery_urls'),
            'itp': payload.get('itp') or {'known': False},
            'gallery_verified': isinstance(pictures, (list, dict)),
            'gallery_empty': isinstance(pictures, (list, dict)) and not pictures}


async def audit(include_thumbnails=False):
    refs = await _open_order_refs()
    rows, errors, skipped = [], [], []
    for offset in range(0, len(refs), 4):
        ids = [r['transaction_id'] for r in refs[offset:offset+4]]
        values = await _evaluate(r'''(async()=>{
          if(location.protocol!=='https:'||!['s.servicemanager.q-service.ro','apps.dsmpro.ro','appm.dsmpro.ro'].includes(location.hostname))throw Error('Domeniu DSM nepermis');
          return JSON.stringify(await Promise.all(__IDS__.map(async id=>{
            try {
              const r=await fetch('/special/transaction/get_transaction/'+id,{credentials:'same-origin',signal:AbortSignal.timeout(12000)});
              if(!r.ok||r.url.includes('/login'))throw Error('DSM authentication/read failure');
              const p=await r.json(), h=p.transaction;
              if(String(h?.transaction_head__id)!==id)throw Error('DSM identity mismatch');
              let itp={known:false,read_status:'car_id_unavailable'};
              if(/^\d+$/.test(String(h.car_id||''))&&Number(h.car_id)>1){
                try{
                  const c=await fetch('/special/car/get_car',{method:'POST',credentials:'same-origin',
                    headers:{Accept:'application/json','Content-Type':'application/x-www-form-urlencoded',
                      'X-CSRF-TOKEN':document.querySelector('meta[name="csrf-token"]')?.content||''},
                    body:new URLSearchParams({car_id:String(h.car_id)}),signal:AbortSignal.timeout(12000)});
                  if(!c.ok||c.url.includes('/login'))throw Error('car_read_unavailable');
                  const car=await c.json();
                  const vin=v=>String(v||'').trim().toUpperCase(),plate=v=>vin(v).replace(/[^A-Z0-9]/g,''),
                    sourceVin=vin(h.car_body_series),savedVin=vin(car.car_body_series),
                    returnedId=String(car.car_id??car.id??''),sameId=returnedId===String(h.car_id),
                    samePlate=Boolean(plate(h.car_auto_number)&&plate(car.car_auto_number)===plate(h.car_auto_number)),
                    sameVin=Boolean(sourceVin&&savedVin===sourceVin);
                  const identity={id_present:Boolean(returnedId),source_vin_present:Boolean(sourceVin),saved_vin_present:Boolean(savedVin),id_matches:sameId,plate_matches:samePlate,vin_matches:sameVin};
                  if((returnedId&&!sameId)||(sourceVin&&savedVin&&sourceVin!==savedVin)||(!sameVin&&!(sameId&&samePlate))){
                    itp={known:false,read_status:'car_identity_unconfirmed',identity};
                  }else itp={known:true,value:car.car_itp_expires_date??null,read_status:'verified'};
                }catch(_){itp={known:false,read_status:'car_read_unavailable'};}
              }
              if(__THUMBNAILS__ && Array.isArray(p.pictures)){
                for(const picture of p.pictures){
                  if(!['jpg','jpeg','png','webp','gif'].includes(String(picture.extension||'').toLowerCase()))continue;
                  try{
                    const u=new URL(picture.url,location.origin);
                    if(u.origin!==location.origin)throw Error('Image origin mismatch');
                    const image=await fetch(u.href,{credentials:'same-origin',signal:AbortSignal.timeout(12000)});
                    const mime=image.headers.get('content-type')||'';
                    if(!image.ok||!mime.startsWith('image/'))throw Error('Image unavailable');
                    const bytes=new Uint8Array(await image.arrayBuffer());
                    if(bytes.length>1000000)throw Error('Thumbnail too large');
                    let binary='';for(let i=0;i<bytes.length;i+=16000)binary+=String.fromCharCode(...bytes.subarray(i,i+16000));
                    picture.audit_thumbnail_data='data:'+mime+';base64,'+btoa(binary);
                  }catch(e){picture.audit_read_error=String(e.message||'Image read failed');}
                }
              }
              return {transaction:{transaction_head__id:h.transaction_head__id,transaction_head__code:h.transaction_head__code,
                transaction_head__type:h.transaction_head__type,transaction_head__status:h.transaction_head__status,
                car_auto_number:h.car_auto_number,transaction_head__date:h.transaction_head__date},
                electronic:{has_gdpr:p.electronic?.has_gdpr},sms_or_qrcode_sended:p.sms_or_qrcode_sended,
                documents:p.documents??{},
                pictures:p.pictures??null,gallery_urls:p.gallery_urls??null,itp};
            }catch(e){return {id,error:String(e.message||'Read failed')};}
          })));
        })()'''.replace('__IDS__', json.dumps(ids)).replace('__THUMBNAILS__', 'true' if include_thumbnails else 'false'))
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
