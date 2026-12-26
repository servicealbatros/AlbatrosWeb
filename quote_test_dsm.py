"""Read exact DSM reference documents for a laboratory case. No DSM mutations."""
import json
import re

# Workshop confirmation: the DSM "Putere" / car_horsepower field is in kW.
# Its historical API name must not trigger a horsepower conversion.
DSM_POWER_UNIT='kW'

def native_power_unit(labels):
    units=set()
    for row in labels or []:
        if row.get('source')!='DSM transaction view car form' or row.get('field')!='car_horsepower':continue
        label=str(row.get('label') or '')
        if re.search(r'\bkW\b',label,re.I):units.add('kW')
        if re.search(r'\b(?:CP|PS|HP)\b',label,re.I):units.add('horsepower')
    return next(iter(units)) if len(units)==1 else None

def confirmed_power_identity(document):
    """Use the declared DSM unit; preserve source conflicts for review."""
    labels=document.get('native_power_field_labels') or []
    native_unit=native_power_unit(labels)
    identity=document.get('technical_identity') or {}
    if native_unit is not None and native_unit!=DSM_POWER_UNIT:
        identity.pop('power_kw',None);identity.pop('power_unit',None)
        (identity.get('source_fields') or {}).pop('power_kw',None)
        document['power_unit_status']='native_label_conflicts_with_workshop_confirmation'
        return document
    raw=(document.get('native_vehicle_fact_fields') or {}).get('car_horsepower')
    try:power=float(str(raw).replace(',','.'))
    except (TypeError,ValueError):return document
    if power.is_integer() and 1<=power<=2000:
        identity.update(power_kw=int(power),power_unit=DSM_POWER_UNIT)
        identity.setdefault('source_fields',{})['power_kw']='car_horsepower'
        document['technical_identity']=identity
        document['power_unit_status']='native_label_confirmed' if native_unit else 'workshop_confirmed_kW'
    return document


async def probe(cases):
    """Bounded, exact-ID diagnostic reads for reference-chain selection.

    Does not expose client contact details, infer customer kind from a name, or
    treat a transaction identifier as a fiscal-invoice identifier.
    """
    from dsm_open_orders_readonly import _evaluate
    if not 1<=len(cases)<=20:raise ValueError('Selectează între 1 și 20 de documente.')
    for c in cases:
        if not str(c.get('id') or '').isdigit() or (not c.get('resolve_identity') and not re.fullmatch('[A-HJ-NPR-Z0-9]{17}',c.get('vin') or '')):
            raise ValueError('Identitate de document invalidă.')
    expression=r'''(async()=>{
      const inputs=__CASES__,out=[];
      const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
      const read=async(url,data)=>{
        const r=await fetch(url,{method:data?'POST':'GET',credentials:'same-origin',signal:AbortSignal.timeout(15000),
          headers:{Accept:'application/json',...(data?{'Content-Type':'application/x-www-form-urlencoded','X-CSRF-TOKEN':csrf}:{})},
          ...(data?{body:new URLSearchParams(data)}:{})});
        if(!r.ok||r.url.includes('/login'))throw Error('DSM read unavailable');return r.json();
      };
      const safe=(v,depth=0)=>{
        if(depth>4)return null;
        if(Array.isArray(v))return v.slice(0,30).map(x=>safe(x,depth+1));
        if(v&&typeof v==='object')return Object.fromEntries(Object.entries(v).filter(([k])=>
          !/contact|client|customer|phone|mobile|iban|bank|cnp|cui|address|email/i.test(k)).map(([k,x])=>[k,safe(x,depth+1)]));
        return typeof v==='string'?v.slice(0,400):v;
      };
      for(const input of inputs){try{
        const p=await read('/special/transaction/get_transaction/'+input.id),h=p.transaction||{};
        if(input.resolve_identity===true&&!input.vin)input.vin=String(h.car_body_series||'').trim().toUpperCase();
        if(!/^[A-HJ-NPR-Z0-9]{17}$/.test(input.vin||''))throw Error('missing identity');
        if(String(h.transaction_head__id)!==input.id||String(h.car_body_series||'').trim().toUpperCase()!==input.vin
          ||(input.code&&h.transaction_head__code!==input.code))throw Error('identity mismatch');
        if(input.read_preoffer_chronology===true){
          const scalar=v=>v===null||['string','number','boolean'].includes(typeof v);
          const timeFields=Object.fromEntries(Object.entries(h).filter(([k,v])=>scalar(v)&&
            /(?:date|datetime|created|updated|modified|recorded|timestamp)/i.test(k)&&!/contact|client|customer|damage|insurance/i.test(k)));
          const notes=Object.fromEntries(['transaction_head__obs','transaction_head__car_obs'].filter(k=>h[k]).map(k=>[k,String(h[k]).slice(0,6000)]));
          const schema=(v,depth=0)=>depth>3?'nested':Array.isArray(v)?{array_count:v.length,item:v.length?schema(v[0],depth+1):null}:
            v&&typeof v==='object'?Object.fromEntries(Object.entries(v).filter(([k])=>!/contact|client|customer|phone|mobile|bank|cnp|email|address/i.test(k)).map(([k,x])=>[k,schema(x,depth+1)])):typeof v;
          out.push({id:input.id,code:h.transaction_head__code,identity_verified:true,type:h.transaction_head__type,
            chronology_fields:timeFields,current_observation_fields:notes,observation_version_time_confirmed:false,
            document_metadata_schema:schema(p.documents),source_fields:Object.keys(p),
            finding_record_fields:Object.keys(p).filter(k=>/finding|constatar|history|audit|log|observ|note/i.test(k)),
            excluded_reference_rows:true});continue;
        }
        const [car,client]=await Promise.all([
          h.car_id?read('/special/car/get_car',{car_id:String(h.car_id)}):{},
          h.contact_id?read('/special/contact/get_client',{contact_id:String(h.contact_id),transaction_id:input.id}):{}]);
        const types={};
        for(const k of ['contact_name__legal','contact_type','contact_type__name','person_type','customer_type','is_company','is_individual'])
          if(k in client)types[k]=safe(client[k]);
        const invoice={};for(const [k,v]of Object.entries(p))if(/invoice|factur/i.test(k))invoice[k]=safe(v);
        let powerLabels=[],powerLabelStatus='not_requested';
        if(input.read_power_unit===true){
          try{
            const r=await fetch('/special/transaction/index/'+input.id,{credentials:'same-origin',signal:AbortSignal.timeout(20000)});
            powerLabelStatus=r.ok&&!r.url.includes('/login')?'read':'unavailable';
            if(powerLabelStatus==='read'){
              const doc=new DOMParser().parseFromString(await r.text(),'text/html');
              const fields=[...doc.querySelectorAll('input,select')].filter(e=>[e.name,e.id,e.getAttribute('v-model'),e.getAttribute('v-model.number')].some(s=>/car_horsepower/.test(s||'')));
              const labels=fields.map(e=>[...doc.querySelectorAll('label')].find(l=>e.id&&l.htmlFor===e.id)?.textContent||e.closest('.form-group')?.querySelector('label')?.textContent||'');
              for(const label of [...new Set(labels.map(s=>s.replace(/\s+/g,' ').trim()))]){
                if(label.length<=90&&/putere|power|horsepower|\bkW\b|\bCP\b/i.test(label)&&!/[0-9]{7}/.test(label))
                  powerLabels.push({field:'car_horsepower',label,source:'DSM transaction view car form'});
              }
            }
          }catch(e){powerLabelStatus='unavailable';}
        }
        let invoiceView=null;
        if(input.read_invoice===true&&String(p.invoice_info?.invoice_head__id||'').match(/^\d+$/)){
          const invoiceId=String(p.invoice_info.invoice_head__id);
          try{
            const ir=await fetch('/fas/cashier/invoices/'+invoiceId,{credentials:'same-origin',signal:AbortSignal.timeout(20000)});
            if(!ir.ok||ir.url.includes('/login'))throw Error('Invoice read unavailable');
            const html=await ir.text(),d=new DOMParser().parseFromString(html,'text/html');
            const clean=e=>(e?.textContent||'').replace(/\s+/g,' ').trim().slice(0,400);
            const tables=[];const tableColumns=[];
            for(const table of d.querySelectorAll('table')){
              const headers=[...table.querySelectorAll(':scope > thead th,:scope > thead td')].map(clean);
              tableColumns.push(headers);
              const fiscalRows=[...table.querySelectorAll('tr')].filter(tr=>!tr.querySelector('tr')&&[...tr.querySelectorAll('a[href]')].some(a=>(a.getAttribute('href')||'').includes('/fas/cashier/invoices/'+invoiceId+'/rows/')));
              if(!fiscalRows.length&&(!/cant/i.test(headers.join(' '))||!/denum|articol|produs|descrier|servicii|nume/i.test(headers.join(' '))))continue;
              const selectedRows=fiscalRows.length?fiscalRows:[...table.querySelectorAll(':scope > tbody > tr')];
              tables.push({headers,rows:selectedRows.slice(0,250).map(tr=>[...tr.children].map(cell=>({text:clean(cell),inputs:[...cell.querySelectorAll('input,select')].filter(el=>!/token|contact|client|cnp|cui|phone/i.test(el.name||'')).map(el=>({name:el.name,value:el.value})).slice(0,10)}))),row_links:selectedRows.map(tr=>[...tr.querySelectorAll('a[href]')].map(a=>new URL(a.getAttribute('href'),ir.url).pathname).filter(path=>path.includes('/rows/')))});
            }
            const fields=[...d.querySelectorAll('input,select')].filter(el=>/(?:invoice|document).*(?:__id|__code|__type|__date|__status)$/.test(el.name||'')&&!/contact|client|cnp|cui|token/i.test(el.name)).map(el=>({name:el.name,value:el.value}));
            const scripts=[...d.scripts].filter(s=>s.src).map(s=>new URL(s.getAttribute('src'),ir.url).pathname);
            const inline=[...d.scripts].filter(s=>!s.src).map(s=>s.textContent||'').join('\n');
            const variables=[...inline.matchAll(/\b(?:var|let|const)\s+([A-Za-z_$][\w$]*)/g)].map(m=>m[1]);
            const readPaths=[...html.matchAll(/\/(?:fas|special)\/[A-Za-z0-9_/-]*(?:invoice|transaction)[A-Za-z0-9_/-]*/gi)].map(m=>m[0]);
            const codes=[...new Set((d.body.textContent||'').match(/\bPHALB-\d+\b/g)||[])];
            invoiceView={id:invoiceId,path:new URL(ir.url).pathname,codes,fields,tables,table_columns:tableColumns,script_paths:[...new Set(scripts)],inline_variables:[...new Set(variables)],observed_paths:[...new Set(readPaths)]};
            if(input.read_document===true){
              const pr=await fetch('/fas/cashier/invoices/'+invoiceId+'/document/view',{credentials:'same-origin',signal:AbortSignal.timeout(20000)});
              const ct=pr.headers.get('content-type')||'';
              invoiceView.document={status:pr.status,content_type:ct,path:new URL(pr.url).pathname};
              if(pr.ok&&ct.includes('html')){
                const pd=new DOMParser().parseFromString(await pr.text(),'text/html');
                invoiceView.document.tables=[...pd.querySelectorAll('table')].filter(t=>/cant/i.test(t.textContent||'')&&/denum|produs|servicii/i.test(t.textContent||'')).map(t=>[...t.querySelectorAll('tr')].filter(tr=>!tr.querySelector('tr')).map(tr=>[...tr.children].map(clean)));
              }else if(pr.ok&&ct.includes('pdf')&&input.read_pdf===true){
                const bytes=new Uint8Array(await pr.arrayBuffer());if(bytes.length<=5*1024*1024){let binary='';for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));invoiceView.document.pdf_base64=btoa(binary);}
              }
            }
          }catch(e){invoiceView={id:invoiceId,error:'invoice_view_unavailable'};}
        }
        out.push({id:input.id,code:h.transaction_head__code,vin:input.vin,
          registered_car_vin:String(car.car_body_series||'').trim().toUpperCase(),
          registration:h.car_auto_number,vehicle:[h.car_brand__name||car.car_brand__name,h.car_model__name||car.car_model__name].filter(Boolean).join(' '),
          technical_identity:{source:'DSM /special/car/get_car',year:Number(car.car_manufacture_year)||null,
            engine_or_variant:String(car.car_engine||''),displacement_cc:Number(car.car_engine_capacity)||null,
            source_fields:{year:'car_manufacture_year',engine_or_variant:'car_engine',displacement_cc:'car_engine_capacity'}},
          native_vehicle_fact_fields:Object.fromEntries(Object.entries(car).filter(([k,v])=>
            /^car_(?:brand|model|submodel|type|engine|fuel|gearbox|transmission|drive|power|horsepower|manufacture_year|tecrmi|tecdoc)/i.test(k)
            &&!/(?:price|contact|phone|owner|client|customer|vin|body_series)/i.test(k)
            &&(v===null||['string','number','boolean'].includes(typeof v))).map(([k,v])=>[k,typeof v==='string'?v.slice(0,200):v])),
          native_power_field_labels:powerLabels,native_power_label_status:powerLabelStatus,
          description:h.transaction_head__description,status:h.transaction_head__status,type:h.transaction_head__type,
          parent_code:h.parent_transaction_code,parent_type:h.parent_transaction_type,
          parts:(p.transaction_rows||[]).filter(r=>r.transaction_row__type==='P').map(r=>({code:r.transaction_row__code,manufacturer:r.transaction_row__manufacturer,name:r.transaction_row__name,quantity:r.transaction_row__qty__line,unit:r.transaction_row__stock__id__uom})),
          labors:(p.transaction_rows||[]).filter(r=>r.transaction_row__type==='W').map(r=>({code:r.transaction_row__code,name:r.transaction_row__name,quantity:r.transaction_row__qty__line,unit:r.transaction_row__stock__id__uom})),
          source_fields:Object.keys(p),head_fields:Object.keys(h),client_fields:Object.keys(client),client_type_fields:types,
          children:safe(p.transaction_head_childs||[]),related_documents:safe(p.transaction_head_transactions||[]),invoice_fields:invoice,invoice_view:invoiceView});
      }catch(e){out.push({id:input.id,error:'reference_read_failed'});}}
      return JSON.stringify(out);
    })()'''.replace('__CASES__',json.dumps(cases))
    result=await _evaluate(expression)
    for item in result:confirmed_power_identity(item)
    if any(c.get('resolve_parent') for c in cases):
        from dsm_readonly import _search_transactions
        for doc,case in zip(result,cases):
            if not case.get('resolve_parent') or doc.get('error') or str(doc.get('parent_type'))!='1' or not doc.get('parent_code'):continue
            rows=await _search_transactions(str(doc.get('registration') or ''))
            ids={str(r.get('transaction_id')) for r in rows if str(r.get('transaction_type'))=='1'
                 and (r.get('transaction_head__code') or r.get('code'))==doc['parent_code']
                 and str(r.get('transaction_id') or '').isdigit()}
            doc['parent_ids']=sorted(ids)
    return result

async def live_candidates(offset=0):
    from dsm_open_orders_readonly import _evaluate
    # Native history uses mode 3; mode 1 only lists active work and is not a
    # source for selecting billed comparison cases. This does not run imports.
    expression=r'''(async()=>{
      const r=await fetch('/special/home/get-transactions',{method:'POST',credentials:'same-origin',headers:{Accept:'application/json','Content-Type':'application/x-www-form-urlencoded','X-CSRF-TOKEN':document.querySelector('meta[name="csrf-token"]')?.content||''},body:new URLSearchParams({offset:__OFFSET__,limit:100,show_completed_transactions:3}),signal:AbortSignal.timeout(15000)});
      if(!r.ok||r.url.includes('/login'))throw Error('DSM unavailable');const p=await r.json();return JSON.stringify({rows:Array.isArray(p)?p:p.transactions,limit:p.limit||100});})()'''.replace('__OFFSET__',str(offset))
    page=await _evaluate(expression);rows=page.get('rows') or [];out=[]
    for r in rows:
        ident=str(r.get('transaction_id') or r.get('id') or '')
        status=str(r.get('status') or r.get('transaction_head__status') or '')
        code=str(r.get('code') or r.get('transaction_head__code') or '')
        if not ident.isdigit() or status not in {'billed','closed'} or not re.match(r'(?:PHDEV|ALB)-\d+',code,re.I):continue
        out.append(dict(id=ident,code=code,status=status,
            registration=str(r.get('car_no') or r.get('car_number') or ''),
            vehicle=str(r.get('car') or ''),vin=str(r.get('car_body_series') or ''),
            description=str(r.get('description') or r.get('transaction_head__description') or '')[:4000],
            service_date=str(r.get('record_date') or r.get('transaction_head__date') or '')))
    return dict(candidates=out,page_rows=len(rows),offset=offset,next_offset=offset+len(rows),
        has_more=len(rows)>=int(page.get('limit') or 100),read_only=True)


def document(payload,vin,expected_id):
    h=payload.get('transaction') or {}
    if str(h.get('transaction_head__id'))!=str(expected_id) or h.get('car_body_series')!=vin:
        raise ValueError('Documentul DSM nu corespunde cazului de test.')
    rows=payload.get('transaction_rows') or []
    output=dict(id=str(expected_id),code=str(h.get('transaction_head__code') or ''),vin=vin,
        collection='transaction',source='DSM · citire directă',verified=True,scope_confirmed=False,
        date=str(h.get('transaction_head__date') or ''),parts=[],labors=[])
    for r in rows:
        kind=r.get('transaction_row__type')
        if kind not in {'P','W'}:continue
        output['parts' if kind=='P' else 'labors'].append(dict(
            code=r.get('transaction_row__code') or '',manufacturer=r.get('transaction_row__manufacturer') or '',
            name=r.get('transaction_row__name') or '',quantity=r.get('transaction_row__qty__line'),
            unit=r.get('transaction_row__stock__id__uom') or ''))
    return output


async def read_advisor(data):
    from dsm_open_orders_readonly import _evaluate
    from dsm_readonly import _search_transactions
    ident=str(data.get('work_order_id') or '')
    if not ident.isdigit():raise ValueError('Completează ID-ul devizului DSM pentru această citire.')
    async def read(ident):
        expression='''(async()=>{
          const r=await fetch('/special/transaction/get_transaction/'+__ID__,{credentials:'same-origin',signal:AbortSignal.timeout(15000)});
          if(!r.ok||r.url.includes('/login'))throw Error('DSM authentication required');
          const p=await r.json();return JSON.stringify({transaction:p.transaction,transaction_rows:p.transaction_rows});
        })()'''.replace('__ID__',json.dumps(ident))
        return await _evaluate(expression)
    root=await read(ident);doc=document(root,data['vin'],ident);h=root['transaction']
    if data.get('work_order_code') and data['work_order_code']!=doc['code']:
        raise ValueError('Codul documentului DSM nu corespunde devizului selectat pentru test.')
    kind=str(h.get('transaction_head__type'))
    if kind=='1':return doc
    if kind!='2' or str(h.get('parent_transaction_type'))!='1' or not h.get('parent_transaction_code'):
        raise ValueError('Oferta inițială nu este legată explicit de acest deviz. Adaugă documentul de referință verificat.')
    registration=str(h.get('car_auto_number') or data['registration'])
    rows=await _search_transactions(registration)
    matches={str(r.get('transaction_id')) for r in rows
        if str(r.get('transaction_type'))=='1'
        and (r.get('transaction_head__code') or r.get('code'))==h['parent_transaction_code']
        and str(r.get('transaction_id') or '').isdigit()}
    if len(matches)!=1:raise ValueError('Oferta inițială nu poate fi identificată univoc în DSM.')
    parent=next(iter(matches));payload=await read(parent);advisor=document(payload,data['vin'],parent)
    if str(payload['transaction'].get('transaction_head__type'))!='1' or advisor['code']!=h['parent_transaction_code']:
        raise ValueError('Legătura ofertă–deviz nu este confirmată.')
    return advisor
