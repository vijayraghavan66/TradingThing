from datetime import datetime
from types import SimpleNamespace

from app.api.profit_objective import IST, objective


def row(when, equity, initial=10_000_000):
    return SimpleNamespace(observed_at=int(datetime.fromisoformat(when).replace(tzinfo=IST).timestamp()),
                           equity=equity, initial=initial)


def calc(now, rows):
    return objective(rows, datetime.fromisoformat(now).replace(tzinfo=IST), 200_000, 10_000_000)


def test_observed_pnl_weekend_and_missing_close():
    r = calc('2026-12-09T17:00', [row('2026-12-03T15:30', 10_000_000),
                                      row('2026-12-04T15:29', 10_020_000),
                                      row('2026-12-07T12:00', 10_055_000),
                                      row('2026-12-08T15:30', 10_030_000),
                                      row('2026-12-09T15:30', 10_010_000)])
    assert r['required_daily_return_pct'] == 2
    assert r['total'] == {'completed_sessions': 4, 'observed_sessions': 2, 'target': 8000,
                          'comparable_target': 4000, 'net': 0, 'average': 0}
    assert r['today_net'] == -200
    assert r['today_achievement_pct'] == -10


def test_mid_session_does_not_count_as_completed_or_use_future_mark():
    r = calc('2026-12-07T13:00', [row('2026-12-04T15:30', 10_000_000),
                                      row('2026-12-07T12:00', 10_050_000),
                                      row('2026-12-07T15:30', 10_990_000)])
    assert r['today_net'] == 500
    assert r['total']['completed_sessions'] == 1
    assert r['total']['observed_sessions'] == 0


def test_capital_change_does_not_look_like_profit():
    r = calc('2026-12-07T17:00', [row('2026-12-04T15:30', 10_000_000),
                                      row('2026-12-07T15:30', 20_000_000, 20_000_000)])
    assert r['today_net'] is None
    assert r['total']['net'] is None
