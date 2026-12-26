/* Two aligned document lists and honest diagnostics of the original prediction. */
let labFilterInitialized=false;
const coverageNames={confirmed:'Confirmat integral',found_unverified:'Cod găsit · de verificat',missing:'Negăsit',not_tested:'Netestat',reference_unusable:'Cod de referință incomplet'};
function coveragePercent(value){return value===null||value===undefined?'—':new Intl.NumberFormat('ro-RO',{maximumFractionDigits:1}).format(value)+'%'}
function coverageBasis(){return document.getElementById('coverageBasis').value}
function coverageCell(report,prior){
  const td=node('td');
  append(td,node('strong',coveragePercent(report?.found_percent)),node('span',report?.available?`${report.found} / ${report.total} repere · cod găsit`:'Comparație indisponibilă','sub'),node('span',report?.available?`${coveragePercent(report.confirmed_percent)} confirmate integral`:'Așteaptă rularea și documentul','sub'),node('span',report?.available?`${report.quantity_read??0} cantități citite din sursă`:'','sub'));
  if(!report?.available&&prior?.available)td.append(node('span',`Ultima rulare încheiată: ${prior.found}/${prior.total} coduri (${coveragePercent(prior.found_percent)})`,'sub'));
  const meter=node('progress');meter.max=100;meter.value=report?.found_percent??0;meter.setAttribute('aria-label','Procent coduri găsite');td.append(meter);return td;
}
function caseCell(c){const td=node('td');append(td,node('strong',c.data.work_order_code||'Deviz nespecificat'),node('span',(c.data.registration||'')+' · '+(c.data.vehicle||''),'sub row-vehicle'),node('span',c.data.intake||groupLabel(c.data.work_group),'sub row-intake'));return td}
function selectableRow(c){const tr=node('tr','','selectable');tr.dataset.caseId=c.id;tr.tabIndex=0;tr.setAttribute('aria-label','Deschide '+(c.data.work_order_code||'devizul'));tr.onclick=()=>openCase(c.id);tr.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();openCase(c.id)}};return tr}
function renderParallel(){
  renderQuality();const q=$('#search').value.toLocaleLowerCase('ro'),batch=$('#batchFilter').value,basis=coverageBasis();
  const rows=state.cases.filter(c=>(!batch||c.batch_id===batch)&&[c.data.registration,c.data.vehicle,c.data.work_order_code,c.data.work_group,c.data.intake].join(' ').toLocaleLowerCase('ro').includes(q));
  const left=$('#cases'),right=$('#advisorCases');left.replaceChildren();right.replaceChildren();
  $('#referenceHeading').textContent=basis==='invoice'?'Factura / deviz final':'Ofertare consilier';
  for(const c of rows){
    const report=c.coverage?.references?.[basis],tr=selectableRow(c),rt=selectableRow(c),doc=c.data.references[basis];
    const hours=node('td',report?.labour.robot_hours!==null&&report?.labour.robot_hours!==undefined?report.labour.robot_hours+' h':'— h');
    hours.append(node('span',report?.labour.robot_hours!==null&&report?.labour.robot_hours!==undefined?'Timp din sursă':(report?.available?`${report.labour.normed_operations??0} timpi citiți · total de verificat`:'Citire indisponibilă'),'sub'));
    const status=node('td');status.append(['queued','running'].includes(c.state)?pill(c.state==='running'?'În curs':'În coadă'):c.state==='error'?pill(c.robot?.error==='provider_access_blocked'?'Acces catalog blocat':'Citire incompletă','bad'):c.run?.stale?pill('Rezultat vechi','warn'):c.run?pill('De verificat','warn'):pill('Netestat'));
    append(status,button('Deschide →',e=>{e.stopPropagation();openCase(c.id)},'btn small'));
    append(tr,caseCell(c),coverageCell(report,c.progress?.previous?.references?.[basis]),hours,status);left.append(tr);
    const reference=node('td');append(reference,node('strong',doc?.code||'Document lipsă'),node('span',report?.reference_available?report.total+' repere comparabile':'Referință de verificat','sub'),node('span',report?.excluded?report.excluded+' poziții aftermarket în afara modului OE':'','sub'));
    const rh=node('td',report?.labour.reference_hours!==null&&report?.labour.reference_hours!==undefined?report.labour.reference_hours+' h':'— h');
    rh.append(node('span',report?.labour.scope_confirmed?'Același conținut confirmat':'Conținut de verificat','sub'));
    append(rt,caseCell(c),reference,rh,append(node('td'),button('Compară →',e=>{e.stopPropagation();openCase(c.id)},'btn small')));right.append(rt);
  }
  $('#empty').hidden=rows.length>0;$('#empty h3').textContent=state.cases.length?'Niciun caz pentru acest filtru':'Un loc pentru comparații reale';$('#firstBatch').hidden=state.batches.length>0;
  $('#visibleCount').textContent='· '+rows.length;$('#tableFoot').textContent=rows.length+' devize în paralel · aceeași ordine în ambele tabele';
  $('#prepare').disabled=!state.batches.length;$('#runBatch').disabled=state.preview||!state.batches.length;$('#addCase').disabled=!state.batches.length;
}
function comparisonDetail(body,c){
  const section=node('section','','comparison-detail');section.setAttribute('aria-label','Robot și consilier în paralel');
  const tools=node('div','','comparison-tools'),select=node('select','','field');select.setAttribute('aria-label','Document de referință');
  select.add(new Option('Oferta consilierului','advisor'));select.add(new Option('Factura / deviz final','invoice'));select.value=coverageBasis();
  append(tools,node('h3','Robot vs. documentul verificat'),select);section.append(tools);const content=node('div');section.append(content);
  function draw(){
    content.replaceChildren();const report=c.coverage?.references?.[select.value],robot=c.robot||{},original=robot.validation_kind?(robot.frozen_prediction||{}):robot;
    const summary=node('div','','coverage-summary');if(c.robot?.error==='provider_access_blocked')summary.append(node('p','AutoTotal a blocat accesul. Rerularea este indisponibilă; rezultatul anterior este păstrat. Este necesară verificarea accesului autorizat la furnizor.'));
    append(summary,node('strong',coveragePercent(report?.found_percent)+' coduri găsite'),node('span',report?.available?`${report.found} din ${report.total} repere · ${report.confirmed} confirmate integral (${coveragePercent(report.confirmed_percent)})`:'Procentul se calculează după o rulare independentă și un document verificat.'));
    const missing=(report?.parts||[]).filter(p=>p.status==='missing');
    if(report?.available)summary.append(node('p',missing.length?'Negăsite: '+missing.map(p=>[p.code,p.name].filter(Boolean).join(' · ')).join('; '):'Nu există coduri negăsite în referința comparabilă. Verifică separat aplicabilitatea și cantitățile.'));
    if(report?.available)summary.append(node('p',`${report.quantity_read??0} cantități cu UM citite din sursă; ${report.quantity_matches??0} coincid cu referința. Aplicabilitatea rămâne o verificare separată.`));
    const prior=c.progress?.previous?.references?.[select.value];if(prior&&c.progress.same_frozen_input)summary.append(node('p',`Comparație cu ultima rulare încheiată, pe aceeași solicitare: coduri ${prior.found??'—'} → ${report?.found??'—'}; cantități citite ${prior.quantity_read??0} → ${report?.quantity_read??'—'}; repere confirmate ${prior.confirmed??0} → ${report?.confirmed??'—'}.`));
    summary.append(node('p','Cod găsit nu înseamnă piesă corect ofertată. Alternativele și codurile aftermarket nu sunt echivalate automat.'));
    if(report?.excluded)summary.append(node('p',report.excluded+' poziții aftermarket excluse din procentul OE; nu sunt declarate găsite.'));
    if(c.coverage?.state==='partial')summary.append(node('p','Rulare incompletă: reperele încă negăsite pot proveni din citiri neîncheiate.'));
    content.append(summary);
    const grid=node('div','','comparison-grid');
    for(const side of ['robot','reference']){
      const pane=node('article','','comparison-pane '+side),table=node('table');
      pane.append(node('h3',side==='robot'?'Ofertare robot · predicția inițială':select.value==='invoice'?'Factura / deviz final':'Ofertare consilier'));
      const head=node('thead'),hr=node('tr');['Reper / cod','Cant. / UM','Rezultat'].forEach(s=>hr.append(node('th',s)));head.append(hr);table.append(head);
      const tb=node('tbody');for(const p of report?.parts||[]){
        const row=node('tr','',p.status==='missing'?'changed':'');const part=node('td');
        const predicted=[...(original.parts||[]),...(original.proposed_parts||[])].find(x=>String(x.code||'').replace(/[^a-z0-9]/gi,'').toUpperCase()===String(p.code).replace(/[^a-z0-9]/gi,'').toUpperCase());
        append(part,node('strong',side==='robot'&&p.status==='missing'?'—':p.code||'Cod lipsă'),node('span',p.name,'sub'),node('span',p.manufacturer,'sub'));
        const amount=side==='robot'?(p.status==='confirmed'?p.quantity+' '+p.unit:p.native_quantity!==null&&p.native_quantity!==undefined?p.native_quantity+' '+p.native_unit:'De verificat'):String(p.quantity??'?')+' '+p.unit;
        append(row,part,node('td',amount),append(node('td'),pill(coverageNames[p.status]||'De verificat',p.status==='confirmed'?'good':p.status==='missing'?'bad':'warn')));tb.append(row);
      }
      table.append(tb);pane.append(append(node('div','','table-wrap'),table));if(!report?.parts?.length)pane.append(node('p','Nu există repere comparabile în document.','light'));grid.append(pane);
    }
    content.append(grid);
    const h=report?.labour||{},hours=node('div','','labour-summary');
    const format=v=>v===null||v===undefined?'Neconfirmate':v+' h';
    append(hours,node('h3','Timpi de manoperă'),node('p','Robot: '+format(h.robot_hours)+' · Document: '+format(h.reference_hours)),node('p',h.delta!==null&&h.delta!==undefined?'Diferență robot − document: '+h.delta+' h':'Diferența nu este calculată până la confirmarea aceluiași conținut al lucrării.'));
    if(h.native_partition_subtotal!==null&&h.native_partition_subtotal!==undefined)hours.append(node('p','Subtotal din suboperațiile native reconciliate: '+h.native_partition_subtotal+' h. Nu reprezintă totalul întregii lucrări.'));
    const priorHours=c.progress?.previous?.references?.[select.value]?.labour;if(priorHours)hours.append(node('p','Total normat înainte: '+format(priorHours.robot_hours)+' · acum: '+format(h.robot_hours)));
    const plans=robot.operation_plan||[];if(plans.length)hours.append(node('p',plans.filter(p=>p.status==='selected').length+' / '+plans.length+' operații identificate în catalog; variantele și suprapunerile se verifică în dovezile tehnice.'));
    content.append(hours);
  }
  select.onchange=draw;draw();body.append(section);
}
