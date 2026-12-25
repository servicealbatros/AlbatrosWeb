"""Bounded read of the native provider's public client contract. No navigation."""
import json,re

async def inspect(source_url=None):
    import autototal_request_worker as auto
    target=auto._autototal_target()
    async with auto.websockets.connect(target['webSocketDebuggerUrl'],max_size=32_000_000) as ws:
        script=r'''(async()=>{
          let doc=document;
          if(__SOURCE__){const r=await fetch(__SOURCE__,{credentials:'same-origin',signal:AbortSignal.timeout(15000)});if(r.ok&&!r.url.includes('/login'))doc=new DOMParser().parseFromString(await r.text(),'text/html');}
          const urls=[...new Set([...doc.scripts].filter(s=>s.src).map(s=>new URL(s.getAttribute('src'),location.href).href).concat(performance.getEntriesByType('resource').map(e=>e.name)))].map(s=>new URL(s,location.href)).filter(u=>u.origin===location.origin&&/\.js$/.test(u.pathname)&&!/\/dist\//.test(u.pathname));
          const out=[];
          const inline=[...doc.scripts].filter(s=>!s.src).map(s=>s.textContent||'').join('\n');
          urls.push({pathname:'inline-native-template',inline});
          for(const u of urls.slice(0,35)){
            let s=u.inline;
            if(s===undefined){const r=await fetch(u.href,{credentials:'same-origin',signal:AbortSignal.timeout(15000)});if(!r.ok)continue;s=await r.text();}if(s.length>12000000)continue;
            const matches=[];
            for(const needle of ['getProd','getRepairTime','capacitati-umplere','getArticles','WorkCalc','PartsForWorks']){
              let i=s.indexOf(needle),count=0;
              while(i>=0&&count++<4){matches.push({needle,context:s.slice(Math.max(0,i-350),i+650)});i=s.indexOf(needle,i+needle.length);}
            }
            out.push({path:u.pathname,matches});
          }return JSON.stringify(out);
        })()'''
        result=await auto._evaluate(ws,9800,script.replace('__SOURCE__',json.dumps(source_url)),True)
        value=json.loads(result) if isinstance(result,str) else result
        return json.loads(re.sub(r'\b[A-HJ-NPR-Z0-9]{17}\b','[VIN protejat]',json.dumps(value)))
