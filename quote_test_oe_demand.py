"""Translate confirmed native work demands into scoped OE diagram requests.

Generic article numbers are taxonomy IDs, never OEM numbers. Labels come from
the same vehicle's native metadata; neither references nor commercial articles
are inputs. Criteria and quantities that are not established stay unresolved.
"""
import asyncio,json,re,time
from tecrmi_technical_catalogue import text


def confirmed_categories(manifest):
    out=[];seen=set()
    for work in manifest or []:
        if work.get('variant_confirmed') is not True:continue
        for row in work.get('categories') or []:
            if row.get('source')!='/car/repair/getProd':continue
            ident=str(row.get('generic_article_id') or '')
            if not ident.isdigit():continue
            key=(work.get('operation_reference'),str(work.get('work_id')),ident,
                 str(row.get('criterion_id')),str(row.get('criterion_value')))
            if key in seen:continue
            seen.add(key)
            out.append(dict(row,operation_reference=work.get('operation_reference'),intent=work.get('intent'),
                variant_confirmed=True))
    return out


def metadata_leaves(tree,demands):
    """Prioritise operation systems, then scan mechanical taxonomy metadata.

    The former probe stopped at 12 alphabetically encountered leaves, often
    before the engine/filter categories. No article or price endpoint is used.
    """
    intents={r.get('intent') or '' for r in demands};rows=[]
    systems=[]
    if any('transmission' in i or 'gearbox' in i for i in intents):systems+=['cutie de viteze']
    if any('timing' in i for i in intents):systems+=['control distributie','curea distributie']
    if any('filter' in i for i in intents):systems+=['filtre']
    if 'engine_oil' in intents:systems+=['ungere','baie ulei']
    if any('cool' in i or i in {'thermostat','water_pump'} for i in intents):systems+=['racire']
    if any('brake' in i for i in intents):systems+=['franare']
    def walk(nodes,path=()):
        for node in nodes if isinstance(nodes,list) else []:
            if not isinstance(node,dict):continue
            current=(*path,str(node.get('t') or ''));p=text(' / '.join(current));children=node.get('c')
            if children:walk(children,current)
            elif (node.get('i') and re.search(r'motor|filtr|cutie|antrenare punte|franare|suspensie|distribut|ambreiaj|racire',p)
                    and re.search(r'garnitur|simering|etans|surub.*(?:gol|ulei)|filtr|uzur|placut|capac',text(current[-1]))):
                rows.append(dict(category_id=str(node['i']),label=current[-1],path=' / '.join(current),
                    priority=next((i for i,s in enumerate(systems) if s in p),len(systems))))
    walk(tree.get('categs') or [])
    unique={r['category_id']:r for r in rows}
    return sorted(unique.values(),key=lambda r:(r['priority'],r['path'],r['category_id']))


async def resolve_labels(auto,ws,type_id,manifest,call_id=9200,max_reads=32,budget=20):
    demands=confirmed_categories(manifest)
    wanted={r['generic_article_id'] for r in demands}
    if not wanted:return {},dict(status='no_confirmed_operation_demands',reads=[],remaining_generic_ids=[])
    tree=await auto._standard_categories(ws,str(type_id),call_id)
    leaves=metadata_leaves(tree,demands);labels={};reads=[];started=time.monotonic()
    # One paced metadata read at a time; no broad scan of unrelated systems.
    # Each
    # HTTP read has its own deadline; one failed label cannot erase the rest.
    selected=leaves[:max_reads]
    for offset in range(0,len(selected)):
        if wanted<=set(labels) or time.monotonic()-started>=budget:break
        if offset:await asyncio.sleep(.25)
        category=selected[offset]['category_id']
        expression="""(async()=>{const post=%s;const r=await post('/car/getSubCategs',%s,{timeout:5000});
          return JSON.stringify(r.data?.result||{});})()"""%(auto._post_helper_js(),json.dumps(dict(typeID=str(type_id),categ=category)))
        try:
            raw=await auto._evaluate(ws,call_id+offset+1,expression,True)
            parsed=json.loads(raw) if isinstance(raw,str) else raw
            values=[dict(category_id=category,result=parsed)]
        except Exception as exc:
            from quote_test_worker import failure_category
            category_error='browser_read_timeout' if isinstance(exc,TimeoutError) else failure_category(str(exc))
            values=[dict(category_id=category,error='metadata_read_failed',failure_category=category_error,
                         exception_type=type(exc).__name__)]
        for row in values if isinstance(values,list) else []:
            result=row.get('result') or {};found={}
            if isinstance(result,dict):
                found={int(k):v[:200] for k,v in result.items() if str(k).isdigit() and int(k) in wanted and isinstance(v,str) and v.strip()}
            for ident,label in found.items():
                if ident in labels and text(labels[ident])!=text(label):
                    # Preserve conflicting source labels for review, not a
                    # last-response-wins component selection.
                    labels[ident]=None
                elif ident not in labels:labels[ident]=label
            reads.append(dict(category_id=row.get('category_id'),matched_generic_ids=sorted(found),error=row.get('error'),
                **{k:row[k] for k in ('failure_category','exception_type') if row.get(k)}))
        if any(row.get('failure_category') in {'authentication_required','read_forbidden_or_throttled',
                'read_throttled','provider_access_blocked','provider_maintenance'} for row in values):break
    missing=sorted(i for i in wanted if not labels.get(i))
    return labels,dict(status='resolved' if not missing else 'partial',reads=reads,remaining_generic_ids=missing,
        resolved_generic_labels=labels,available_category_count=len(leaves),read_limit=max_reads,complete_repair_bom=False)


# These are component semantics, not manufacturer part numbers. Native labels
# must match narrowly, then the native VIN/OE diagram must positively match.
ASSOCIATED_RULES=[
 (r'(?:inel.*etans|garnitur).*(?:surub|buson).*(?:dren|gol|ulei)',
  r'surub.*golire|garnitura baie ulei',r'motor.*(?:ungere|baie ulei)',
  ('sealing ring','seal ring','gasket ring','inel etansare','inel de etansare'),()),
 (r'garnitur.*baie.*ulei',r'garnitura baie ulei',None,
  ('oil pan gasket','oil sump gasket','gasket oil pan','garnitura baie ulei','profile-gasket'),('filter','filtru')),
 (r'(?:garnitur|inel.*etans).*(?:filtru.*ulei|carcasa.*filtru)',r'filtru ulei|garnitur.*filtru',r'motor',
  ('oil filter gasket','oil filter seal','garnitura filtru ulei','profile-gasket','set of gaskets'),('oil pan','baie ulei')),
 (r'senzor.*uzur.*placut|contact.*uzur.*placut',r'placut|senzor.*uzur',r'fran',
  ('brake pad wear sensor','sensor, brake pad wear','contact uzura','senzor uzura'),()),
 (r'garnitur.*capac.*(?:supap|culbut|chiulas)',r'garnitura.*capac|capac.*garnitura',r'motor',
  ('cylinder head cover gasket','gasket set cylinder head cover','gasket cylinder head cover','valve cover gasket','garnitura capac','profile-gasket'),('oil pan','baie ulei')),
]


def associated_plan(manifest,labels,plan):
    existing={text(p['requested_item']) for p in plan};out=[];unresolved=[]
    for demand in confirmed_categories(manifest):
        label=labels.get(demand['generic_article_id'])
        if not label:continue
        # A nonzero criterion is not a universally required part. Do not ignore
        # equipment/quantity qualifiers to improve benchmark coverage.
        if str(demand.get('criterion_id') or '0')!='0' or str(demand.get('criterion_value') or '').strip():
            unresolved.append(dict(generic_article_id=demand['generic_article_id'],reason='source_criterion_unconfirmed'));continue
        matches=[rule for rule in ASSOCIATED_RULES if re.search(rule[0],text(label))]
        if len(matches)!=1:continue
        name=label
        if (demand.get('intent') or '').startswith('brake_pads_'):
            name+=' — '+('spate' if demand['intent'].endswith('_rear') else 'față')
        if text(name) in existing:continue
        _,category,context,terms,exclude=matches[0]
        existing.add(text(name))
        # Oil sump sealing is compartment specific, even with identical labels.
        if re.search(r'baie.*ulei',text(label)):
            context=r'cutie.*viteze' if 'transmission' in demand['intent'] else r'motor.*(?:ungere|baie ulei)'
        out.append(dict(requested_item=name,identification_only=True,component_only=True,
            source_component_demand=dict(demand,native_label=label),
            oe_rule=dict(category_pattern=category,context_pattern=context,terms=terms,exclude=exclude)))
    return out,unresolved
