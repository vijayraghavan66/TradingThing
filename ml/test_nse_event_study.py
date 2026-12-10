from datetime import date
import json

import numpy as np
import pandas as pd
import pytest

from nse_event_study import evaluate, signals, study


def test_evaluation_uses_next_open_and_charges_both_sides():
    px = pd.DataFrame({'A': [100.] * 8})
    rank = pd.DataFrame({'A': [1.] + [np.nan] * 7})
    prices = dict(o=px.copy(), c=px)
    flat = evaluate(prices, rank, 1, 7, 30)
    assert flat['closes'] == 1 and flat['pnl'] < -flat['fees'] < 0
    assert flat['wins'] == 0
    json.dumps(flat, allow_nan=False)
    prices['o'].iloc[6, 0] = 110
    higher = evaluate(prices, rank, 1, 7, 30)
    assert higher['wins'] == 1 and higher['pnl'] > 0
    assert evaluate(prices, rank, 1, 5, 30)['closes'] == 0


def test_signals_do_not_depend_on_future_bars():
    dates = pd.bdate_range('2024-01-01', periods=80).date
    names = ['AXISBANK.NS', 'ICICIBANK.NS', 'SBIN.NS']
    rg = np.random.default_rng(32)
    c = pd.DataFrame(100 + rg.normal(size=(80, 3)).cumsum(axis=0), index=dates, columns=names)
    p = dict(c=c, o=c.shift().fillna(100), h=c+2, l=c-2, v=(c*100).copy())
    actions = {'covered': {s: {'events': [{'date': '2024-04-01'}]} for s in names}}
    a = signals(p, actions)
    b = signals({k: v.iloc[:60] for k, v in p.items()}, actions)
    assert len(a) == 8
    for k in a:
        pd.testing.assert_frame_equal(a[k].iloc[:60], b[k])


def test_rejects_previously_studied_archive_dates():
    with pytest.raises(ValueError, match='overlap'):
        study({'end': date(2024, 12, 2).isoformat()})
