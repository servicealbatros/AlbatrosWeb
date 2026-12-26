/* Local Haynes reads complete the draft without reloading unsaved parts. */
(()=>{
  const panel=document.getElementById('offer-search');if(!panel)return;
  const id=panel.dataset.requestId,box=document.getElementById('haynes_offer_status');
  const button=document.getElementById('labour_only_btn');
  const fields=['operation','additional_operation','additional_hours','technical_hours','expected_hours','booking_hours','labour_price_ron','hourly_rate_ron','labour_reviewed'];
  const active=new Set(['queued','running']);let timer,failures=0,applied=null,generation=0;
  function signature(){return JSON.stringify([...fields.map(id=>{const n=document.getElementById(id);return [id,n?.type==='checkbox'?n.checked:n?.value]}),
    ...[...document.querySelectorAll('.labour-operation-row')].map(row=>[row.dataset.operationId,row.querySelector('.labour-operation-name')?.value,row.querySelector('.labour-operation-hours')?.value])]);}
  let initial=signature();
  function node(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;}
  async function json(response){const data=await response.json();if(!response.ok)throw Error(data.detail||'Citirea Haynes nu s-a încheiat.');return data;}
  function notice(text,tone='progress'){box.hidden=false;box.dataset.tone=tone;box.replaceChildren(node('strong',text));}
  function line(text){box.append(node('p',text));}
  function candidates(data){
    if(data.operations?.length){const table=node('table');for(const r of data.operations){const row=node('tr');row.append(node('td',r.haynes_operation||r.canonical),node('td',r.technical_hours+' h'));table.append(row);}box.append(table);}
    if(data.missing_operations?.length)line('De verificat: '+data.missing_operations.map(r=>r.canonical||r.id).join('; '));
  }
  function fill(patch){
    for(const key of fields){const n=document.getElementById(key);if(!n||!(key in patch))continue;if(n.type==='checkbox')n.checked=false;else n.value=patch[key];}
    const target=document.getElementById('haynes-offer-labour-editor');
    if(target){const table=node('table'),body=node('tbody');table.append(body);
      for(const row of patch.labour_operations||[]){
        const tr=node('tr');tr.className='labour-operation-row';tr.dataset.operationId=row.id;tr.dataset.source=row.source;
        const name=node('input');name.className='labour-operation-name';name.value=row.name;name.style.width='100%';
        const hours=node('input');hours.className='labour-operation-hours';hours.type='number';hours.min='0';hours.max='100';hours.step='.01';hours.value=row.hours;
        hours.addEventListener('input',()=>window.recalcLabour?.());name.addEventListener('input',()=>window.markLabourChanged?.());
        const a=node('td'),b=node('td');a.append(name);b.append(hours,' h');tr.append(a,b,node('td',row.source));body.append(tr);
      }
      target.replaceChildren(node('h3','Timpi extrași din Haynes'),table,node('p','Timpul de catalog și marja de ofertare rămân separate. Verifică oferta înainte de trimitere.'));
    }
    const base=document.getElementById('base_expected_hours');if(base)base.value=patch.expected_hours;
    window.updateTotal?.();initial=signature();
  }
  async function poll(epoch=generation){
    clearTimeout(timer);
    try{
      const state=await json(await fetch(`/api/requests/${id}/haynes-local`,{cache:'no-store',signal:AbortSignal.timeout(20000)}));if(epoch!==generation)return;failures=0;
      if(state.status==='not_started')return;
      button.disabled=active.has(state.status);
      notice(state.message,state.status==='ready'?'success':active.has(state.status)?'progress':'error');candidates(state);
      if(state.application==='added_to_draft'){
        if(applied!==state.id){
          if(signature()===initial){fill(state.draft_patch);applied=state.id;line('Timpii și valoarea manoperei au fost completate automat în ofertă.');}
          else line('Timpii sunt salvați pentru ofertă. Câmpurile de manoperă modificate pe ecran au fost păstrate.');
        }else line('Manopera extrasă este în ofertă; poți continua verificarea.');
      }else if(state.application==='advisor_values_kept')line('Valorile introduse de consilier au fost păstrate. Timpii robotului sunt afișați mai sus pentru comparație.');
      else if(state.application==='already_in_draft')line('Timpii sunt deja în ciorna salvată.');
      else if(state.application==='needs_verification')line('Normele nu au fost adunate sau completate automat în manoperă. Verifică operațiile, suprapunerile și tariful.');
      if(state.status==='worker_unavailable'){const link=node('a','Reconectează laptopul în Master ↗');link.href='/acuratete/haynes-local';link.target='_blank';link.rel='noopener';box.append(link);}
      if(active.has(state.status))timer=setTimeout(()=>poll(epoch),3500);
    }catch(error){
      if(epoch!==generation)return;notice(error.message,'error');if(++failures<3)timer=setTimeout(()=>poll(epoch),5000);else button.disabled=false;
    }
  }
  async function start(){
    clearTimeout(timer);generation++;const epoch=generation;button.disabled=true;notice('Trimit lucrarea robotului Haynes de pe laptop…');
    try{
      const query=document.getElementById('search_query').value.trim();
      await json(await fetch(`/api/requests/${id}/haynes-local-start`,{method:'POST',headers:{'Content-Type':'application/json','X-Human-Action':'extract-haynes-offer'},
        body:JSON.stringify({query,gearbox:document.getElementById('haynes_gearbox')?.value.trim()||''}),signal:AbortSignal.timeout(20000)}));
      if(epoch!==generation)return;applied=null;await poll(epoch);
    }catch(error){button.disabled=false;notice(error.message,'error');const link=node('a','Conectează laptopul în Master ↗');link.href='/acuratete/haynes-local';link.target='_blank';link.rel='noopener';box.append(link);}
  }
  window.AlbatrosHaynesOffer={start};poll();
})();
