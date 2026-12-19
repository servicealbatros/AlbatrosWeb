"""Haynes technical support inside the authenticated Inter Cars catalogue."""
from urllib.parse import urlsplit


async def copy_session_storage(browser,isolated):
    # storage_state covers cookies and localStorage; this supplier also uses sessionStorage.
    for context in browser.contexts:
        for page in context.pages:
            if not page.is_closed() and urlsplit(page.url).hostname=='ro.e-cat.intercars.eu':
                values=await page.evaluate('Object.fromEntries(Object.entries(sessionStorage))')
                import json
                await isolated.add_init_script("if(location.origin==='https://ro.e-cat.intercars.eu'){for(const [k,v] of Object.entries("+json.dumps(values)+"))sessionStorage.setItem(k,v);}")
                return
