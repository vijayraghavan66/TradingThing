"""NSE cash calendar with a dated broker-published exchange schedule.

The bundled 2026 exceptions are from the Upstox market holiday API, checked
2026-12-03. Later circulars can be applied via NSE_CALENDAR_FILE. Year(s)
not explicitly covered are closed, not inferred from weekdays.
"""
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import json
from pathlib import Path

import pytz

from app.config import settings

IST = pytz.timezone("Asia/Kolkata")
SESSION_START = time(9, 15)
SESSION_END = time(15, 30)
PRE_OPEN_START = time(9, 0)
PRE_OPEN_END = time(9, 8)
SOURCE = 'https://api.upstox.com/v2/market/holidays'
EXCEPTIONS_2026 = {'2026-01-15': (), '2026-01-26': (), '2026-02-01': (('09:15', '15:30'),), '2026-03-03': (), '2026-03-26': (), '2026-03-31': (), '2026-04-03': (), '2026-04-14': (), '2026-05-01': (), '2026-05-28': (), '2026-06-26': (), '2026-09-14': (), '2026-10-02': (), '2026-10-20': (), '2026-11-08': (('14:20', '15:30'),), '2026-11-10': (), '2026-11-24': (), '2026-12-25': ()}


def ist_now():
    return datetime.now(IST)


def utc_to_ist(dt):
    return (dt if dt.tzinfo else dt.replace(tzinfo=pytz.UTC)).astimezone(IST)


def _local(dt):
    # A naive calendar argument is a local NSE wall-clock time.
    return ist_now() if dt is None else (utc_to_ist(dt) if dt.tzinfo else IST.localize(dt))


@lru_cache(maxsize=4)
def _load(path, modified_ns):
    data = json.loads(Path(path).read_text())
    coverage = frozenset(data['years'])
    source = data['source']
    if not coverage or any(type(y) is not int or not 2000 <= y <= 2100 for y in coverage):
        raise ValueError('Invalid calendar years')
    if not isinstance(source, str) or not source.startswith(('https://www.nseindia.com/', 'https://nsearchives.nseindia.com/', 'https://api.upstox.com/')):
        raise ValueError('Calendar must cite an NSE or Upstox source')
    exceptions = {}
    for key, pairs in data['exceptions'].items():
        day = date.fromisoformat(key)
        if day.year not in coverage:
            raise ValueError('Calendar exception outside coverage')
        bounds = tuple((time.fromisoformat(a), time.fromisoformat(b)) for a, b in pairs)
        if any(a.tzinfo or b.tzinfo or a >= b for a, b in bounds) or any(b > c for (_, b), (c, _) in zip(bounds, bounds[1:])):
            raise ValueError('Invalid or overlapping calendar sessions')
        exceptions[day] = bounds
    return coverage, exceptions, source


def _calendar(day):
    path = settings.NSE_CALENDAR_FILE
    if path:
        try:
            years, exceptions, source = _load(path, Path(path).stat().st_mtime_ns)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None, 'configured NSE calendar invalid or unavailable'
        if day.year in years:
            return exceptions.get(day, ((SESSION_START, SESSION_END),) if day.weekday() < 5 else ()), source
    if day.year == 2026:
        if day.isoformat() in EXCEPTIONS_2026:
            return tuple((time.fromisoformat(a), time.fromisoformat(b)) for a,b in EXCEPTIONS_2026[day.isoformat()]), SOURCE
        return ((SESSION_START, SESSION_END),) if day.weekday() < 5 else (), SOURCE
    return None, 'No verified calendar for this year'


def market_status(dt=None):
    dt = _local(dt)
    sessions, source = _calendar(dt.date())
    if sessions is None:
        state, message, bounds = 'calendar_unavailable', source, None
    elif not sessions:
        state, message, bounds = ('weekend' if dt.weekday() >= 5 else 'holiday'), 'NSE cash market closed', None
    else:
        current = dt.time()
        bounds = next(((a,b) for a,b in sessions if current < b), None)
        if bounds is None:
            state, message, bounds = 'closed', 'NSE cash session ended', sessions[-1]
        elif current < bounds[0]:
            state, message = 'pre_open', f'Next NSE session opens at {bounds[0]:%H:%M} IST'
        else:
            state, message = 'open', f'NSE session closes at {bounds[1]:%H:%M} IST'
    return {'status': state, 'is_open': state == 'open', 'ist_time': dt.isoformat(),
            'ist_timezone': 'Asia/Kolkata', 'calendar_source': source, 'message': message,
            'session_start': bounds[0].strftime('%H:%M') if bounds else None,
            'session_end': bounds[1].strftime('%H:%M') if bounds else None}


def is_weekday(dt=None):
    return _local(dt).weekday() < 5


def active_session_end(dt):
    """Return the exact end of the current verified session, or None."""
    local = _local(dt)
    bounds, _ = _calendar(local.date())
    for start, end in bounds or ():
        if start <= local.time() < end:
            return IST.localize(datetime.combine(local.date(), end))
    return None


def is_market_open(dt=None):
    return market_status(dt)['is_open']


def next_session_start(dt=None):
    dt = _local(dt)
    for days in range(370):
        day = dt.date() + timedelta(days=days)
        sessions, _ = _calendar(day)
        if sessions is None:
            return None
        for start, _ in sessions:
            candidate = IST.localize(datetime.combine(day, start))
            if candidate >= dt:
                return candidate
    return None


def session_candle_count(interval_minutes=5):
    return 375 // interval_minutes
