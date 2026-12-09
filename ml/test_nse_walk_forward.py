import pandas as pd

from nse_walk_forward import STEP, compare, prepare, replay


def session(day, symbol, gain=.004):
    start = int(pd.Timestamp(f'2026-11-{day:02d} 09:15', tz='Asia/Kolkata').timestamp())
    return [dict(symbol=symbol, ts=start + i * STEP, o=100 * (1 + gain)**i,
                 c=100 * (1 + gain)**i) for i in range(60)]


def test_replay_excludes_missing_bar_and_unfinished_exit():
    bars = pd.DataFrame(session(2, 'A'))
    start = int(bars.ts.iloc[0])
    end = start + 60 * STEP
    clean = prepare(bars, end)
    assert start + 6 * STEP in set(clean.ts)
    assert start + 6 * STEP not in set(prepare(bars.drop(index=10), end).ts)
    assert prepare(bars, start + 30 * STEP).empty
    nav, _, _, trades = replay(clean, .018, .013)
    assert len(trades) == 2
    assert nav > 1
    assert all(x > 0 for x in trades)


def test_walk_forward_keeps_holdout_sessions_separate_and_cash_can_win():
    bars = pd.DataFrame([r for day in range(2, 9) for r in session(day, 'A', 0)])
    result = compare(bars, int(bars.ts.max()) + STEP, train_days=2, test_days=2)
    assert result['holdout_sessions'] == 4
    assert all(x['train_end'] < x['test_start'] and x['threshold'] is None for x in result['folds'])
    assert all(x['trades'] == 0 and x['net_return'] == 0 for x in result['totals'].values())
