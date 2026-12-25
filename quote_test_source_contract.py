"""Bounded read of the native provider's public client contract. No navigation."""
import json

async def inspect():
    import autototal_request_worker as auto
    target=auto._autototal_target()
    async with auto.websockets.connect(target['webSocketDebuggerUrl'],max_size=32_000_000) as ws:
        script=r'''(async()=>{
          const urls=[...new Set([...document.scripts].filter(s=>s.src).map(s=>s.src).concat(performance.getEntriesByType('resource').map(e=>e.name)))].map(s=>new URL(s,location.href)).filter(u=>u.origin===location.origin&&/\.js$/.test(u.pathname)&&/site|repair/i.test(u.pathname));
          const out=[];
          for(const u of urls.slice(0,35)){
            if(!/site|app|repair|main/i.test(u.pathname))continue;
            const r=await fetch(u.href,{credentials:'same-origin',signal:AbortSignal.timeout(15000)});if(!r.ok)continue;
            const s=await r.text();if(s.length>12000000)continue;
            const matches=[];
            for(const needle of ['getProd','getRepairTime','capacitati-umplere','getArticles','WorkCalc','PartsForWorks']){
              let i=s.indexOf(needle),count=0;
              while(i>=0&&count++<4){matches.push({needle,context:s.slice(Math.max(0,i-350),i+650)});i=s.indexOf(needle,i+needle.length);}
            }
            out.push({path:u.pathname,matches});
          }return JSON.stringify(out);
        })()'''
        result=await auto._evaluate(ws,9800,script,True)
        return json.loads(result) if isinstance(result,str) else result
