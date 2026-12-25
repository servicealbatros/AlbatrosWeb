"""Conservative labour calculation: source variants and overlaps are explicit."""
def calculate(plan,details):
    by_ref={d['operation']['reference']:d for d in details if d.get('operation')}
    rows=[];blockers=[];seen={};duplicates=[]
    for op in plan:
        ref=op.get('reference')
        if op.get('status')!='selected' or not ref:
            blockers.append(dict(intent=op['intent'],reason='operation_not_selected'));continue
        detail=by_ref.get(ref) or {};variants=detail.get('variants') or []
        if len(variants)!=1:
            blockers.append(dict(intent=op['intent'],reason='work_variant_not_selected'));continue
        v=variants[0]
        if v.get('qualifiers'):
            blockers.append(dict(intent=op['intent'],reason='source_qualifiers_require_confirmation'));continue
        if v.get('technical_hours') is None or v.get('hours_status')!='available':
            blockers.append(dict(intent=op['intent'],reason='source_time_or_unit_missing'));continue
        ident=str(v.get('work_id') or '')
        if not ident:
            blockers.append(dict(intent=op['intent'],reason='source_work_id_missing'));continue
        if ident in seen:
            duplicates.append(dict(work_id=ident,reference=ref))
            if seen[ident]!=v['technical_hours']:blockers.append(dict(intent=op['intent'],reason='conflicting_duplicate_work_time'))
            continue
        seen[ident]=v['technical_hours']
        rows.append(dict(work_id=ident,reference=ref,technical_hours=v['technical_hours'],
            included=v.get('included_operations'),additional=v.get('additional_operations')))
    if len(rows)>1:blockers.append(dict(intent='compound_calculation',reason='native_combined_time_required'))
    ready=len(rows)==1 and not blockers
    return dict(status='single_source_operation' if ready else 'requires_source_calculation',
        technical_hours=rows[0]['technical_hours'] if ready else None,time_unit='h',
        selected_source_works=rows,duplicate_works_omitted=duplicates,blockers=blockers,
        arithmetic_sum_used=False,compound_calculation_source=None)
