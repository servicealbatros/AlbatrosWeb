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
            for(const m of s.matchAll(/\bvinSearch\s*\([^)]*\)\s*\{/g)){
              if(matches.filter(v=>v.needle==='native_vin_search').length>=3)break;
              matches.push({needle:'native_vin_search',context:s.slice(m.index,m.index+4000)});
            }
            for(const needle of ['getProd','getRepairTime','capacitati-umplere','/car/getArticles','car/getArticles','getSubCategs','getArticles','WorkCalc','PartsForWorks','necesarPiese[','allLub','exclusiveWorkPositionsField','get-lcar-categ','get-lcar-groups','get-lcar-details','getModels','getTypes','td.types','rangeIdField','typeIdField','manufacturers','Power','horsepower','car_horsepower']){
              let i=s.indexOf(needle),count=0;
              while(i>=0&&count++<4){matches.push({needle,context:s.slice(Math.max(0,i-350),i+650)});i=s.indexOf(needle,i+needle.length);}
            }
            out.push({path:u.pathname,matches});
          }return JSON.stringify(out);
        })()'''
        result=await auto._evaluate(ws,9800,script.replace('__SOURCE__',json.dumps(source_url)),True)
        value=json.loads(result) if isinstance(result,str) else result
        return json.loads(re.sub(r'\b[A-HJ-NPR-Z0-9]{17}\b','[VIN protejat]',json.dumps(value)))

async def probe(type_id,work_ids,*,parts_policy='mixed'):
    import autototal_request_worker as auto
    target=auto._autototal_target();out=[]
    async with auto.websockets.connect(target['webSocketDebuggerUrl'],max_size=32_000_000) as ws:
        for i,wid in enumerate(work_ids[:3]):
            expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/repair/getProd',%s)).data?.result);})()"%(auto._post_helper_js(),json.dumps(dict(typeID=str(type_id),wID=wid)))
            raw=await auto._evaluate(ws,9900+i,expr,True)
            out.append(dict(work_id=wid,result=json.loads(raw) if isinstance(raw,str) else raw))
        expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/capacitati-umplere',%s)).data?.result);})()"%(auto._post_helper_js(),json.dumps(dict(typeID=str(type_id))))
        raw=await auto._evaluate(ws,9950,expr,True)
        fluids=json.loads(raw) if isinstance(raw,str) else raw
        categories=await auto._standard_categories(ws,str(type_id),9960)
        wanted={int(r['genArtNoField']) for part in out for r in part.get('result') or [] if isinstance(r,dict) and str(r.get('genArtNoField') or '').isdigit()}
        leaves=[]
        def walk(nodes,path=()):
            for row in nodes if isinstance(nodes,list) else []:
                if not isinstance(row,dict):continue
                label=str(row.get('t') or '');current=(*path,label)
                if row.get('i') and not row.get('c') and re.search(r'distrib|garnitur|filtr|surub|ulei|tension|chiulas|etan',label,re.I):leaves.append((str(row['i']),label,current))
                walk(row.get('c'),current)
        walk(categories.get('categs') or [])
        labels={};reads=[]
        for i,(ident,label,path) in enumerate(leaves[:12]):
            expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/getSubCategs',%s)).data?.result||{});})()"%(auto._post_helper_js(),json.dumps(dict(typeID=str(type_id),categ=ident)))
            raw=await auto._evaluate(ws,9970+i,expr,True);value=json.loads(raw) if isinstance(raw,str) else raw
            found={int(k):v[:200] for k,v in value.items() if str(k).isdigit() and int(k) in wanted and isinstance(v,str)} if isinstance(value,dict) else {}
            labels.update(found);reads.append(dict(category_id=ident,label=label,matched_generic_ids=sorted(found)))
            if wanted and wanted<=set(labels):break
        samples=[]
        chosen=auto._find_category(categories.get('categs') or [],'placute frana') if parts_policy!='oe_only' else None
        if chosen:
            expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/getSubCategs',%s)).data?.result);})()"%(auto._post_helper_js(),json.dumps(dict(typeID=str(type_id),categ=chosen[1])))
            raw=await auto._evaluate(ws,9961,expr,True);groups=json.loads(raw) if isinstance(raw,str) else raw
            gid=auto._catalogue_choice(list((groups or {}).items()),'placute frana')
            if gid:
                expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/getArticles',%s)).data?.result);})()"%(auto._post_helper_js(),json.dumps(dict(typeID=str(type_id),categ=chosen[1],gID=gid,ref='car-standard')))
                raw=await auto._evaluate(ws,9962,expr,True);data=json.loads(raw) if isinstance(raw,str) else raw
                values=(data or {}).get('articles') or {}
                for row in list(values.values())[:3] if isinstance(values,dict) else []:
                    samples.append({k:row.get(k) for k in ('anr','brand','articleName','genericName')})
        return dict(type_id=str(type_id),parts=out,fluids=fluids,standard_categories=categories,native_article_samples=samples,
                    parts_policy=parts_policy,generic_category_labels=labels,generic_label_reads=reads,
                    remaining_unlabeled_generic_ids=sorted(wanted-set(labels)),complete_repair_bom=False)
