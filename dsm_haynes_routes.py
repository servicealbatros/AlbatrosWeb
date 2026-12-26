"""Master-only automation surface for the mechanic Haynes reader."""
import asyncio
from datetime import datetime, timezone
import os
from pydantic import BaseModel, Field, ConfigDict
from fastapi import Request

LAST_CHECK = {}
LOCK = asyncio.Lock()


class HaynesReadInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    transaction_id: int = Field(ge=1, le=9999999999999999)
    vin: str = Field(pattern=r'^[A-HJ-NPR-Z0-9]{17}$')
    query: str = Field(min_length=3, max_length=1200)
    gearbox: str = Field(default='', max_length=100)


def session_status():
    from dsm_haynes import SOURCE
    saved = False
    storage_error = False
    if os.getenv('ALBATROS_PROVIDER_STATE_KEY') and os.getenv('ALBATROS_BROWSER_PROFILE_DIR'):
        from mechanic_browser import vault
        try:
            saved = vault().load() is not None
        except Exception:
            storage_error = True
    return dict(source=SOURCE, read_only=True, session_saved=saved,
                access_verified=saved and bool(LAST_CHECK.get('dsm_unchanged')),
                status='storage_unavailable' if storage_error else LAST_CHECK.get('status') or ('not_verified' if saved else 'login_required'),
                last_check=LAST_CHECK.copy(),
                message='Sesiunea locală InPrivate nu este importată. Robotul folosește numai sesiunea separată, autorizată în Render.')


def register_routes(app, authorize):
    @app.get('/api/dashboard/master/dsm-mechanic-haynes/status')
    async def status(request: Request):
        authorize(request)
        return session_status()

    @app.post('/api/dashboard/master/dsm-mechanic-haynes/read')
    async def read(body: HaynesReadInput, request: Request):
        authorize(request)
        from dsm_haynes import read_times
        async with LOCK:
            try:
                result = await asyncio.wait_for(read_times(body.transaction_id, body.vin, body.query, gearbox=body.gearbox),120)
            except asyncio.TimeoutError:
                result = dict(status='provider_unavailable',read_only=True,technical_hours=None,resolved_operations=[],
                              message='Citirea Haynes a depășit timpul de așteptare. Nu s-au modificat documente DSM.')
            LAST_CHECK.clear()
            LAST_CHECK.update(at=datetime.now(timezone.utc).isoformat(), status=result['status'],
                              dsm_unchanged=result.get('dsm_unchanged') is True,
                              resolved_count=len(result.get('resolved_operations') or []))
            return result
