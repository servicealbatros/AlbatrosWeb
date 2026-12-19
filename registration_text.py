"""Read Romanian plates as written, including spaces between the final letters."""
import re

PATTERN=re.compile(r'(?<![A-Za-z0-9])([A-Za-z]{1,2})[ \t-]*(\d{2,3})[ \t-]*([A-Za-z](?:[ \t-]*[A-Za-z]){2})(?![A-Za-z0-9])')


def extract(text):
    match=PATTERN.search(str(text or ''))
    return re.sub(r'[^A-Z0-9]','', ''.join(match.groups()).upper()) if match else None


def remove(text):
    return PATTERN.sub(' ',str(text or ''),count=1)
