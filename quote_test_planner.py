"""Independent intake-to-catalogue suggestions, with no reference documents.

Reuses vocabulary and semantic guards, not the commercial maximum-time,
buffer, history lookup or quotation policy. Ambiguous source rows stay open.
"""
import re
from tecrmi_technical_catalogue import text


def tokens(value):
    return {'inlocuire' if w in {'schimb','schimbare'} else w for w in text(value).split()
            if w not in {'de','din','pentru','si','la','cu','a','al','ale'}}


def plan(query,operations):
    from technician_request_worker_v6_time_parse_fix import detect_operations,tecrmi_row_matches_request
    output=[]
    for intent in detect_operations(query):
        candidates=[o for o in operations if tecrmi_row_matches_request(intent,o['description'])]
        if intent['id']=='timing_unknown':
            candidates=[o for o in operations if re.search(r'(?:curea|lant).{0,30}distribut',text(o['description']))
                        and 'inlocu' in text(o['description'])]
        desired=tokens(intent['canonical'])
        exact=[o for o in candidates if tokens(o['description'])==desired]
        selected=exact[0] if len(exact)==1 else candidates[0] if len(candidates)==1 else None
        # Source identities/variants, rather than a numerical allowance, decide
        # selection. Never choose the largest norm or consult an invoice.
        output.append(dict(intent=intent['id'],request=intent['canonical'],
            status='selected' if selected else 'ambiguous' if candidates else 'not_found',
            reference=selected['reference'] if selected else None,
            candidates=[dict(reference=o['reference'],description=o['description']) for o in candidates]))
    if not output:
        from tecrmi_technical_catalogue import search
        candidates=search(operations,query)
        output.append(dict(intent='catalogue_query',request=query,status='selected' if len(candidates)==1 else 'ambiguous' if candidates else 'not_found',
            reference=candidates[0]['reference'] if len(candidates)==1 else None,
            candidates=[dict(reference=o['reference'],description=o['description']) for o in candidates]))
    return output


async def extract(read,identity,vin,query,operations,explicit_reference=None):
    suggestions=plan(query,operations)
    references=list(dict.fromkeys(r['reference'] for r in suggestions if r['reference']))
    if explicit_reference:references=[explicit_reference]
    # Bounded by request scope. Every detail is retained independently: included
    # work and variant choices must be checked before computing an overall sum.
    details=[]
    for reference in references[:16]:
        value=await read(1,identity,vin,reference=reference)
        details.append(value)
    single=details[0] if len(details)==1 else None
    return dict(operation_plan=suggestions,operation_details=details,
        technical_hours=single.get('technical_hours') if single and (explicit_reference or len(suggestions)==1) else None,
        hours_reference=references[0] if single else None,
        technical_details=single,
        labour_status='source_rows_captured' if details else 'selection_required',
        total_status='single_operation' if single and len(suggestions)==1 else 'overlap_and_scope_review_required')
