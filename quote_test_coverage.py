"""Read-only, per-document diagnostics; code availability is not accuracy."""
from decimal import Decimal
from technical_benchmark import key, number, unit
from quote_test_quality import explicit_oe


def coverage(data, result, run=None):
    result=result or {};run=run or {}
    source=result.get('source_evidence') or {}
    independent=bool(result.get('vin')==data.get('vin') and result.get('history_reuse') is False
        and source.get('provider')=='TecRMI via AutoTotal' and source.get('captured_at')
        and run.get('state') in {'finished','error'} and not run.get('stale')
        and result.get('stage')!='source_unavailable' and not result.get('skipped_provider_reads'))
    frozen=result.get('frozen_prediction') if result.get('validation_kind') else result
    frozen=frozen or {};oe=data.get('parts_policy')=='oe_only'
    original_source=frozen.get('source_evidence') or ({} if result.get('validation_kind') else source)
    def identity(row):
        brand=row.get('manufacturer',row.get('brand'))
        code=key(row.get('code',row.get('part_code',row.get('oe_code'))))
        if oe:return (code,'OE') if explicit_oe(dict(row,code=code,manufacturer=brand)) else None
        return (code,key(brand)) if code and key(brand) else None
    candidates={}
    if independent:
        for row in [*(frozen.get('parts') or []),*(frozen.get('proposed_parts') or []),
                    *(result.get('part_candidates') or []),*(result.get('identified_oe_candidates') or [])]:
            ident=identity(row)
            if ident:candidates.setdefault(ident,[]).append(row)
    confirmed={}
    # Human-selected variants never inflate the original robot's result.
    if independent and source.get('vehicle_identity_verified') and original_source.get('parts_reference'):
        for row in frozen.get('parts') or []:
            ident=identity(row);um=unit(row.get('unit'));qty=number(row.get('quantity'))
            if ident and um and qty is not None:
                ident=(*ident,um);confirmed[ident]=confirmed.get(ident,Decimal(0))+qty
    reports={}
    for stage in ('advisor','invoice'):
        doc=(data.get('references') or {}).get(stage) or {}
        reference=bool(doc.get('verified') and doc.get('source') and doc.get('id') and isinstance(doc.get('parts'),list))
        grouped={};excluded=0
        for index,row in enumerate(doc.get('parts') or []):
            if oe and not explicit_oe(row):excluded+=1;continue
            ident=identity(row);um=unit(row.get('unit'));qty=number(row.get('quantity'))
            group=(*ident,um) if ident and um else ('unusable',index)
            item=grouped.setdefault(group,dict(code=row.get('code') or '',manufacturer=row.get('manufacturer') or '',
                name=row.get('name') or '',unit=row.get('unit') or '',quantity=None,
                status='not_tested',_ident=ident,_um=um,_qty=Decimal(0),_valid=True))
            if qty is None:item['_valid']=False
            else:item['_qty']+=qty
        items=[]
        for item in grouped.values():
            ident=item.pop('_ident');um=item.pop('_um');qty=item.pop('_qty');valid=item.pop('_valid')
            item['quantity']=str(qty) if valid else None
            amounts={(number(p.get('quantity')),unit(p.get('unit'))) for p in candidates.get(ident,[])
                     if p.get('quantity_confirmed') and p.get('unit_confirmed') and number(p.get('quantity')) is not None and unit(p.get('unit'))}
            item['native_quantity']=str(next(iter(amounts))[0]) if len(amounts)==1 else None
            item['native_unit']=next(iter(amounts))[1] if len(amounts)==1 else None
            item['quantity_matches_reference']=bool(len(amounts)==1 and valid and um and (qty,um) in amounts)
            if independent and reference:
                item['status']='reference_unusable' if not ident else 'missing'
                if ident in candidates:item['status']='found_unverified'
                if ident and um and valid and confirmed.get((*ident,um))==qty:item['status']='confirmed'
            items.append(item)
        total=len(items);available=reference and independent
        found=sum(p['status'] in {'confirmed','found_unverified'} for p in items)
        complete=sum(p['status']=='confirmed' for p in items)
        robot_hours=number(frozen.get('technical_hours')) if independent and original_source.get('hours_reference') else None
        from quote_test_lab import total_hours
        reference_hours=number(total_hours(doc.get('labors'))) if reference else None
        common_scope=bool(available and frozen.get('scope_confirmed') and doc.get('scope_confirmed')
                          and source.get('vehicle_identity_verified'))
        reports[stage]=dict(available=available,reference_available=reference,total=total,excluded=excluded,
            found=found if available else None,confirmed=complete if available else None,
            quantity_read=sum(p['native_quantity'] is not None for p in items) if available else None,
            quantity_matches=sum(p['quantity_matches_reference'] for p in items) if available else None,
            found_percent=round(100*found/total,1) if available and total else None,
            confirmed_percent=round(100*complete/total,1) if available and total else None,
            missing=sum(p['status']=='missing' for p in items) if available else None,parts=items,
            labour=dict(robot_hours=str(robot_hours) if robot_hours is not None else None,
                        reference_hours=str(reference_hours) if reference_hours is not None else None,
                        scope_confirmed=common_scope,
                        normed_operations=(result.get('labour_calculation') or {}).get('available_source_operation_count',0) if independent else 0,
                        requested_operations=len(result.get('operation_plan') or []) if independent else 0,
                        native_partition_subtotal=(result.get('labour_calculation') or {}).get('native_partition_subtotal') if independent else None,
                        delta=str(robot_hours-reference_hours) if common_scope and robot_hours is not None and reference_hours is not None else None))
    return dict(references=reports,candidate_codes=len(candidates),
        state='partial' if independent and (result.get('status')=='error' or result.get('stage')!='completed') else 'available' if independent else 'unavailable',
        basis='original_independent_prediction',parts_policy='oe_only' if oe else 'mixed',
        note='Cod găsit ≠ aplicabilitate, cantitate și unitate confirmate. Codurile alternative necesită verificare.')
