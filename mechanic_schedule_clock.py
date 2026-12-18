"""Send the next working day's schedule in the previous Romanian evening."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ROMANIA = ZoneInfo('Europe/Bucharest')

def local_time(now):
    return now.replace(tzinfo=ROMANIA) if now.tzinfo is None else now.astimezone(ROMANIA)

def schedule_day(now):
    return local_time(now).date() + timedelta(days=1)


def due_day(now, clock=(19, 0)):
    now = local_time(now)
    due = now.replace(hour=clock[0], minute=clock[1], second=0, microsecond=0)
    target = schedule_day(now)
    return target if target.weekday() < 5 and due <= now < due + timedelta(minutes=20) else None

def next_send(now, clock=(19, 0)):
    now = local_time(now)
    due = now.replace(hour=clock[0], minute=clock[1], second=0, microsecond=0)
    if due <= now:
        due += timedelta(days=1)
    while schedule_day(due).weekday() >= 5:
        due += timedelta(days=1)
    return due
