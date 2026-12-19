"""Read existing send evidence; drafts and request statuses never prove a send."""
from contextlib import closing
import json
import math
from pathlib import Path
import re
import sqlite3


def phone_key(value):
    digits = re.sub(r'\D', '', str(value or ''))
    if digits.startswith('00'):
        digits = digits[2:]
    if len(digits) == 10 and digits.startswith('0'):
        digits = '40'+digits[1:]
    elif len(digits) == 9 and digits.startswith('7'):
        digits = '40'+digits
    return digits if 10 <= len(digits) <= 15 else ''


def read(db_path, legacy_path, request_row, *, draft_saved=False):
    ident = int(request_row['id'])
    target = phone_key(request_row.get('phone') or request_row.get('telefon'))
    records, read_error = [], False
    try:
        saved = json.loads(Path(legacy_path).read_text(encoding='utf-8'))
        if not isinstance(saved, dict):
            raise ValueError('Invalid send evidence')
        for recipient, item in saved.items():
            if isinstance(item, dict) and str(item.get('request_id')) == str(ident):
                records.append((phone_key(recipient), item))
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        read_error = True
    sent_at = None
    if Path(db_path).exists():
        try:
            with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
                exists = conn.execute("SELECT 1 FROM sqlite_master WHERE name='request_offer_sends'").fetchone()
                if exists:
                    row = conn.execute('SELECT sent_at FROM request_offer_sends WHERE request_id=?', (ident,)).fetchone()
                    sent_at = row[0] if row else None
        except sqlite3.Error:
            read_error = True
    matching = [item for recipient, item in records if target and recipient == target]
    registered = bool(sent_at or records)
    result = dict(request_id=ident, registered=registered,
                  status='registered' if registered else 'unavailable' if read_error else 'unconfirmed',
                  sent_at=sent_at, source='send_journal' if sent_at else 'legacy_send_record' if records else None,
                  recipient_matches_current=True if matching else False if records and target else None,
                  draft_saved=bool(draft_saved), delivery_status='unknown', labour_amount=None, labour_amount_basis=None,
                  read_only=True)
    amounts = set()
    for item in matching:
        tech = item.get('technician') or {}
        if not isinstance(tech, dict):
            continue
        for key, basis in [('labour_price_with_vat_ron', 'gross'), ('labour_price_ron', 'net')]:
            try:
                amount = float(tech[key])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(amount) and amount >= 0:
                amounts.add((amount, basis))
                break
    if len(amounts) == 1:
        result['labour_amount'], result['labour_amount_basis'] = amounts.pop()
    return result
