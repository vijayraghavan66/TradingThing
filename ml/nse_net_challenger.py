"""Offline NSE net-P&L challengers. Never publishes forecasts or writes a ledger."""
from pathlib import Path
import argparse
from contextlib import closing
import json
import sqlite3

import numpy as np
import pandas as pd

from nse_product_replay import CAPITAL, STEP, after_cost, prepare, run, regular_sessions

FEATURES = ['momentum', 'relative', 'return_5m', 'volatility_30m']
BUFFER_INR = 10  # 10 bps of the maximum ₹10,000 ticket


def candidates(bars, as_of, hold, product):
    frame = prepare(bars, regular_sessions(bars, as_of), as_of, hold)
    raw = bars.sort_values(['symbol','ts']).copy()
    g = raw.groupby('symbol', sort=False)
    raw['return_5m'] = raw.c / g.c.shift(1) - 1
    raw['volatility_30m'] = raw.groupby('symbol').return_5m.transform(lambda x: x.rolling(6).std())
    frame = frame.merge(raw[['symbol','ts','return_5m','volatility_30m']], on=['symbol','ts'], validate='one_to_one')
    frame = frame.replace([np.inf,-np.inf],np.nan).dropna(subset=FEATURES)
    frame['net_label'] = [x[0] if (x := after_cost(a,b,product)) is not None else np.nan
                          for a,b in zip(frame.entry_price,frame.exit_price)]
    return frame.dropna(subset=['net_label'])


def assess(bars, as_of, hold, product):
    from lightgbm import LGBMRegressor
    from catboost import CatBoostRegressor
    frame = candidates(bars, as_of, hold, product)
    sessions = regular_sessions(bars, as_of)
    reports = []
    for i in range(10, len(sessions)-4, 5):
        train_days, test_days = sessions[i-10:i], sessions[i:i+5]
        train = frame[frame.day.isin(train_days) & frame.exit_day.isin(train_days)]
        test = frame[frame.day.isin(test_days) & frame.exit_day.isin(test_days)].copy()
        if len(train) < 500 or len(test) < 100:
            continue
        estimates = []
        scores = {}
        for name, regressor in (
            ('lightgbm', LGBMRegressor(n_estimators=80,max_depth=4,num_leaves=15,n_jobs=1,verbosity=-1,random_state=71)),
            ('catboost', CatBoostRegressor(iterations=80,depth=4,thread_count=1,verbose=False,random_seed=71,allow_writing_files=False)),
        ):
            regressor.fit(train[FEATURES], train.net_label)
            # Predict at decision time using only observed features. Labels use
            # later prices, whole-share sizing and full product-specific costs.
            estimates.append((name, regressor.predict(test[FEATURES])))
        estimates.append(('tree_consensus',np.minimum(estimates[0][1],estimates[1][1])))
        for name, pred in estimates:
            test['prediction'] = pred
            stats = run(test,product,'prediction',BUFFER_INR)
            scores[name] = dict(stats, mae_inr=float(np.mean(np.abs(pred-test.net_label))))
        baseline = run(test,product,'momentum',.018)
        reports.append(dict(train=train_days,test=test_days,train_rows=len(train),test_rows=len(test),
                            test_symbols=int(test.symbol.nunique()),cash_inr=0,capital_inr=CAPITAL,
                            momentum=baseline, zero_net_mae_inr=float(np.mean(np.abs(test.net_label))),models=scores))
    return reports


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database',type=Path)
    p.add_argument('equity_roster',type=Path)
    p.add_argument('--as-of',type=int,required=True)
    p.add_argument('--product',choices=('delivery','intraday'),default='intraday')
    p.add_argument('--bars-held',type=int,choices=(6,24,36),default=24)
    a = p.parse_args()
    symbols = set(json.loads(a.equity_roster.read_text()))
    if not symbols:
        p.error('Need a nonempty verified equity roster')
    with closing(sqlite3.connect(a.database.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        bars = pd.read_sql_query("select symbol,ts,o,c from bars where market='nse' and source='upstox_v3' and ts+300<=?",db,params=(a.as_of,))
    print(json.dumps(assess(bars[bars.symbol.isin(symbols)],a.as_of,a.bars_held,a.product), allow_nan=False))


if __name__ == '__main__':
    main()
