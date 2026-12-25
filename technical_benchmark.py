"""Offline advisor/catalogue comparison. Missing evidence is never a correct test.

No supplier, DSM, messaging or production database writes. Input documents and
provider results must be independently read; advisor parts never seed predictions.
"""
from decimal import Decimal, InvalidOperation
import re


def key(value):
    # Keep leading zeros: stripping them can merge unrelated manufacturer refs.
    return re.sub('[^A-Z0-9]', '', str(value or '').upper())


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value=Decimal(str(value).replace(',','.'))
        return value if value.is_finite() and value>=0 else None
    except InvalidOperation:
        return None


def unit(value):
    value=str(value or '').strip().lower()
    return {'buc':'piece','buc.':'piece','pc':'piece','pcs':'piece','piece':'piece',
            'l':'litre','litri':'litre','litre':'litre','ml':'ml',
            'set':'set','kit':'kit','kg':'kg','g':'g'}.get(value)


def eligibility(case):
    issues=[]
    if case.get('customer_type')!='individual' or not case.get('customer_type_evidence'):
        issues.append('individual_customer_not_verified')
    if not re.fullmatch('[A-HJ-NPR-Z0-9]{17}',str(case.get('vin') or '')) or case.get('registered_car_vin')!=case.get('vin'):
        issues.append('vehicle_identity_not_verified')
    if case.get('document_type')!='2' or case.get('status') not in {'billed','closed','completed'}:
        issues.append('reference_work_order_not_final')
    if not case.get('parts') or not case.get('labors'):
        issues.append('reference_lines_missing')
    return issues


def select_cases(cases, count=20):
    """Freeze a diverse, eligible cohort before seeing the provider outcomes."""
    remaining=sorted((r for r in cases if not eligibility(r)),key=lambda r:str(r['transaction_id']))
    chosen=[];vins=set();documents=set();covered=set()
    while remaining and len(chosen)<count:
        available=[r for r in remaining if r['vin'] not in vins and r['transaction_id'] not in documents]
        if not available:
            break
        row=max(available,key=lambda r:len(set(r.get('operation_groups') or [])-covered))
        chosen.append(row);vins.add(row['vin']);documents.add(row['transaction_id'])
        covered.update(row.get('operation_groups') or [])
        remaining.remove(row)
    return dict(cases=chosen,requested=count,selected=len(chosen),complete=len(chosen)==count,
                operation_groups=sorted(covered))


def compare(case, source):
    blockers=eligibility(case)
    if not source or source.get('status') not in {'ready','needs_verification'}:
        blockers.append('catalogue_result_unavailable')
    if source and (source.get('vin')!=case.get('vin') or source.get('transaction_id')!=case.get('transaction_id')):
        blockers.append('catalogue_case_identity_mismatch')
    evidence=(source or {}).get('source_evidence') or {}
    if source and not (evidence.get('provider')=='TecRMI via AutoTotal' and evidence.get('captured_at')
                       and evidence.get('operation_references') and evidence.get('vehicle_identity_verified') is True):
        blockers.append('independent_catalogue_evidence_missing')
    if blockers:
        return dict(case_id=case.get('case_id'),status='not_comparable',blockers=blockers,
                    parts_comparable=False,labour_comparable=False)
    # This array is the normalized, source-backed requirement list, not a
    # supplier search seeded with the adviser's historical codes.
    requirements=source.get('required_parts') if evidence.get('parts_reference') else None
    part_rows=[];used=set()
    if requirements is not None:
        for required in requirements:
            code,brand=key(required.get('code')),key(required.get('manufacturer'))
            if not code or not brand:
                part_rows.append(dict(status='catalogue_reference_incomplete',code=required.get('code')))
                continue
            matches=[(i,r) for i,r in enumerate(case['parts']) if key(r.get('code'))==code and key(r.get('manufacturer'))==brand]
            if len(matches)!=1:
                part_rows.append(dict(status='reference_needs_review',code=required['code'],manufacturer=required['manufacturer']))
                continue
            index,advisor=matches[0];used.add(index)
            expected,actual=number(required.get('quantity')),number(advisor.get('quantity'))
            same_unit=unit(required.get('unit')) is not None and unit(required.get('unit'))==unit(advisor.get('unit'))
            part_rows.append(dict(code=required['code'],manufacturer=required['manufacturer'],
                advisor_quantity=str(actual) if actual is not None else None,
                catalogue_quantity=str(expected) if expected is not None else None,
                advisor_unit=advisor.get('unit'),catalogue_unit=required.get('unit'),
                status='unit_unverified' if not same_unit else 'quantity_unavailable' if expected is None or actual is None else 'exact_match' if expected==actual else 'quantity_difference'))
    # Different aftermarket brands or extra lines need application/equivalence
    # evidence, not an automatic accusation that the advisor chose a wrong part.
    unmatched=[dict(code=r.get('code'),manufacturer=r.get('manufacturer'),status='additional_or_alternative_needs_review')
               for i,r in enumerate(case['parts']) if requirements is not None and i not in used]
    parts_comparable=bool(requirements is not None and part_rows and
        all(r['status'] in {'exact_match','quantity_difference'} for r in part_rows) and not unmatched)
    labors=case['labors']
    hourly=all(str(r.get('unit') or '').strip().lower() in {'h','hour','hours','ora','ore'}
               and number(r.get('quantity')) is not None for r in labors)
    catalogue_hours=number(source.get('technical_hours'))
    labour_comparable=bool(hourly and source.get('scope_confirmed') is True and catalogue_hours is not None
                           and evidence.get('hours_reference'))
    advisor_hours=sum((number(r['quantity']) for r in labors),Decimal(0)) if hourly else None
    delta=advisor_hours-catalogue_hours if labour_comparable else None
    return dict(case_id=case.get('case_id'),status='compared' if parts_comparable and labour_comparable else 'partially_comparable',
        blockers=[],parts_comparable=parts_comparable,labour_comparable=labour_comparable,
        parts=part_rows,additional_advisor_parts=unmatched,
        parts_status='not_exposed' if requirements is None else 'needs_review' if not parts_comparable else 'compared',
        advisor_hours=str(advisor_hours) if advisor_hours is not None else None,
        catalogue_hours=str(catalogue_hours) if catalogue_hours is not None else None,
        hours_delta=str(delta) if delta is not None else None,
        labour_status='scope_or_unit_unverified' if not labour_comparable else 'same_hours' if delta==0 else 'hours_difference_to_explain')


def summary(results, requested=20):
    return dict(requested=requested,fully_compared=sum(r['status']=='compared' for r in results),
                partially_compared=sum(r['status']=='partially_comparable' for r in results),
                not_comparable=sum(r['status']=='not_comparable' for r in results),
                parts_comparable=sum(r.get('parts_comparable',False) for r in results),
                labour_comparable=sum(r.get('labour_comparable',False) for r in results))
