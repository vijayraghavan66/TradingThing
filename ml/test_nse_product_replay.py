import pandas as pd
from pytest import approx

from nse_product_replay import STEP, after_cost, prepare, regular_sessions, run


def session(day):
    ts = int(pd.Timestamp(f'2026-12-{day:02d} 09:15', tz='Asia/Kolkata').timestamp())
    return [dict(symbol='A', ts=ts+i*STEP, o=100+i, c=100+i) for i in range(75)]


def test_intraday_respects_delay_gap_and_exit_cutoff():
    bars = pd.DataFrame(session(1))
    end = int(bars.ts.max())+STEP
    ready = prepare(bars, ['2026-12-01'], end, 6)
    first = ready.iloc[0]
    assert first.entry_at == first.ts + 2*STEP
    assert first.exit_at == first.entry_at + 6*STEP
    assert end - ready.exit_at.max() >= 15*60
    assert first.ts not in prepare(bars.drop(index=10), ['2026-12-01'], end, 6).ts.values


def test_multiday_keeps_missing_exchange_session():
    bars = pd.DataFrame([row for d in (1, 2, 4, 7, 8) for row in session(d)])
    end = int(bars.ts.max())+STEP
    sessions = regular_sessions(bars, end)
    assert '2026-12-03' in sessions
    assert prepare(bars, sessions, end, -1).empty


def test_costs_and_cash_baseline():
    assert after_cost(100, 100, 'delivery')[0] < after_cost(100, 100, 'intraday')[0] < 0
    frame = pd.DataFrame([dict(ts=0, symbol='A', momentum=.02, entry_at=2*STEP,
                               exit_at=8*STEP, entry_price=100, exit_price=100)])
    assert run(frame,'intraday','momentum',.03)['net_inr'] == 0
    assert run(frame,'intraday','momentum',.01)['net_inr'] == approx(after_cost(100,100,'intraday')[0])
