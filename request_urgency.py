"""Read-time escalation of active requests awaiting an offer for 48 elapsed hours.

No state writes, searches or customer notifications. service_requests.created_at
uses SQLite CURRENT_TIMESTAMP (UTC); explicit timezone offsets are respected.
"""
from datetime import datetime, timedelta, timezone

from request_archive_policy import TERMINAL, status

HOURS = 48
PROGRESSED = TERMINAL | {'ofertat', 'acceptat', 'accepted', 'deviz_deschis', 'deviz_de_verificat',
                         'oferta_anterioara_devizului', 'billed', 'facturat', 'closed', 'inchis', 'arhivat'}


def decorate(item, *, sent=False, now=None):
    result = dict(item)
    result.update(quote_overdue=False, quote_due_at=None, quote_age_hours=None)
    source = str(item.get('source') or 'whatsapp').lower()
    local = source.startswith('whatsapp') or source in {'manual', 'dashboard'}
    if (not local or sent or item.get('archived') or item.get('replacement_request_id')
            or item.get('dsm_has_open_order') or item.get('dsm_offer_queue_progress')
            or any(status(item.get(key)) in PROGRESSED for key in ('status', 'desktop_status'))):
        return result
    raw = str(item.get('created_at') or item.get('request_datetime') or '').strip()
    # A missing/invalid/date-only timestamp must not create an invented deadline.
    if len(raw) <= 10:
        return result
    try:
        created = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        return result
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    # Arithmetic in UTC measures actual elapsed hours, including DST changes.
    created, current = created.astimezone(timezone.utc), current.astimezone(timezone.utc)
    if current < created:
        return result
    due = created + timedelta(hours=HOURS)
    result.update(quote_due_at=due.isoformat(), quote_age_hours=round((current-created).total_seconds()/3600, 2))
    if current >= due:
        result.update(quote_overdue=True, desktop_status='urgent')
    return result
