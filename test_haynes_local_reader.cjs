/* Synthetic isolated-world reader tests; never attaches to a user's browser. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {webcrypto}=require('node:crypto');
const test=require('node:test');
const documentFixture=()=>({transaction:{transaction_head__id:'9',car_body_series:'WVWZZZ1KZAW000001',car_haynes_model_id:100,car_haynes_submodel_id:200,car_brand__name:'Test',car_model__name:'Vehicle',client_name:'PRIVATE CUSTOMER',client_phone:'PRIVATE PHONE'},transaction_rows:[{id:1,qty:1}]});
const identity={transaction_id:'9',vin:'WVWZZZ1KZAW000001',model_id:'100',repair_type_id:'200',vehicle:'Test Vehicle'};
const row=(extra={})=>({id:'10',name:'Înlocuire plăcuţe de frână faţă',time_value:'0,7',id_model:'100',id_repair_type:'200',typeCategory:'CAR',...extra});
const source=(...nodes)=>({status:1,data:{repair_times_search:[{name:'Brakes',nodes}]}});
function fixture(options={}){
  const calls=[];let reads=0;
  const context={module:{exports:{}},location:{href:options.url||'https://apps.dsmpro.ro/special/transaction/index/9'},URL,URLSearchParams,AbortSignal,TextEncoder,crypto:webcrypto,
    document:{querySelector:selector=>{assert.equal(selector,'meta[name="csrf-token"]');return {content:'LOCAL CSRF'}}},
    fetch:async(url,request)=>{
      calls.push({url,request});const path=new URL(url).pathname;
      let payload;
      if(options.barrier)return {status:403,type:'basic',text:async()=>'<title>Performing security verification</title>'};
      if(path==='/special/transaction/get_transaction/9'){
        payload=documentFixture();reads++;
        if(options.changed&&reads>1)payload.transaction_rows[0].qty=2;
        if(options.mismatch)payload.transaction.car_body_series='WVWZZZ1KZAW000002';
        if(options.noRows)delete payload.transaction_rows;
      }else if(path==='/client_receptionist/transactions/haynes_repair_time_search/9')payload=source(row());
      else if(path==='/client_receptionist/transactions/haynes_repair_info/9')payload={status:1,data:{included_info:[{description:'Wheel removal',value:.2,id:'50'}],to_follow_info:[]}};
      else throw Error('Forbidden network call: '+path);
      return {status:200,type:'basic',text:async()=>JSON.stringify(payload)};
    }};
  vm.runInNewContext(fs.readFileSync('haynes_mechanic_bridge/reader.js','utf8'),context);
  return {reader:context.module.exports,calls};
}
const job=()=>({document:{...identity},queries:['plăcuţe']});

test('only exact native read routes and bodies are permitted',()=>{
  const {reader:r}=fixture();
  assert(r.allowed('GET','/special/transaction/get_transaction/9',null,'9'));
  assert(r.allowed('POST','/client_receptionist/transactions/haynes_repair_time_search/9',{haynes_rt_search:'disc'},'9'));
  for(const path of ['/special/transaction/update/9','/special/transaction/get_transaction/8','/special/transaction/get_transaction/9?save=1','/client_receptionist/transactions/haynes_save_repair/9','/client_receptionist/transactions/haynes_categories/9','/special/car/update_car_detail']){
    for(const method of ['GET','POST','PUT','DELETE'])assert(!r.allowed(method,path,method==='POST'?{}:null,'9'),method+path);
  }
  assert(!r.allowed('POST','/client_receptionist/transactions/haynes_repair_time_search/9',{haynes_rt_search:'disc',save:1},'9'));
});

test('native matching rejects another vehicle, wrong units and wrong source category',()=>{
  const {reader:r}=fixture();
  const rows=r.rows(source(row(),row({id:'11',id_model:'101'}),row({id:'12',id_repair_type:'201'}),row({id:'13',time_value:'40 min'}),row({id:'14',typeCategory:'TRUCK'})),identity);
  assert.equal(rows.length,1);assert.equal(rows[0].technical_hours,.7);
  for(const value of [true,false,'inf','NaN',0,-2,'40 min','EUR 1.3'])assert.equal(r.hours(value),null);
  for(const payload of [{status:1,data:1},{status:1,data:[]},{status:0,data:{}},{status:1,data:{},haynes_incomplete:1}])assert.throws(()=>r.rows(payload,identity));
  let deep=row();for(let i=0;i<9;i++)deep={name:'Level',nodes:[deep]};
  assert.throws(()=>r.rows({status:1,data:{repair_times_search:[deep]}},identity));
});

test('full extraction posts only native catalogue reads and sends no commercial or session data',async()=>{
  const {reader:r,calls}=fixture();
  const inspected=await r.safe('inspect');assert(inspected.ok);assert.equal(inspected.value.vin,identity.vin);
  const read=await r.safe('run',job());assert(read.ok);assert.equal(read.value.rows[0].technical_hours,.7);
  const detailed=await r.safe('details',job(),read.value,['10']);assert(detailed.ok);
  assert.equal(detailed.value.details[0].included_operations[0].value,.2);
  assert.equal(detailed.value.before_sha256,detailed.value.after_sha256);
  const serialized=JSON.stringify(detailed);
  for(const forbidden of ['PRIVATE CUSTOMER','PRIVATE PHONE','LOCAL CSRF','client_name','transaction_rows'])assert(!serialized.includes(forbidden));
  for(const call of calls){
    const body=call.request.body?Object.fromEntries(call.request.body):null;
    assert(r.allowed(call.request.method,new URL(call.url).pathname,body,'9'));
    assert.equal(call.request.credentials,'same-origin');assert.equal(call.request.redirect,'manual');
  }
});

test('provider challenge stops at first request without retry',async()=>{
  const {reader:r,calls}=fixture({barrier:true});const value=await r.safe('run',job());
  assert(!value.ok);assert.equal(value.status,'human_verification_required');assert.equal(calls.length,1);
});

test('wrong VIN stops before source POST; changed document or absent lines invalidates result',async()=>{
  for(const options of [{mismatch:true},{changed:true},{noRows:true}]){
    const {reader:r,calls}=fixture(options);const value=await r.safe('run',job());assert(!value.ok);
    assert.equal(value.status,options.mismatch?'vehicle_mismatch':options.changed?'document_changed':'source_contract_changed');
    if(options.mismatch)assert(!calls.some(c=>c.request.method==='POST'));
  }
});

test('current tab and matched native IDs restrict all reads',async()=>{
  for(const url of ['https://apps.dsmpro.ro/special/transaction/index/8','https://apps.dsmpro.ro.attacker.test/special/transaction/index/9','http://apps.dsmpro.ro/special/transaction/index/9']){
    const {reader:r,calls}=fixture({url});assert(!(await r.safe('run',job())).ok);assert.equal(calls.length,0);
  }
  const {reader:r,calls}=fixture();const read=await r.safe('run',job());const before=calls.length;
  const value=await r.safe('details',job(),read.value,['999']);assert(!value.ok);assert.equal(value.status,'read_forbidden');assert.equal(calls.length,before);
});

test('extension worker keeps the connection secret out of reader arguments and popup status',async()=>{
  let state={};const messages=[],sent=[],executions=[];let alarm;
  const context={URL,AbortSignal,console,chrome:{
    extension:{inIncognitoContext:true},
    tabs:{get:async id=>({id,url:'https://apps.dsmpro.ro/special/transaction/index/9'})},
    storage:{session:{get:async()=>state,set:async value=>{state={...state,...value}},remove:async()=>{state={}}}},
    scripting:{executeScript:async args=>{executions.push(args);return [{result:{ok:true,value:identity}}]}},
    alarms:{create:()=>{},clear:async()=>{},onAlarm:{addListener:fn=>{alarm=fn}}},
    runtime:{getURL:()=> 'chrome-extension://synthetic/',onMessage:{addListener:fn=>messages.push(fn)}}},
    fetch:async(url,request)=>{sent.push({url,request});return {ok:true,json:async()=>({worker_id:'worker-id',token:'SCOPED-WORKER-TOKEN'})}}};
  vm.runInNewContext(fs.readFileSync('haynes_mechanic_bridge/background.js','utf8'),context);
  async function message(msg,sender={url:'chrome-extension://synthetic/popup.html'}){
    return new Promise(resolve=>{if(messages[0](msg,sender,resolve)===false)resolve(null)});
  }
  const paired=await message({action:'pair',tabId:9,label:'Test',code:'temporary-code'});assert(paired.ok);
  assert.equal(state.haynesLocal.token,'SCOPED-WORKER-TOKEN');
  assert(!JSON.stringify(executions).includes('SCOPED-WORKER-TOKEN'));
  assert(!JSON.stringify(await message({action:'status'})).includes('SCOPED-WORKER-TOKEN'));
  assert.equal(await message({action:'stop'},{tab:{id:9},url:'https://apps.dsmpro.ro'}),null);
  assert.equal(sent.length,1);assert.equal(sent[0].request.credentials,'omit');
  assert.equal(sent[0].url,'https://albatros-robot-linux-test.onrender.com/api/haynes-local/pair');
});

test('background sends results through preview/details/final flow and stop cannot restore a previous connection',async()=>{
  for(const stopDuringRead of [false,true]){
    let state={haynesLocal:{enabled:true,token:'SCOPED-WORKER-TOKEN',private:true,tabId:9}};
    let listener,release,started;
    const reading=new Promise(resolve=>started=resolve);
    const blocker=new Promise(resolve=>release=resolve);
    const sent=[],executions=[];
    const nativeResult={status:'read',before:identity,after:identity,before_sha256:'a'.repeat(64),after_sha256:'a'.repeat(64),rows:[],details:[]};
    const context={URL,AbortSignal,chrome:{extension:{inIncognitoContext:true},
      tabs:{get:async id=>({id,url:'https://apps.dsmpro.ro/special/transaction/index/9'})},
      storage:{session:{get:async()=>state,set:async value=>{state={...state,...value}},remove:async()=>{state={}}}},
      scripting:{executeScript:async args=>{executions.push(args);if(args.files)return [];
        const action=args.args[0];if(action==='run'){started();if(stopDuringRead)await blocker}
        return [{result:{ok:true,value:action==='inspect'?identity:nativeResult}}]}},
      alarms:{onAlarm:{addListener:()=>{}},clear:async()=>{}},
      runtime:{getURL:()=> 'chrome-extension://synthetic/',onMessage:{addListener:fn=>listener=fn}}},
      fetch:async(url,request)=>{sent.push({url,request});const path=new URL(url).pathname;
        return {ok:true,json:async()=>path.endsWith('/claim')?{job:{...job(),id:'job-id',lease_token:'lease'}}:path.endsWith('/preview')?{work_ids:['10']}:{ok:true}}}};
    vm.runInNewContext(fs.readFileSync('haynes_mechanic_bridge/background.js','utf8'),context);
    const message=msg=>new Promise(resolve=>listener(msg,{url:'chrome-extension://synthetic/popup.html'},resolve));
    const tick=message({action:'read-now'});
    if(stopDuringRead){await reading;await message({action:'stop'});release()}
    await tick;
    assert(!JSON.stringify(executions).includes('SCOPED-WORKER-TOKEN'));
    const endpoints=sent.map(c=>new URL(c.url).pathname.split('/').pop());
    assert.deepEqual(endpoints,stopDuringRead?['heartbeat','claim']:['heartbeat','claim','preview','result']);
    if(stopDuringRead)assert.equal(state.haynesLocal,undefined);
    else {
      assert.equal(state.haynesLocal.enabled,true);
      assert(sent.every(c=>c.request.headers.Authorization==='Bearer SCOPED-WORKER-TOKEN'));
      assert(!sent.some(c=>c.request.body.includes('SCOPED-WORKER-TOKEN')));
      assert.equal(executions.filter(c=>c.args?.[0]==='details').length,1);
    }
  }
});
