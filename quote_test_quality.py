"""Evidence-based batch acceptance; availability is never quotation accuracy."""
from decimal import Decimal
import re

TARGET_PERCENT=95
MIN_CASES=20
OE_MAKERS={'','BMW','VW','VAGGROUP','MERCEDES','MERCEDESBENZ','RENAULT','DACIA','AUDI','SKODA','SEAT','PEUGEOT','CITROEN','OPEL','FORD','FIAT','VOLVO','TOYOTA','IVECO','MINI','PORSCHE','NISSAN','SUZUKI','LEXUS','HONDA','MAZDA','HYUNDAI','KIA','MITSUBISHI','SUBARU','VOLKSWAGEN'}

def key(value):return re.sub('[^A-Z0-9]','',str(value or '').upper())

def explicit_oe(row):
    brand=key(row.get('manufacturer'));code=key(row.get('code'))
    return brand.startswith('OE') and brand[2:] in OE_MAKERS and len(code)>4 and bool(re.search(r'\d',code))

def part_signature(rows,*,proposal=False):
    from technical_benchmark import number,unit
    if not isinstance(rows,list):return None
    result={}
    for row in rows:
        code=key(row.get('code'));brand=key(row.get('manufacturer'));qty=number(row.get('quantity'));um=unit(row.get('unit'))
        if not code or not brand or qty is None or not um:return None
        if proposal and (row.get('quantity_confirmed') is not True or row.get('unit_confirmed') is not True):return None
        ident=(code,brand,um);result[ident]=result.get(ident,Decimal(0))+qty
    return result

def per_case(case):
    robot=case.get('robot') or {};cmp=case.get('comparison') or {};run=case.get('run') or {}
    source=robot.get('source_evidence') or {};data=case.get('data') or {}
    real=bool(run.get('state')=='finished' and not run.get('stale') and robot.get('stage')=='completed'
              and robot.get('history_reuse') is False and re.fullmatch('[a-f0-9]{40}',str(robot.get('worker_revision') or ''))
              and source.get('provider')=='TecRMI via AutoTotal' and source.get('captured_at') and not robot.get('error'))
    comparable=real and cmp.get('fully_comparable') is True
    rows=cmp.get('parts') or [];hours=cmp.get('hours') or {}
    # A visible candidate or an arithmetic sum does not validate quantity/UOM,
    # application, job variant or the scope shared by all three documents.
    assisted_parts_correct=bool(comparable and all(r.get('status')=='same' for r in rows))
    try:hours_correct=bool(comparable and hours.get('scope_confirmed') and Decimal(str(hours.get('invoice_delta')))==0)
    except Exception:hours_correct=False
    assisted_hours_correct=hours_correct
    frozen=robot.get('frozen_prediction') if robot.get('validation_kind')=='human_reviewed_catalogue_candidates' else robot
    frozen=frozen if isinstance(frozen,dict) else {}
    original_parts=frozen.get('parts')
    original_signature=part_signature(original_parts) if original_parts is not None else part_signature(frozen.get('proposed_parts'),proposal=True)
    reviewed_signature=part_signature(robot.get('parts'))
    unchanged_parts=original_signature is not None and reviewed_signature is not None and original_signature==reviewed_signature
    try:unchanged_hours=frozen.get('technical_hours') is not None and Decimal(str(frozen['technical_hours']))==Decimal(str(robot.get('technical_hours')))
    except Exception:unchanged_hours=False
    parts_correct=assisted_parts_correct and unchanged_parts
    hours_correct=assisted_hours_correct and unchanged_hours
    blockers=[]
    def need(code,label):blockers.append(dict(code=code,label=label))
    if not real:need('independent_run','Rulare reală independentă, încheiată pe intrarea curentă')
    if not source.get('vehicle_identity_verified'):need('vehicle_identity','Confirmarea variantei tehnice a mașinii')
    scope=robot.get('scope_coverage') or {}
    if scope.get('unresolved_clauses') or scope.get('inspection_requires_confirmation') or (scope.get('manifest') or {}).get('generic_maintenance_requires_confirmation'):
        need('repair_scope','Clarificarea reparației, diagnosticului sau reviziei solicitate')
    if not source.get('parts_reference') or robot.get('parts') is None:
        need('parts_application_quantity','Coduri OE aplicabile, cantități și unități confirmate din sursă')
    if robot.get('technical_hours') is None or not source.get('hours_reference'):
        need('labour_selection','Operații și variante TecRMI selectate; calcul combinat când operațiile se suprapun')
    if not hours.get('scope_confirmed'):need('shared_scope','Același conținut al lucrării confirmat pentru robot, ofertă și factură')
    if not comparable:
        need('comparison_evidence','Documente de referință și dovezi complete pentru comparație')
    elif not assisted_parts_correct:need('parts_difference','Diferențe de cod OE, cantitate sau unitate față de documentele verificate')
    if comparable and not assisted_hours_correct:need('labour_difference','Diferență de ore pentru același conținut al lucrării')
    if comparable and not unchanged_parts:need('human_changed_prediction_parts','Validarea a completat sau schimbat piesele/cantitățile propuse inițial de robot')
    if comparable and not unchanged_hours:need('human_changed_prediction_hours','Validarea a completat sau schimbat timpul propus inițial de robot')
    references=data.get('references') or {}
    labour_only=bool(comparable and not rows and robot.get('parts')==[] and
        all((references.get(s) or {}).get('parts')==[] for s in ('advisor','invoice')))
    return dict(real_run=real,validated=comparable,parts_correct=parts_correct,parts_applicable=not labour_only,labour_correct=hours_correct,
                assisted_parts_correct=assisted_parts_correct,assisted_labour_correct=assisted_hours_correct,
                complete_correct=parts_correct and hours_correct,blockers=blockers)

def batch_goal(cases,*,preview=False):
    values=[per_case(c) for c in cases];n=len(values)
    applicable=[v for v in values if v['parts_applicable']]
    validated=sum(v['validated'] for v in values);parts=sum(v['parts_correct'] for v in applicable)
    labour=sum(v['labour_correct'] for v in values);complete=sum(v['complete_correct'] for v in values)
    pct=lambda count:round(count*100/n,2) if n else None
    revisions=sorted({str((c.get('robot') or {}).get('worker_revision')) for c,v in zip(cases,values) if v['real_run']})
    measurable=bool(n>=MIN_CASES and validated==n and len(revisions)==1 and not preview)
    # Unknown cases remain in the batch denominator. A filter/search cannot
    # turn a partial selection into a certified 95% result.
    parts_pct=round(parts*100/len(applicable),2) if applicable and measurable else None
    passed=bool(measurable and parts_pct is not None and parts*100>=TARGET_PERCENT*len(applicable) and min(labour,complete)*100>=TARGET_PERCENT*n)
    return dict(target_percent=TARGET_PERCENT,minimum_cases=MIN_CASES,cases=n,validated_cases=validated,
        parts_applicable_cases=len(applicable),parts_correct_cases=parts,labour_correct_cases=labour,complete_correct_cases=complete,
        parts_accuracy_percent=parts_pct,
        labour_accuracy_percent=pct(labour) if measurable else None,
        complete_accuracy_percent=pct(complete) if measurable else None,
        validation_coverage_percent=pct(validated),passed=passed,
        status='preview' if preview else 'passed' if passed else 'below_target' if measurable else 'reader_revision_mismatch' if len(revisions)>1 else 'validation_required',
        reader_revisions=revisions,
        denominator_policy='Every case in the selected batch; no exclusion of unavailable, ambiguous or failed cases',
        interpretation='Validated agreement for this batch, not a population-wide confidence guarantee')
