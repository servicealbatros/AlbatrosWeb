"""Read catalogue evidence without changing customer quotes, parts carts or documents."""
import asyncio
from labour_vehicle import matching
from labour_catalogue_probe import load
from browser_resources import browser_operation


@browser_operation
async def audit(row, offer_path, auto_path, identity_file):
    from technician_request_worker_v6_time_parse_fix import _autototal_repair_times, OPERATION_LIBRARY
    from labour_benchmark_cases import GROUPS
    ident=int(row['id']);vin=str(row.get('vin') or '').upper()
    selected=next((path for path in (identity_file,auto_path)
                   if matching(load(path),ident,vin) and (load(path).get('vehicle') or {}).get('autototal_type_id')),None)
    if not selected:
        return dict(request_id=ident,status='needs_vehicle_data',message='Nu există identificare TecDoc confirmată pentru această cerere.')
    operations=[dict(op) for op in OPERATION_LIBRARY if op['id'] in GROUPS]
    result=await asyncio.wait_for(_autototal_repair_times(ident,str(offer_path),operations,
                                 identity_file=selected,expected_vin=vin),timeout=90)
    result=result or {}
    return dict(request_id=ident,status='checked',source='AutoTotal TecRMI',type_id=result.get('type_id'),
                requested_count=len(operations),resolved_count=len(result.get('resolved') or []),
                resolved=[{k:r.get(k) for k in ('id','haynes_operation','technical_hours','autototal_work_id','haynes_score')}
                          for r in result.get('resolved') or []],
                unresolved=[r.get('id') for r in result.get('unresolved') or operations])
