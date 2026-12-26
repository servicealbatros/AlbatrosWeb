const $=s=>document.querySelector(s);
async function send(message){const r=await chrome.runtime.sendMessage(message);if(r?.ok===false)throw Error(r.error);return r}
async function refresh(){try{const s=await send({action:'status'});$('#status').textContent=(s.lastStatus||'Neconectat')+(s.document?'\nDeviz '+s.document.transaction_id+' · '+s.document.vehicle:'')}catch(e){$('#status').textContent=e.message}}
$('#connect').onclick=async()=>{try{const [tab]=await chrome.tabs.query({active:true,currentWindow:true});$('#status').textContent='Se verifică accesul numai pentru citire…';await send({action:'pair',tabId:tab.id,code:$('#code').value.trim(),label:$('#label').value.trim()});$('#code').value='';await refresh()}catch(e){$('#status').textContent=e.message}};
$('#read').onclick=async()=>{try{await send({action:'read-now'});await refresh()}catch(e){$('#status').textContent=e.message}};
$('#stop').onclick=async()=>{await send({action:'stop'});await refresh()};refresh();
