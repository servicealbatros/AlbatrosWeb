"""Combine catalogue operations only when the complete requested scope is supported."""
import math
import re


def explicit_inclusions(rows):
    from automotive_vocabulary import normalize_technical_text as vocabulary_normalize
    # Only an explicitly combined catalogue row proves inclusion.
    result=[dict(r) for r in rows]
    belt=next((r for r in result if r.get('id')=='timing_belt'),None)
    text=vocabulary_normalize(str((belt or {}).get('haynes_operation') or ''))
    if belt and 'curea' in text and 'distribut' in text and re.search(r'\b(?:si|cu|inclus\w*)\s+pompa.{0,25}(?:racire|apa)',text):
        for row in result:
            if row.get('id')=='water_pump':row.update(technical_hours=0,included_in='timing_belt')
    return result


def hours(value):
    try:
        value=float(str(value).replace(',','.'))
        return value if math.isfinite(value) and value>=0 else None
    except (ValueError,TypeError):return None


def structured(haynes,tecrmi):
    sources=[haynes,tecrmi]
    if any(s.get('status') in {'running','queued','standby'} for s in sources):return None
    wanted={r['id']:r for s in sources for r in s.get('detected_operations') or [] if isinstance(r,dict) and r.get('id')}
    if not wanted:return None
    selected={};observations={}
    for source in sources:
        if source.get('status') not in {'ready','needs_verification','partial'}:continue
        for row in source.get('resolved_operations') or []:
            ident=row.get('id');value=hours(row.get('technical_hours'))
            if ident not in wanted or value is None:continue
            if value==0 and row.get('included_in') not in wanted:continue
            observations.setdefault(ident,[]).append(value)
            if ident not in selected or value>selected[ident]['technical_hours']:
                selected[ident]={**row,'technical_hours':value,'selected_time_source':row.get('selected_time_source') or source.get('source') or 'Catalog'}
    selected={r['id']:r for r in explicit_inclusions(list(selected.values()))}
    # Included operations need an actual positive parent in this result.
    for ident,row in list(selected.items()):
        if row['technical_hours']==0 and (row.get('included_in') not in selected or selected[row['included_in']]['technical_hours']<=0):
            del selected[ident]
    missing=[r for ident,r in wanted.items() if ident not in selected]
    from technician_request_worker_v6_time_parse_fix import _deduplicate_overlapping_operations
    resolved=[selected[i] for i in wanted if i in selected]
    billable=_deduplicate_overlapping_operations(resolved)
    total=round(sum(r['technical_hours'] for r in billable),2)
    names={r['selected_time_source'] for r in resolved}
    source=next(iter(names)) if len(names)==1 else 'HaynesPro + AutoTotal TecRMI — maxim valid pe operație'
    complete=not missing and total>0
    revision=bool(set(wanted)&{'engine_oil','oil_filter','air_filter','cabin_filter','fuel_filter'})
    expected=round(total+.4,1)
    discrepancies=[dict(operation_id=i,minimum=min(v),maximum=max(v)) for i,v in observations.items()
                   if min(v)>0 and max(v)>=min(v)*3 and max(v)-min(v)>=1]
    return dict(status='ready' if complete else 'needs_verification',source=source,
                message='Toate operațiile au timp confirmat; verifică valorile înainte de ofertare.' if complete else 'Lipsesc timpi pentru o parte din lucrările solicitate.',
                detected_operations=list(wanted.values()),resolved_operations=resolved,unresolved_operations=missing,
                technical_hours=total,albatros_expected_hours=expected,labour_price_ron=round(expected*200,2),
                hourly_rate_ron=200.0,booking_hours=round(expected+(.5 if revision else 1),1),
                summed_operations=[r['id'] for r in billable],
                operation=' + '.join(str(r.get('haynes_operation') or r.get('canonical') or r['id']) for r in resolved),
                haynes_result=haynes,tecrmi_result=tecrmi,comparison_discrepancies=discrepancies,
                time_comparison=dict(status='merged_per_operation' if complete else 'incomplete',selected_source=source,selected_hours=total,
                    operation_sources={r['id']:r['selected_time_source'] for r in resolved}),
                **{k:tecrmi.get(k) or haynes.get(k) or ([] if k.endswith('options') else 0 if k.endswith('liters') else '')
                   for k in ('engine_oil_liters','engine_oil_specification','engine_oil_options')})
