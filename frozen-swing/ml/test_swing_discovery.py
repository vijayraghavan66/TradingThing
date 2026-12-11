import json
from datetime import date, timedelta

import pandas as pd
import pytest

from swing_discovery import BASE, panel, replay, targets


def prices():
    days = [date(2025, 1, 1) + timedelta(days=i) for i in range(80)]
    return pd.DataFrame([dict(day=d, symbol=s, o=100+i/10, h=102+i/10, l=99+i/10,
                              c=101+i/10, v=10_000) for i, d in enumerate(days)
                         for s in ('XBTUSD', 'ETHUSD')])


def test_missing_day_fails_instead_of_bridging():
    data = prices()
    with pytest.raises(ValueError, match='Incomplete'):
        panel(data.iloc[:-1], 'kraken')
    with pytest.raises(ValueError, match='Missing UTC'):
        panel(data.drop(index=[2, 3]), 'kraken')


def test_later_prices_do_not_change_earlier_signals():
    data = prices()
    first = targets(panel(data, 'kraken'), 'kraken')
    data.loc[data.index >= 144, ['o','h','l','c']] *= 7
    other = targets(panel(data, 'kraken'), 'kraken')
    for name in first:
        pd.testing.assert_frame_equal(first[name].iloc[:72], other[name].iloc[:72])


def test_replay_reads_delayed_signal_and_applies_costs():
    p = panel(prices(), 'kraken')
    signal = p['c'] * float('nan')
    signal.iloc[3, 0] = 1
    assert replay(p, signal, 'kraken', 4, 7, 'trend', 30)['entries'] == 0
    low = replay(p, signal, 'kraken', 5, 7, 'trend', 10)
    high = replay(p, signal, 'kraken', 5, 7, 'trend', 60)
    assert low['entries'] == low['closes'] == 1
    assert low['net'] * BASE['kraken'] == pytest.approx(low['expectancy'])
    assert high['net'] < low['net']
    json.dumps(low, allow_nan=False)
    assert replay(p, None, 'kraken', 5, 7, 'cash', 30)['net'] == 0
