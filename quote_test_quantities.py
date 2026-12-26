"""Explicit OEM diagram amounts, never assumed repair/basket quantities."""
import re
from decimal import Decimal
from technical_benchmark import unit


def native_amount(value):
    if not isinstance(value,str):return None
    match=re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*(pieces?|pcs?|buc\.?|set|kit|lit(?:er|re)s?|litri|l|ml|kg|g)\s*',value,re.I)
    if not match:return None
    quantity=Decimal(match[1].replace(',','.'));label=match[2].casefold()
    label={'pieces':'piece','liter':'l','liters':'l','litres':'l','litre':'l'}.get(label,label)
    um=unit(label)
    if quantity<=0 or um is None:return None
    return dict(quantity=str(quantity),unit=um,quantity_confirmed=True,unit_confirmed=True,
        quantity_scope='native_catalogue_assembly',quantity_source='VIN/OE diagram amount',source_quantity_raw=value)


def confirmed_parts(candidates,*,vehicle_verified=False):
    """Promote only a unique applicable option; leave every alternative visible."""
    groups={}
    for row in candidates:
        group=(row.get('requested_item') or row.get('name'),row.get('position'),row.get('side'))
        groups.setdefault(group,[]).append(row)
    selected=[];blockers=[]
    for group,rows in groups.items():
        applicable=[p for p in rows if p.get('vin_exact_oe_cross_reference') is True
                    and p.get('native_applicability')=='FULLY' and not p.get('native_filter_pending')]
        signatures={(p.get('part_code'),p.get('quantity'),p.get('unit')) for p in applicable}
        if not vehicle_verified:reason='vehicle_identity_unconfirmed'
        elif not applicable:reason='native_applicability_unconfirmed'
        elif len(signatures)!=1:reason='applicable_alternatives_require_selection'
        elif any(not p.get('quantity_confirmed') or not p.get('unit_confirmed') or p.get('quantity') is None or not unit(p.get('unit')) for p in applicable):reason='native_amount_or_unit_missing'
        elif any(p.get('quantity_scope')!='repair_operation' or p.get('repair_quantity_verified') is not True for p in applicable):reason='repair_quantity_not_confirmed'
        elif any(p.get('component_only') or p.get('catalog_notes') for p in applicable):reason='repair_scope_or_catalogue_notes_require_review'
        else:
            p=applicable[0];selected.append(dict(code=p['part_code'],manufacturer=p['brand'],name=group[0],
                quantity=p['quantity'],unit=p['unit'],quantity_source=p.get('quantity_source'),
                vin_cross_reference=True,quantity_confirmed=True,unit_confirmed=True));continue
        blockers.append(dict(requested_item=group[0],reason=reason))
    return dict(parts=selected,blockers=blockers,selection_complete=bool(groups) and not blockers)
