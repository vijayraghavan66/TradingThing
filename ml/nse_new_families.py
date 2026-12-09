"""Fixed NSE equity VWAP pullback and volume-confirmed range expansion replays."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

import numpy as np
import pandas as pd

from nse_product_replay import STEP, prepare, regular_sessions, run

RULES = {'vwap_pullback': .006, 'volume_range_expansion': .003}


def study(bars, now):
    sessions = regular_sessions(bars, now)
    raw = bars.sort_values(['symbol', 'ts']).copy()
    local = pd.to_datetime(raw.ts, unit='s', utc=True).dt.tz_convert('Asia/Kolkata')
    raw['day'] = local.dt.strftime('%Y-%m-%d')
    group = raw.groupby(['symbol','day'], sort=False)
    regular = group.ts.transform('min').eq(raw.ts - ((local.dt.hour*60+local.dt.minute-555)//5)*STEP)
    count = group.c.cumcount()
    continuous = regular & group.ts.transform('min').eq(raw.ts-count*STEP)
    typical = (raw.h + raw.l + raw.c)/3
    vwap = (typical*raw.v).groupby([raw.symbol,raw.day]).cumsum()/group.v.cumsum()
    prior_high = group.h.transform(lambda x: x.shift().rolling(12).max())
    prior_volume = group.v.transform(lambda x: x.shift().rolling(12).median())
    raw['vwap_pullback'] = (vwap/raw.c-1).where(continuous & (count>=12) & raw.c.gt(raw.o))
    raw['volume_range_expansion'] = (raw.c/prior_high-1).where(continuous & raw.v.ge(2*prior_volume) & prior_volume.gt(0))
    out = []
    for horizon in (6, 12, 36):
        frame = prepare(raw[['symbol','ts','o','c']], sessions, now, horizon)
        frame = frame.merge(raw[['symbol','ts',*RULES]], on=['symbol','ts'], validate='one_to_one')
        for i in range(10, len(sessions)-4, 5):
            train, test = sessions[i-10:i], sessions[i:i+5]
            result = {}
            for family, threshold in RULES.items():
                result[family] = dict(training=run(frame[frame.day.isin(train)], 'intraday', family, threshold),
                                      held_out=run(frame[frame.day.isin(test)], 'intraday', family, threshold))
            winner = max(result, key=lambda f: result[f]['training']['net_inr'])
            out.append(dict(horizon_minutes=horizon*5, train=train, holdout=test, cash_inr=0,
                            training_selection=winner if result[winner]['training']['net_inr']>0 else 'cash', strategies=result))
    return dict(bars=len(bars), symbols=int(bars.symbol.nunique()), folds=out)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database', type=Path)
    p.add_argument('equity_roster', type=Path)
    args = p.parse_args()
    symbols = set(json.loads(args.equity_roster.read_text()))
    now = time.time()
    with closing(sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        bars = pd.read_sql_query("select symbol,ts,o,h,l,c,v from bars where market='nse' and source='upstox_v3' and ts+300<=?", db, params=(now,))
    print(json.dumps(study(bars[bars.symbol.isin(symbols)], now), allow_nan=False))


if __name__ == '__main__':
    main()
