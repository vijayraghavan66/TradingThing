"""Read-only NSE momentum replay. Candle-based estimates, not executable fills."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

STEP = 300
HORIZON = 24 * STEP
LOOKBACK = 6 * STEP
COSTS = (.010, .013, .016)
THRESHOLDS = (.013, .018, .025)


def prepare(bars, as_of):
    bars = bars.sort_values(['symbol', 'ts']).copy()
    g = bars.groupby('symbol', sort=False)
    bars['signal'] = bars.c / g.c.shift(6) - 1
    bars['entry'] = bars.ts + STEP
    bars['exit'] = bars.ts + HORIZON + STEP  # exit close must have been observed
    bars['gross'] = g.c.shift(-24) / g.o.shift(-1) - 1
    bars['day'] = pd.to_datetime(bars.ts, unit='s', utc=True).dt.tz_convert('Asia/Kolkata').dt.strftime('%Y-%m-%d')
    geometry = ((bars.ts - g.ts.shift(6) == LOOKBACK) & (g.ts.shift(-24) - bars.ts == HORIZON)
                & (g.day.shift(6) == bars.day) & (g.day.shift(-24) == bars.day)
                & (bars.exit <= as_of) & np.isfinite(bars.signal) & np.isfinite(bars.gross))
    return bars.loc[geometry].sort_values(['ts', 'signal', 'symbol'], ascending=[True, False, True])


def replay(data, threshold, cost, nav=1., high=1.):
    until = 0
    drawdown = 0.
    trades = []
    for row in data.itertuples(index=False):
        if row.ts < until or row.signal < max(threshold, cost):
            continue
        net = (1 + row.gross) * (1 - cost) - 1
        nav *= 1 + .05 * net
        high = max(high, nav)
        drawdown = max(drawdown, 1 - nav / high)
        trades.append(net)
        until = row.exit
    return nav, high, drawdown, trades


def compare(bars, as_of, train_days=10, test_days=5):
    data = prepare(bars, as_of)
    # Use recorded session days including sessions without any eligible rows. Omit the
    # last observed day so a running session is not treated as a complete test day.
    days = sorted(pd.to_datetime(bars.loc[bars.ts + STEP <= as_of, 'ts'], unit='s', utc=True)
                  .dt.tz_convert('Asia/Kolkata').dt.strftime('%Y-%m-%d').unique())[:-1]
    folds = []
    results = {cost: [1., 1., 0., []] for cost in COSTS}
    # Predeclared fixed comparator: keep its holdout visible even when cash wins
    # parameter selection. Do not choose this threshold from the holdout results.
    fixed_results = {cost: [1., 1., 0., []] for cost in COSTS}
    for i in range(train_days, len(days) - test_days + 1, test_days):
        train = data[data.day.isin(days[i-train_days:i])]
        test = data[data.day.isin(days[i:i+test_days])]
        scores = [(replay(train, threshold, .013)[0], threshold) for threshold in THRESHOLDS]
        best_nav, threshold = max(scores)
        threshold = threshold if best_nav > 1 else float('inf')  # cash may win training
        fold = dict(train_start=days[i-train_days], train_end=days[i-1], test_start=days[i],
                    test_end=days[i+test_days-1], threshold=threshold if np.isfinite(threshold) else None,
                    training_net_by_threshold={t: nav - 1 for nav, t in scores},
                    symbols=int(test.symbol.nunique()), candidates=len(test), costs={}, fixed_costs={})
        for policy, cutoff, key in ((results, threshold, 'costs'), (fixed_results, .018, 'fixed_costs')):
            for cost, (nav, high, dd, trades) in policy.items():
                after, peak, drawdown, new = replay(test, cutoff, cost, nav, high)
                policy[cost] = [after, peak, max(dd, drawdown), trades + new]
                fold[key][cost] = dict(net_return=after/nav-1, trades=len(new))
        folds.append(fold)

    def summarize(policy):
        totals = {}
        for cost, (nav, _, dd, trades) in policy.items():
            losses = -sum(x for x in trades if x < 0)
            totals[cost] = dict(net_return=nav-1, cash_return=0., max_closed_drawdown=dd, trades=len(trades),
                                expectancy=float(np.mean(trades)) if trades else None,
                                profit_factor=sum(x for x in trades if x > 0)/losses if losses else None,
                                net_inr_per_day_on_100k=100_000*(nav-1)/(test_days*len(folds)) if folds else None)
        return totals

    return dict(bars=len(bars), symbols=int(bars.symbol.nunique()), recorded_sessions=len(days),
                holdout_sessions=len(folds)*test_days, folds=folds, totals=summarize(results),
                fixed_threshold=.018, fixed_totals=summarize(fixed_results))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database', type=Path)
    p.add_argument('--since', type=int, required=True)
    p.add_argument('--as-of', type=int, required=True)
    args = p.parse_args()
    with closing(sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        bars = pd.read_sql_query("select symbol,ts,o,c from bars where market='nse' and source='upstox_v3' "
                                 "and ts>=? and ts<=?", db, params=(args.since,args.as_of))
    print(json.dumps(compare(bars, args.as_of), allow_nan=False))


if __name__ == '__main__':
    main()
