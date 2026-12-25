"""Read technical data for any operation present in the identified car's catalogue.

No commercial calculation, supplier basket, messaging or scheduler writes.
Only the two AutoTotal read routes already used by the labour connector are called.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import re
import unicodedata
from urllib.parse import urlparse

from labour_vehicle import read_identity


def text(value):
    value = unicodedata.normalize('NFKD', str(value or '').casefold())
    return ' '.join(re.sub('[^a-z0-9]+', ' ', ''.join(c for c in value if not unicodedata.combining(c))).split())


def catalogue(tree, type_id):
    """Use source hierarchy/IDs, with no whitelist of supported operation names."""
    output = {}
    def walk(nodes, path=(), main=None, sub=None):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            label = str(node.get('text') or '').strip()
            current = (*path, label) if label else path
            group = node.get('mainGroupIdField')
            group = main if group is None else group
            subgroup = node.get('subGroupIdField')
            subgroup = sub if subgroup is None else subgroup
            item, kind = node.get('itemMpIdField'), node.get('korIdField')
            if group is not None and item is not None and kind is not None:
                ref = json.dumps([str(type_id), str(group), str(subgroup) if subgroup is not None else None,
                                  str(kind), str(item)], separators=(',', ':'))
                record = dict(reference=ref, description=label, path=list(current), main_id=group,
                              sub_id=subgroup, kor_id=kind, item_id=item)
                if ref in output and output[ref] != record:
                    raise ValueError('Catalogul conține o identitate de operație ambiguă.')
                output[ref] = record
            children = node.get('children') or []
            if isinstance(children, list):
                walk(children, current, group, subgroup)
    if not isinstance(tree, list):
        raise ValueError('Arbore TecRMI invalid.')
    walk(tree)
    return list(output.values())


def search(operations, query):
    # Search suggests candidates; it never chooses a vehicle/operation variant.
    words = [w[:4] if len(w) > 4 else w for w in text(query).split() if len(w) >= 3
             and w not in {'schimb', 'inlocuire', 'vreau', 'pentru', 'oferta', 'operatie'}]
    return [row for row in operations if all(w in text(' '.join(row['path'])) for w in words)]


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = Decimal(str(value).replace(',', '.'))
        return float(result) if result.is_finite() and result >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def _collection(row, keys):
    for key in keys:
        if key in row and isinstance(row[key], list):
            return dict(status='available', source_field=key, items=row[key])
    return dict(status='not_exposed', source_field=None, items=None)


def operation_details(operation, rows):
    """Retain variants independently; missing lists are not confirmed empty lists.

    Explicit list fields are retained as source data, without invented quantities,
    compatibility assertions or conversion of labour subpositions into instructions.
    """
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('Detalii TecRMI invalide.')
    variants = []
    for row in rows:
        hours = _number(row.get('workTimeField'))
        unit = str(row.get('timeUnitField') or row.get('timeUnit') or 'h')
        hours_valid = hours is not None and hours > 0 and text(unit) in {'h', 'hours', 'ore', 'ora', 'decimalworkhours'}
        variants.append(dict(work_id=row.get('workIdField'),
            description=str(row.get('full_text') or row.get('workTextField') or operation['description']),
            technical_hours=hours if hours_valid else None, source_time=row.get('workTimeField'),
            time_unit=unit, hours_status='available' if hours_valid else 'needs_verification',
            qualifiers=row.get('qualifierCollectionField') or row.get('qualifiers') or row.get('qualColTextField') or None,
            included_operations=_collection(row, ('exclusiveWorkPositionsField','ExclusiveWorkPositions','included_operations')),
            additional_operations=_collection(row, ('optionalExclusivePositionsField','OptionalExclusivePositions','additional_operations')),
            required_parts=_collection(row, ('requiredPartsField','requiredParts','required_parts')),
            consumables=_collection(row, ('consumablesField','consumables')),
            repair_steps=_collection(row, ('repairStepsField','repairSteps','repair_steps'))))
    chosen = variants[0] if len(variants) == 1 else None
    complete = bool(chosen and chosen['hours_status'] == 'available' and
                    all(chosen[key]['status'] == 'available' for key in ('required_parts','consumables','repair_steps')))
    return dict(status='needs_selection' if len(variants) > 1 else 'ready' if complete else 'needs_verification',
                operation=operation, variants=variants,
                technical_hours=chosen['technical_hours'] if chosen else None,
                source='TecRMI / AutoTotal', read_at=datetime.now(timezone.utc).isoformat())


async def read_technical(request_id, identity_file, expected_vin, *, query='', reference=None, operations=None):
    """List/search the whole source catalogue or read one exact source operation."""
    import autototal_request_worker as auto
    identity = read_identity(identity_file, request_id, expected_vin)
    type_id = (identity.get('vehicle') or {}).get('autototal_type_id')
    if not type_id or str(type_id).strip().lower() in {'none', 'null'}:
        raise ValueError('Identificarea exactă a vehiculului nu este confirmată.')
    target = auto._autototal_target()
    if urlparse(target.get('url') or '').hostname != 'www3.eoriginal.ro':
        raise ValueError('Fila AutoTotal nu corespunde furnizorului.')
    async with auto.websockets.connect(target['webSocketDebuggerUrl'], max_size=32_000_000) as ws:
        if operations is None:
            expression = "(async()=>{const post=%s;return JSON.stringify((await post('/car/repair/getRepair',%s)).data?.result?.categs);})()" % (
                auto._post_helper_js(), json.dumps(dict(typeID=str(type_id))))
            raw = await auto._evaluate(ws, 8000, expression, await_promise=True)
            tree = json.loads(raw) if isinstance(raw, str) else raw
            operations = catalogue(tree, type_id)
        elif any(json.loads(row['reference'])[0]!=str(type_id) for row in operations):
            raise ValueError('Catalogul nu corespunde identității acestui vehicul.')
        if reference is None:
            return dict(status='needs_selection', request_id=request_id, source='TecRMI / AutoTotal',
                        operation_count=len(operations), operations=search(operations, query))
        selected = next((row for row in operations if row['reference'] == reference), None)
        if not selected:
            raise ValueError('Operația selectată nu mai există în catalogul acestui vehicul.')
        payload = dict(typeID=str(type_id), cID=selected['main_id'], kID=selected['kor_id'], iID=selected['item_id'])
        expression = "(async()=>{const post=%s;return JSON.stringify((await post('/car/repair/getRepairTime',%s)).data?.result);})()" % (
            auto._post_helper_js(), json.dumps(payload))
        raw = await auto._evaluate(ws, 8001, expression, await_promise=True)
        rows = json.loads(raw) if isinstance(raw, str) else raw
        details=operation_details(selected,rows)
        # Native AutoTotal repairParts(workID) contract, verified in its client:
        # POST car/repair/getProd {typeID, wID}. This reads technical demand,
        # without touching the supplier's commercial basket.
        cache={}
        for variant in details['variants'][:8]:
            wid=variant.get('work_id')
            if wid is None:continue
            ident=str(wid)
            if ident not in cache:
                try:
                    expr="(async()=>{const post=%s;return JSON.stringify((await post('/car/repair/getProd',%s)).data?.result);})()"%(auto._post_helper_js(),json.dumps(dict(typeID=str(type_id),wID=wid)))
                    value=await auto._evaluate(ws,8100+len(cache),expr,await_promise=True)
                    value=json.loads(value) if isinstance(value,str) else value
                    from quote_test_demand import demand
                    cache[ident]=dict(status='source_response_captured',source='/car/repair/getProd',type_id=str(type_id),work_id=wid,native_response=value,parsed=demand(value,type_id,wid))
                except Exception:cache[ident]=dict(status='read_failed',source='/car/repair/getProd',work_id=wid,native_response=None)
            variant['native_parts_demand']=cache[ident]
        return dict(details,request_id=request_id)
