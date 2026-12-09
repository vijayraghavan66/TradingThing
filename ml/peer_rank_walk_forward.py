"""Independent peer-ranking research; no forecast publication or order execution."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

import numpy as np
import pandas as pd

STEP = 300
FEATURES = ['momentum', 'relative', 'reversal', 'vol', 'relative_volume', 'range_ratio', 'market', 'dispersion']


def prepare(bars, market, horizon, as_of, friction=1.):
    b = bars.sort_values(['symbol','ts']).copy()
    if b.duplicated(['symbol','ts']).any():
        raise ValueError('Duplicate bars')
    if horizon not in (6, 12, 24):
        raise ValueError('Unsupported horizon')
    local = pd.to_datetime(b.ts, unit='s', utc=True).dt.tz_convert('Asia/Kolkata' if market == 'nse' else 'UTC')
    b['day'] = local.dt.strftime('%Y-%m-%d')
    g = b.groupby(['symbol','day'], sort=False)
    # Immediate next open is not executable after observing the signal close. Skip it.
    b['entry'] = g.o.shift(-2)
    b['exit'] = g.c.shift(-(horizon+1))
    b['label_at'] = b.ts + (horizon+2)*STEP
    b['momentum'] = b.c / g.c.shift(12) - 1
    b['reversal'] = 1-b.c / g.c.shift(3)
    b['ret'] = b.c / g.c.shift(1) - 1
    b['vol'] = b.groupby(['symbol','day']).ret.transform(lambda x: x.rolling(12).std())
    b['relative_volume'] = b.v / g.v.transform(lambda x: x.shift().rolling(12).median())
    b['range_ratio'] = (b.h-b.l)/b.c
    # Crucial: calculate peer features before any future availability filter.
    b = b.loc[(b.ts-g.ts.shift(12) == 12*STEP)].copy()
    peers = b.groupby('ts').momentum
    b['market'] = peers.transform('median')
    b['dispersion'] = peers.transform('std')
    b['relative'] = b.momentum-b.market
    b = b.replace([np.inf,-np.inf],np.nan).dropna(subset=FEATURES)
    if market == 'nse':
        from nse_product_replay import BUDGET
        # A decision-time affordability screen, not a filter on the future open.
        # Leave headroom for cost and price movement; any later unavailable
        # outcome still makes the cohort incomplete.
        b = b.loc[b.c <= float(BUDGET) * .98].copy()
    b['cohort_size'] = b.groupby('ts').symbol.transform('size')
    b['gross'] = b.exit/b.entry-1
    future_ts = g.ts.shift(-(horizon+1)).loc[b.index]
    b = b.loc[(future_ts == b.label_at-STEP) & (b.label_at <= as_of) & (b.entry > 0) & (b.exit > 0)]
    b = b.replace([np.inf,-np.inf],np.nan).dropna(subset=FEATURES+['gross'])
    # Time cohorts don't overlap holding periods. Use hourly for 30 min,
    # two-hour buckets for 60 min, three-hour buckets for 120 min.
    b = b.loc[(b.ts + 19800*(market=='nse')) % ({6:3600,12:7200,24:10800}[horizon]) == 900].copy()
    if market == 'nse':
        from decimal import Decimal
        from nse_product_replay import after_cost
        net = [after_cost(x,y,'intraday',friction=Decimal(str(.001*friction))) for x,y in zip(b.entry,b.exit)]
        b['net'] = [r[0]/r[1] if r is not None else np.nan for r in net]
    else:
        # Existing Kraken fee + adverse slippage and a spread proxy, per side.
        adverse = .001 * friction
        b['net'] = (1+b.gross)*(1-adverse)*(1-.004)/((1+adverse)*(1+.004))-1
    b = b.dropna(subset=['net']).sort_values(['ts','symbol'])
    # Drop incomplete outcome cohorts instead of silently substituting other names.
    # This makes this a matched-outcome study, not a simulation of missing-data fills.
    size = b.groupby('ts').symbol.transform('size')
    return b.loc[(size >= 6) & (size == b.cohort_size)].copy()


def evaluate(frame, train_days, test_days):
    from lightgbm import LGBMRanker, LGBMRegressor
    from catboost import CatBoostRegressor
    days = sorted(frame.day.unique())
    opts = dict(n_estimators=70, max_depth=4, num_leaves=12, n_jobs=1, verbosity=-1, random_state=71)
    reports = []
    for i in range(train_days,len(days)-test_days+1,test_days):
        test = frame.loc[frame.day.isin(days[i:i+test_days])].copy()
        train = frame.loc[frame.day.isin(days[i-train_days:i]) & (frame.label_at < test.ts.min())]
        if len(train) < 100 or len(test) < 30:
            continue
        # Within-query net-return relevance only; ordinal bins are nonnegative
        # and have bounded gain. The queries are strictly contiguous by time.
        rel = np.minimum(4, (train.groupby('ts').net.rank(method='average', pct=True)*5).astype(int))
        ranker = LGBMRanker(**opts)
        ranker.fit(train[FEATURES], rel, group=train.groupby('ts', sort=False).size().tolist())
        out = {'rank': ranker.predict(test[FEATURES])}
        for name, model in (
            ('regression', LGBMRegressor(**opts)),
            ('quantile25', LGBMRegressor(**opts, objective='quantile', alpha=.25)),
            ('catboost', CatBoostRegressor(iterations=70, depth=4, thread_count=1, verbose=False,
                                          random_seed=71, allow_writing_files=False)),
        ):
            model.fit(train[FEATURES], train.net)
            out[name] = model.predict(test[FEATURES])
        out['ensemble'] = np.minimum(out['regression'],out['catboost'])
        for name, score in out.items():
            test[name] = score
        test['relative_strength'] = test.relative/test.vol.clip(lower=.0001)
        test['short_reversal'] = test.reversal
        test['volume_expansion'] = test.relative_volume*test.momentum
        # Separate selection from gating. Ranking scores are NOT net returns.
        results = {}
        reference = test.groupby('ts').gross.mean()
        for name in (*out,'relative_strength','short_reversal','volume_expansion'):
            top = test.sort_values(['ts',name,'symbol'],ascending=[True,False,True]).groupby('ts').head(3)
            gate = 'ensemble' if name == 'rank' else name
            take = top.loc[top[gate] > .001] if name in out else top.loc[top[name] > 0]
            # Equal 10% slots, no reinvestment, up to 30% gross exposure, rest cash.
            # Do not normalize away unused slots or ignore sessions with no trades.
            daily = (.1*take.groupby('day').net.sum()).reindex(days[i:i+test_days],fill_value=0)
            path = np.r_[1.,1+daily.cumsum().to_numpy()]
            edge = top.groupby('ts').gross.mean()-reference
            # Market regime proxy uses only the cohort's observed trailing returns.
            # Volatility cutoff is fit on the training cohorts, not on test outcomes.
            high_vol = train.groupby('ts').vol.median().median()
            regime = test.groupby('ts').agg(market=('market','first'), vol=('vol','median'))
            regime['label'] = np.where(regime.market >= 0, 'up', 'down') + np.where(regime.vol > high_vol, '_high_vol', '_low_vol')
            by_regime = {k: dict(cohorts=len(v), gross_alpha=float(v.mean()))
                         for k, v in edge.groupby(regime.label)}
            loss = -take.loc[take.net<0,'net'].sum()
            results[name] = dict(trades=len(take), net=float(daily.sum()),
                                 expectancy=float(take.net.mean()) if len(take) else None,
                                 profit_factor=float(take.loc[take.net>0,'net'].sum()/loss) if loss else None,
                                 top3_gross_alpha=float(edge.mean()), by_regime=by_regime,
                                 max_daily_closed_drawdown=float(np.max(1-path/np.maximum.accumulate(path))))
        reports.append(dict(train=[days[i-train_days],days[i-1]], test=[days[i],days[i+test_days-1]],
                            cohorts=test.ts.nunique(), train_rows=len(train),test_rows=len(test), symbols=test.symbol.nunique(),
                            cash=0., equal_peer_gross=float(reference.mean()), models=results))
    return reports


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database',type=Path)
    p.add_argument('--market',choices=('nse','crypto'),required=True)
    p.add_argument('--horizon',type=int,choices=(6,12,24),default=6)
    p.add_argument('--train-days',type=int,default=20)
    p.add_argument('--test-days',type=int,default=5)
    p.add_argument('--as-of',type=int,default=int(time.time()))
    p.add_argument('--friction',type=float,default=1.)
    p.add_argument('--action-screen',type=Path, help='NSE: exclude sessions with reported corporate actions; does not adjust prices')
    a = p.parse_args()
    if min(a.train_days,a.test_days) <= 0 or not .5 <= a.friction <= 5:
        p.error('Invalid research parameters')
    source = {'nse':'upstox_v3','crypto':'kraken_ohlc'}[a.market]
    with closing(sqlite3.connect(a.database.resolve().as_uri()+'?mode=ro',uri=True,timeout=4)) as db:
        bars = pd.read_sql_query('select symbol,ts,o,h,l,c,v from bars where market=? and source=? and ts+300<=?',db,
                                 params=(a.market,source,a.as_of))
    # Do not treat an in-progress market day as a full test day.
    tz = 'Asia/Kolkata' if a.market == 'nse' else 'UTC'
    local = pd.to_datetime(bars.ts,unit='s',utc=True).dt.tz_convert(tz)
    bars = bars[local.dt.date < pd.Timestamp(a.as_of,unit='s',tz='UTC').tz_convert(tz).date()]
    removed = None
    if a.action_screen:
        if a.market != 'nse':
            p.error('Corporate-action snapshot is NSE-only')
        snapshot = json.loads(a.action_screen.read_text())
        coverage = snapshot['covered']
        if set(bars.symbol) - coverage.keys():
            p.error('Corporate-action snapshot lacks a successful response for some symbols')
        events = {(symbol, e['date']) for symbol, meta in coverage.items() for e in meta['events']}
        omit = [key in events for key in zip(bars.symbol, local.loc[bars.index].dt.strftime('%Y-%m-%d'))]
        removed = sum(omit)
        bars = bars.loc[~np.array(omit, dtype=bool)]
    frame = prepare(bars,a.market,a.horizon,a.as_of,a.friction)
    print(json.dumps(dict(bars=len(bars), action_bars_excluded=removed, rows=len(frame), days=frame.day.nunique(),
                          folds=evaluate(frame,a.train_days,a.test_days)),allow_nan=False))


if __name__ == '__main__':
    main()
