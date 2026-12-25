"""Passive source barriers; never log page contents, IPs or credentials."""
import re,unicodedata

BARRIERS={'provider_access_blocked','provider_authentication_required','provider_unavailable'}

def page_barrier(value):
    value=unicodedata.normalize('NFKD',str(value or '').casefold()).encode('ascii','ignore').decode('ascii')
    if len(value)>5000:return None
    if re.search(r'\bip\b|\bip[- ]address\b',value) and re.search(r'blocat|blocata|blocked|banned|blacklist|access denied',value):
        return 'provider_access_blocked'
    if re.match(r'^\s*(?:500|502|503|504)\s+(?:internal server error|bad gateway|service unavailable|gateway time.?out)',value):
        return 'provider_unavailable'
    return None

async def page_state(page):
    try:
        barrier=page_barrier(await page.locator('body').inner_text(timeout=3000))
        if barrier:return barrier
        if await page.locator('input[type=password]:visible').count():return 'provider_authentication_required'
    except Exception:return 'provider_unavailable'
    # Absence of an explicit barrier is not positive authentication evidence.
    return None

async def source_page(pages):
    reasons=[]
    for page in pages:
        state=await page_state(page)
        if state is None:return page,None
        reasons.append(state)
    reason=next((r for r in ('provider_access_blocked','provider_authentication_required','provider_unavailable') if r in reasons),'provider_unavailable')
    return None,reason
