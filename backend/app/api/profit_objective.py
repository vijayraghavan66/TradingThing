"""Read-only, observation-based NSE target tracking. No execution dependencies."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.market_calendar import market_status

IST = ZoneInfo('Asia/Kolkata')
START = date(2026, 12, 4)
CLOSE_TOLERANCE = 600  # journal cadence is five minutes; do not bridge missing closes


def objective(rows, now, daily_minor, starting_minor=None):
    """Compare successive exchange-session closing windows, never arbitrary intraday marks."""
    now = now.astimezone(IST)
    today = now.date()
    first = max(START, today - timedelta(days=89))
    # Include the predecessor even when it is outside the target reporting window.
    day = first - timedelta(days=14)
    sessions = {}
    while day <= today:
        info = market_status(datetime.combine(day, time.max, IST))
        if info['session_end']:
            sessions[day] = datetime.combine(day, time.fromisoformat(info['session_end']), IST).timestamp()
        elif info['status'] == 'calendar_unavailable':
            # A missing calendar is not proof of a holiday or a valid predecessor.
            sessions[day] = None
        day += timedelta(days=1)
    closing, latest_today = {}, None
    for row in rows:
        if row.observed_at > now.timestamp():
            continue
        day = datetime.fromtimestamp(row.observed_at, IST).date()
        close = sessions.get(day)
        if close is None:
            continue
        if day == today:
            latest_today = row
        if abs(row.observed_at - close) <= CLOSE_TOLERANCE:
            old = closing.get(day)
            # Prefer the closest genuine snapshot; break ties toward the later mark.
            if old is None or (abs(row.observed_at-close), -row.observed_at) < (abs(old.observed_at-close), -old.observed_at):
                closing[day] = row
    previous, results = None, []
    today_minor = today_at = None
    for day, close in sessions.items():
        if close is None:
            previous = None
            continue
        current = closing.get(day)
        # No support for external cash flows; do not bridge a changed capital baseline.
        valid = current is not None and previous is not None and previous.initial == current.initial
        mark = current if now.timestamp() >= close + CLOSE_TOLERANCE else latest_today
        if day == today and previous and mark and mark.initial == previous.initial:
            today_minor = mark.equity - previous.equity
            today_at = mark.observed_at
        if day >= first and now.timestamp() >= close + CLOSE_TOLERANCE:
            net = current.equity - previous.equity if valid else None
            results.append((day, net))
        previous = current
    def summarize(items):
        observed = [pnl for _, pnl in items if pnl is not None]
        return {'completed_sessions': len(items), 'observed_sessions': len(observed),
                'target': len(items)*daily_minor/100, 'comparable_target': len(observed)*daily_minor/100,
                'net': sum(observed)/100 if observed else None,
                'average': round(sum(observed)/len(observed)/100, 2) if observed else None}
    return {'currency': 'INR', 'daily_target': daily_minor/100, 'required_daily_return_pct':
            100*daily_minor/starting_minor if starting_minor else None,
            'today_net': today_minor/100 if today_minor is not None else None, 'today_at': today_at,
            'today_achievement_pct': round(100*today_minor/daily_minor, 2) if today_minor is not None else None,
            'from_date': first.isoformat(), 'method': 'Consecutive NSE near-close journal marks; missing sessions are excluded from observed averages.',
            'calendar_complete': all(close is not None for day, close in sessions.items() if day >= first),
            'total': summarize(results),
            'rolling_7d': summarize([(d, x) for d, x in results if d >= today - timedelta(days=6)]),
            'rolling_30d': summarize([(d, x) for d, x in results if d >= today - timedelta(days=29)])}
