"""When each kind of data is due, on Vienna's clock."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

VIENNA = ZoneInfo("Europe/Vienna")
# why: nothing is collected from 22:00 to 04:00.
OPENS, CLOSES = 4, 22
BUSY = range(7, 17)
RETRY = timedelta(hours=1)

SLOTS = {
    "stations": sorted(
        {time(hour) for hour in range(OPENS, CLOSES)}
        | {time(hour, minute) for hour in BUSY for minute in range(0, 60, 10)}
        | {time(BUSY.stop)}
    ),
    # why: half past, so that the 17:00 bulletin is out.
    "bulletins": [time(hour, 30) for hour in range(5, CLOSES, 4)],
    "forecast": [time(hour) for hour in range(OPENS, CLOSES, 3)],
    # why: rebuilt once a day. The later slots only matter if the morning failed.
    "snow": [time(7), time(12), time(18)],
}


def is_open(now: datetime) -> bool:
    """Tell whether anything is collected at this time."""
    return OPENS <= now.astimezone(VIENNA).hour < CLOSES


def is_due(kind: str, entry: dict, now: datetime) -> bool:
    """Tell whether a source has not been asked in its current slot, or failed."""
    tried = entry.get("tried") or entry.get("updated")
    if not tried:
        return True
    tried = datetime.fromisoformat(tried)
    local = now.astimezone(VIENNA)
    past = [slot for slot in SLOTS[kind] if slot <= local.time()]
    day = local.date() if past else local.date() - timedelta(days=1)
    start = datetime.combine(day, (past or SLOTS[kind])[-1], VIENNA)
    return tried < start or (bool(entry.get("failures")) and now - tried >= RETRY)
