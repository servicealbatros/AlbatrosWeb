"""TecRMI work-to-generic-article links are categories, never orderable SKUs."""
def demand(value,type_id,work_id):
    if not isinstance(value,list):return dict(status='not_exposed',categories=[],complete_repair_bom=False)
    rows=[];seen=set()
    for r in value:
        if not isinstance(r,dict) or not str(r.get('genArtNoField') or '').isdigit():continue
        row=dict(item_id=r.get('itemMpIdField'),generic_article_id=int(r['genArtNoField']),
            criterion_id=r.get('genCritNoField'),criterion_value=r.get('genCritValueField'),
            type_id=str(type_id),work_id=work_id,source='/car/repair/getProd',
            orderable_part_number=None,required_quantity=None,unit=None)
        ident=tuple(str(row.get(k)) for k in ('item_id','generic_article_id','criterion_id','criterion_value'))
        if ident not in seen:seen.add(ident);rows.append(row)
    return dict(status='generic_categories_available' if rows else 'explicit_empty' if not value else 'unknown_contract',
        categories=rows,complete_repair_bom=False,source='/car/repair/getProd',
        limitations=['No OEM/article SKU in this contract','No confirmed repair quantity or UOM','Complete fastener, gasket and consumable list not proven'])

def manifest(plan,details,*,vehicle=None):
    from quote_test_labour import select_variant
    by_ref={d['operation']['reference']:d for d in details if d.get('operation')};out=[]
    for op in plan:
        d=by_ref.get(op.get('reference')) or {};variants=d.get('variants') or []
        selected,_=select_variant(variants,vehicle)
        for v in variants:
            value=v.get('native_parts_demand') or {};parsed=value.get('parsed') or {}
            out.append(dict(intent=op['intent'],operation_reference=op.get('reference'),work_id=v.get('work_id'),
                variant_confirmed=op.get('status')=='selected' and selected is v,
                status=parsed.get('status') or value.get('status') or 'not_exposed',
                categories=parsed.get('categories') or [],complete_repair_bom=False))
    return out
