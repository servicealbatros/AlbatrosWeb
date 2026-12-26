"""OE catalogue retrieval is distinct from confirmed vehicle applicability.

Laximo ListQuickDetail's ``match`` flags membership of a search group with
All=1. It is not a VIN fitment result. Native filters require clarification.
See https://doc.laximo.ru/ru/cat/ListQuickDetail and /ru/cat/applicability.
"""

def reference_evidence(detail,unit,*,context_bound):
    pending=[]
    for level,value in [('unit',unit),('detail',detail)]:
        if str(value.get('filter') or '').strip():pending.append(level)
    application=str(detail.get('applicability') or '').upper()
    if application not in {'FULLY','PARTIAL','NONAPPLICABLE'}:application='NOT_EXPOSED'
    verified=bool(context_bound and application=='FULLY' and not pending)
    return dict(source_catalogue_reference=True,catalogue_context_bound=bool(context_bound),
        component_name_verified=True,query_group_match=detail.get('match'),
        native_applicability=application,native_filter_pending=pending,
        vin_exact=verified,identification_confidence='NATIVE_APPLICABILITY' if verified else 'OE_CATALOGUE_REFERENCE',
        requires_human_review=not verified,
        match_semantics='Search-group membership only; not vehicle applicability')

def is_reference(row):
    return (row.get('source_catalogue_reference') is True
            and row.get('catalogue_context_bound') is True
            and row.get('component_name_verified') is True
            and row.get('native_applicability')!='NONAPPLICABLE')

def application_verified(row):
    return bool(is_reference(row) and row.get('native_applicability')=='FULLY'
                and not row.get('native_filter_pending'))
