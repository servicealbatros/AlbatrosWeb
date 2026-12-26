"""Source norms, neutral qualifiers and explicit overlapping subpositions."""
from decimal import Decimal
import re
from tecrmi_technical_catalogue import text

def neutral_qualifier(value):
    if value in (None,'',[],{}):return True
    return isinstance(value,str) and text(value) in {'standard','standard operation'}

def select_variant(variants,vehicle=None):
    """Standard is a source default label, not unverified vehicle equipment."""
    vehicle=vehicle or {}
    box=text(vehicle.get('gearbox'))
    automatic=bool(re.search(r'\bautomatic\w*\b|\bautomata\b|\bdsg\b|\bdct\b|\bmps6\b',box))
    manual=bool(re.search(r'\bmanual\w*\b|\bmmt6\b',box))
    if automatic!=manual:
        wanted='automata' if automatic else 'manuala'
        matched=[v for v in variants if isinstance(v.get('qualifiers'),str) and text(v['qualifiers']) in {
            'cu cutie de viteze '+wanted,'cu cutie viteze '+wanted,
            'with automatic transmission' if automatic else 'with manual transmission'}]
        if len(matched)==1:return matched[0],None
        # Standard is the source's base variant, not an automatic choice.
        # It can be selected for a confirmed manual gearbox only when every
        # other variant is explicitly for automatic transmission.
        base=[v for v in variants if neutral_qualifier(v.get('qualifiers'))]
        others=[v for v in variants if v not in base]
        automatic_labels={'cu cutie de viteze automata','cu cutie viteze automata','with automatic transmission'}
        if manual and len(base)==1 and others and all(text(v.get('qualifiers')) in automatic_labels for v in others):
            return base[0],None
    if len(variants)==1 and neutral_qualifier(variants[0].get('qualifiers')):
        return variants[0],None
    return None,'work_variant_not_selected' if len(variants)!=1 else 'source_qualifiers_require_confirmation'

def partition(variant):
    """Only use native exclusive subpositions when they reconcile to the total."""
    included=variant.get('included_operations') or {}
    if included.get('status')!='available' or not included.get('items'):return None
    result={}
    for row in included['items']:
        wid=str(row.get('workIdField') or '')
        value=row.get('workTimeField')
        if not wid or value is None or row.get('isOnlyForReferenceField') or row.get('isCompositeTimeField'):return None
        try:hours=Decimal(str(value).replace(',','.'))
        except Exception:return None
        if not hours.is_finite() or hours<0:return None
        if wid in result and result[wid]!=hours:return None
        result[wid]=hours
    total=Decimal(str(variant['technical_hours']))
    return result if abs(sum(result.values())-total)<=Decimal('0.001') else None

def calculate(plan,details,*,vehicle=None):
    by_ref={d['operation']['reference']:d for d in details if d.get('operation')}
    rows=[];blockers=[];seen={};duplicates=[]
    for op in plan:
        ref=op.get('reference')
        if op.get('status')!='selected' or not ref:
            blockers.append(dict(intent=op['intent'],reason='operation_not_selected'));continue
        detail=by_ref.get(ref) or {};variants=detail.get('variants') or []
        v,reason=select_variant(variants,vehicle)
        if v is None:
            blockers.append(dict(intent=op['intent'],reason=reason));continue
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
            selected_qualifiers=v.get('qualifiers'),
            included=v.get('included_operations'),additional=v.get('additional_operations'),source_partition=partition(v)))
    combined=None;components={};removed=[]
    if len(rows)>1 and all(r['source_partition'] is not None for r in rows):
        valid=True
        for row in rows:
            for wid,hours in row['source_partition'].items():
                if wid in components:
                    if components[wid]!=hours:valid=False
                    else:removed.append(wid)
                components[wid]=hours
        if valid:combined=float(sum(components.values()))
    if len(rows)>1 and combined is None:blockers.append(dict(intent='compound_calculation',reason='native_combined_time_required'))
    for row in rows:
        if row['source_partition'] is not None:row['source_partition']={k:float(v) for k,v in row['source_partition'].items()}
    ready=bool(rows) and not blockers
    total=rows[0]['technical_hours'] if len(rows)==1 else combined
    partial={};partial_valid=True;partial_refs=[]
    for row in rows:
        if row['source_partition'] is None:continue
        partial_refs.append(row['reference'])
        for wid,h in row['source_partition'].items():
            value=Decimal(str(h))
            if wid in partial and partial[wid]!=value:partial_valid=False
            partial[wid]=value
    return dict(status=('single_source_operation' if len(rows)==1 else 'native_subposition_union') if ready else 'requires_source_calculation',
        technical_hours=total if ready else None,time_unit='h',
        selected_source_works=rows,duplicate_works_omitted=duplicates,blockers=blockers,
        available_source_operation_count=len(rows),duplicate_subpositions_omitted=sorted(set(removed)),
        native_partition_subtotal=float(sum(partial.values())) if partial and partial_valid else None,
        subtotal_operation_references=partial_refs if partial_valid else [],
        subtotal_is_full_quote=ready and len(partial_refs)==len(rows),
        arithmetic_sum_used=False,compound_calculation_source='TecRMI exclusiveWorkPositionsField, reconciled by workIdField' if combined is not None else None)
