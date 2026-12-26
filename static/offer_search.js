/* Two advisor actions, persistent feedback, no automatic reload of an edited offer. */
(()=>{
  const panel=document.getElementById('offer-search');
  if(!panel)return;
  const id=panel.dataset.requestId,box=document.getElementById('all_search_status');
  const partsButton=document.getElementById('all_search_btn'),labourButton=document.getElementById('labour_only_btn');
  let mode=sessionStorage.getItem('offer-search-mode:'+id)||'parts_and_labour',timer,failures=0,generation=0;
  const running=new Set(['queued','running','identifying','standby','pending','waiting']);
  function busy(value){partsButton.disabled=value;labourButton.disabled=value;panel.setAttribute('aria-busy',String(value));}
  function notice(text,tone='progress'){
    box.hidden=false;box.style.display='block';box.dataset.tone=tone;box.replaceChildren();
    const heading=document.createElement('strong');heading.textContent=text;box.append(heading);
    box.setAttribute('role',tone==='error'?'alert':'status');
  }
  function detail(text){const line=document.createElement('div');line.textContent=text;box.append(line);}
  async function json(response){
    let data;try{data=await response.json();}catch{throw Error('Serverul nu a răspuns corect. Încearcă din nou.');}
    if(!response.ok||data.ok===false)throw Error(data.detail||data.message||data.labour?.message||'Căutarea nu a putut porni.');
    return data;
  }
  async function poll(epoch=generation){
    clearTimeout(timer);
    try{
      const state=await json(await fetch(`/api/requests/${id}/search-status?mode=${encodeURIComponent(mode)}`,{cache:'no-store',signal:AbortSignal.timeout(20000)}));
      if(epoch!==generation)return;
      failures=0;const active=running.has(state.status);
      notice(state.message,state.status==='ready'?'success':state.status==='needs_verification'?'error':'progress');
      for(const row of state.sources||[]){
        detail(`${row.name}: ${row.label}${row.message?' — '+row.message:''}`);
      }
      const labour=(state.sources||[]).find(row=>row.name==='Manoperă');
      if(labour&&!['ready','complete','completed'].includes(labour.status)){
        for(const row of state.labour_sources||[]){
          if(!['not_started','standby','ready','complete','completed'].includes(row.status)&&row.message)
            detail(`${row.name}: ${row.message}`);
        }
      }
      if(!active&&state.missing_operations?.length)
        detail('Timpi neconfirmați: '+state.missing_operations.join('; ')+'.');
      if(active){busy(true);timer=setTimeout(()=>poll(epoch),3500);}
      else{
        busy(false);
        if(state.finished){
          const button=document.createElement('button');button.type='button';button.className='blue small';
          button.textContent='Afișează rezultatele';button.onclick=async()=>{if(window.AlbatrosAI?.whenIdle)await window.AlbatrosAI.whenIdle();location.reload();};
          box.append(button);detail('Rezultatele sunt salvate. Modificările nesalvate din ofertă rămân pe ecran.');
        }
      }
    }catch(error){
      if(epoch!==generation)return;
      failures++;notice('Nu pot verifica starea căutării.', 'error');detail(error.message);
      if(failures<3){detail('Reîncerc verificarea în câteva secunde.');timer=setTimeout(()=>poll(epoch),5000);}
      else{busy(false);detail('Reîncarcă pagina pentru a verifica rezultatele salvate.');}
    }
  }
  async function start(nextMode,liveCatalogues=false){
    clearTimeout(timer);generation++;const epoch=generation;
    mode=nextMode;sessionStorage.setItem('offer-search-mode:'+id,mode);busy(true);
    notice(mode==='labour_only'?'Pornesc căutarea timpilor de manoperă…':'Pornesc căutarea pieselor și a manoperei…');
    try{
      const query=document.getElementById('search_query').value.trim();
      if(!query)throw Error('Completează lucrarea sau piesele solicitate.');
      const route=mode==='labour_only'?'labour-only-start':'offer-start';
      const suffix=liveCatalogues?'?live_catalogues=true':'';
      const result=await json(await fetch(`/api/requests/${id}/${route}${suffix}`,{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query}),signal:AbortSignal.timeout(45000)}));
      if(epoch!==generation)return;
      if(result.labour?.ok===false){notice('Piesele au pornit, dar manopera nu a putut porni.','error');detail(result.labour.message||'Verifică identificarea vehiculului.');}
      else notice('Căutarea a pornit. Urmăresc rezultatul aici.');
      await poll(epoch);
    }catch(error){
      if(epoch!==generation)return;
      busy(false);notice('Căutarea nu a putut fi confirmată.','error');detail(error.message);
      detail('Dacă legătura s-a întrerupt, verifică mai întâi rezultatul înainte să pornești din nou.');
    }
  }
  window.startAllSearches=(live=false)=>start('parts_and_labour',live);
  window.startLabourOnly=()=>window.AlbatrosHaynesOffer?window.AlbatrosHaynesOffer.start():start('labour_only');
  poll();
})();
