"""NSE market calendar with Asia/Kolkata timezone.

Normal equity session: 09:15–15:30 IST, Monday–Friday.
Excludes NSE-listed holidays (simplified: weekends only for now;
can be extended with actual NSE holiday list).
"""

from datetime import datetime, time, timedelta
from typing import Optional
import pytz

IST = pytz.timezone("Asia/Kolkata")

# Normal cash equity session
SESSION_START = time(9, 15)
SESSION_END = time(15, 30)

# Pre-open (not for normal trading)
PRE_OPEN_START = time(9, 0)
PRE_OPEN_END = time(9, 8)


def ist_now() -> datetime:
    """Current datetime in Asia/Kolkata."""
    return datetime.now(IST)


def utc_to_ist(utc_dt: datetime) -> datetime:
    """Convert UTC datetime to IST."""
    utc = utc_dt.replace(tzinfo=utc_dt.tzinfo) if utc_dt.tzinfo else utc_dt.replace(tzinfo=pytz.UTC)
    return utc.astimezone(IST)


def is_weekday(dt: Optional[datetime] = None) -> bool:
    """True if Monday–Friday (NSE is closed Sat/Sun)."""
    if dt is None:
        dt = ist_now()
    return dt.weekday() < 5


def is_market_open(dt: Optional[datetime] = None) -> bool:
    """True if the NSE cash equity market is currently open for trading."""
    if dt is None:
        dt = ist_now()

    if not is_weekday(dt):
        return False

    current_time = dt.time()
    return SESSION_START <= current_time <= SESSION_END


def market_status(dt: Optional[datetime] = None) -> dict:
    """Return a detailed market-status dict."""
    if dt is None:
        dt = ist_now()

    open_ = is_market_open(dt)
    weekday = is_weekday(dt)
    current_time = dt.time()

    if not weekday:
        status = "weekend"
        message = "Market closed — weekend"
    elif current_time < SESSION_START:
        status = "pre_open"
        message = f"Market opens at {SESSION_START.strftime('%H:%M')} IST"
    elif current_time > SESSION_END:
        status = "closed"
        message = f"Market closed at {SESSION_END.strftime('%H:%M')} IST"
    else:
        status = "open"
        remaining = timedelta(
            hours=SESSION_END.hour - current_time.hour,
            minutes=SESSION_END.minute - current_time.minute,
            seconds=-current_time.second,
        )
        message = f"Market open — closes in {int(remaining.total_seconds() // 60)} min"

    return {
        "status": status,
        "is_open": open_,
        "ist_time": dt.isoformat(),
        "ist_timezone": "Asia/Kolkata",
        "session_start": SESSION_START.strftime("%H:%M"),
        "session_end": SESSION_END.strftime("%H:%M"),
        "message": message,
    }


def next_session_start(dt: Optional[datetime] = None) -> datetime:
    """Return the datetime of the next market open."""
    if dt is None:
        dt = ist_now()

    # Today at 09:15
    candidate = dt.replace(hour=9, minute=15, second=0, microsecond=0)

    if dt.time() >= SESSION_END:
        candidate += timedelta(days=1)

    # Skip to Monday if weekend
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)

    return candidate


def session_candle_count(interval_minutes: int = 5) -> int:
    """How many candles of *interval_minutes* fit in one session."""
    session_minutes = (SESSION_END.hour - SESSION_START.hour) * 60 + (
        SESSION_END.minute - SESSION_START.minute
    )
    return session_minutes // interval_minutes  # 375 ÷ 5 = 75


__all__ = [
    "IST",
    "ist_now",
    "utc_to_ist",
    "is_market_open",
    "is_weekday",
    "market_status",
    "next_session_start",
    "session_candle_count",
    "SESSION_START",
    "SESSION_END",
]
