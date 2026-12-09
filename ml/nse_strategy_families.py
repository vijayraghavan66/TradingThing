"""Read-only candle proxy: fixed intraday strategy families vs cash."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from nse_walk_forward import COSTS, STEP, replay

# Fixed before testing; scores are signals, not calibrated return estimates.
FAMILIES = {'momentum': .018, 'breakout': .006, 'vwap_trend': .014,
            'mean_reversion': .018, 'relative_strength': .018, 'regime_momentum': .018}


def study(bars, as_of, horizon=24):
    b = bars[bars.ts + STEP <= as_of].sort_values(['symbol','ts']).copy()
    b['day'] = pd.to_datetime(b.ts, unit='s', utc=True).dt.tz_convert('Asia/Kolkata').dt.strftime('%Y-%m-%d')
    g = b.groupby(['symbol','day'],sort=False)
    b['momentum'] = b.c / g.c.shift(6) - 1
    b['breakout'] = b.c / g.h.transform(lambda x: x.shift().rolling(12).max()) - 1
    typical = (b.h+b.l+b.c)/3
    b['vwap_trend'] = b.c / ((typical*b.v).groupby([b.symbol,b.day]).cumsum()/g.v.cumsum())-1
    b['mean_reversion'] = -b['momentum']
    market = b.groupby('ts').momentum.transform('median')
    b['relative_strength'] = b.momentum-market
    b['regime_momentum'] = b.momentum.where(market>0)
    b['gross'] = g.c.shift(-horizon)/g.o.shift(-1)-1
    b['exit'] = b.ts+(horizon+1)*STEP
    b = b[(g.ts.shift(-horizon)==b.ts+horizon*STEP)&(g.ts.shift(12)==b.ts-12*STEP)&np.isfinite(b.gross)]
    days = sorted(set(bars.loc[bars.ts+STEP<=as_of,'ts'].map(lambda t: pd.Timestamp(t,unit='s',tz='UTC').tz_convert('Asia/Kolkata').strftime('%Y-%m-%d'))))[:-1]
    folds = []
    for i in range(10,len(days)-4,5):
        train_days, test_days = days[i-10:i], days[i:i+5]
        report = {}
        for name, cutoff in FAMILIES.items():
            sample = b.rename(columns={name:'signal'}).dropna(subset=['signal']).sort_values(['ts','signal','symbol'],ascending=[True,False,True])
            train = sample[sample.day.isin(train_days)]
            test = sample[sample.day.isin(test_days)]
            training,_,_,trades = replay(train,cutoff,.013)
            report[name] = {'training_return':training-1,'training_trades':len(trades),'holdout':{}}
            for cost in COSTS:
                nav,_,dd,trades = replay(test,cutoff,cost)
                report[name]['holdout'][cost] = dict(net=nav-1, trades=len(trades), closed_drawdown=dd)
        winner = max(report,key=lambda name: report[name]['training_return'])
        folds.append(dict(train_days=train_days,test_days=test_days,cash_return=0,
                          training_selection=winner if report[winner]['training_return']>0 else 'cash',strategies=report))
    return dict(symbols=int(bars.symbol.nunique()),bars=len(bars),horizon_minutes=horizon*5,folds=folds)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('db',type=Path)
    p.add_argument('--since',type=int,required=True)
    p.add_argument('--as-of',type=int,required=True)
    a = p.parse_args()
    with closing(sqlite3.connect(a.db.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        bars = pd.read_sql_query("select symbol,ts,o,h,l,c,v from bars where market='nse' and source='upstox_v3' and ts between ? and ?",db,params=(a.since,a.as_of))
    print(json.dumps([study(bars,a.as_of,h) for h in (6,12,24,36)],allow_nan=False))


if __name__ == '__main__':
    main()
