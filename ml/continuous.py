"""Offline-only candidate worker; input and output are in the research directory.

Fixed five-minute features and a 30-minute target. The paper-only subscriber
reads immutable publication snapshots. Scores are not probabilities.
"""
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import uuid

import numpy as np
import pandas as pd

STEP = 300
HORIZON = 6
WINDOW = 24
MIN_NEW = 500
MIN_ROWS = 2000
FEATURES = ['ret1', 'ret3', 'ret6', 'ret12', 'vol12', 'vol24', 'ema12', 'ema24', 'range', 'volume']


def panel(db, market, *, inference=False, now=None):
    now = int(time.time()) if now is None else now
    # The longest live rolling feature needs 24 bars plus the freshness window.
    # Keep inference independent of the growing historical fit dataset.
    cutoff = now - (4 * 3600 if inference else 60 * 86400)
    # Bound the NSE fit/inference working set without pruning any stored history.
    if market == 'nse':
        raw = pd.read_sql_query('''select * from (select symbol,ts,o,h,l,c,v from bars
                                where market=? and ts>=? order by ts desc,symbol limit 90000)
                                order by symbol,ts''', db, params=(market, cutoff))
    else:
        raw = pd.read_sql_query('select symbol,ts,o,h,l,c,v from bars where market=? and ts>=? order by symbol,ts',
                                db, params=(market, cutoff))
    parts = []
    for _, d in raw.groupby('symbol', sort=False):
        c = d.c
        for n in (1, 3, 6, 12):
            d[f'ret{n}'] = c.pct_change(n)
        for n in (12, 24):
            d[f'vol{n}'] = d.ret1.rolling(n).std()
            d[f'ema{n}'] = c / c.ewm(span=n, adjust=False, min_periods=n).mean() - 1
        d['range'] = (d.h - d.l) / c
        d['volume'] = np.log1p(d.v)
        d['target'] = d.ts + HORIZON * STEP
        # Observed close-to-close forecast; executable evaluation enters at next bar open.
        contiguous = d.ts - d.ts.shift(WINDOW) == WINDOW * STEP
        forward = d.ts.shift(-HORIZON) == d.target
        d['future'] = (c.shift(-HORIZON) / c - 1).where(forward)
        d['execution_return'] = (c.shift(-HORIZON) / d.o.shift(-1) - 1).where(forward)
        parts.append(d.loc[contiguous])
    return pd.concat(parts, ignore_index=True).sort_values('ts') if parts else pd.DataFrame()


def split(frame, last_test_end):
    times = frame.ts.unique()
    cut = max(last_test_end + STEP, int(times[int(len(times) * .8)]))
    return frame[frame.target < cut], frame[frame.ts >= cut]


def economics(pred, test, cost):
    # Fixed long-only policy, non-overlapping global slots, 5% of equity;
    # no fit or threshold selection against this holdout. Indicative costs.
    nav = high = 1.0
    drawdown = 0.0
    returns = []
    until = -1
    for (_, row), forecast in zip(test.iterrows(), pred):
        if row.ts < until or forecast <= cost:
            continue
        net = (1 + row.execution_return) * (1 - cost) - 1
        returns.append(net)
        nav *= 1 + .05 * net
        high = max(high, nav)
        drawdown = max(drawdown, 1 - nav / high)
        until = row.target
    losses = -sum(x for x in returns if x < 0)
    return dict(test_rows=len(test), mae=float(np.mean(np.abs(pred - test.future))),
                persistence_mae=float(np.mean(np.abs(test.future))),
                direction_accuracy=float(np.mean(np.sign(pred) == np.sign(test.future))),
                net_return=nav-1, drawdown_closed_trades=drawdown, trade_count=len(returns),
                profit_factor=sum(x for x in returns if x > 0) / losses if losses else None,
                cash_return=0, assumed_round_trip_cost=cost, costs_verified=False)


def model(name):
    if name == 'lightgbm':
        from lightgbm import LGBMRegressor
        return LGBMRegressor(n_estimators=80, max_depth=4, num_leaves=15, n_jobs=1, verbosity=-1, random_state=71)
    from catboost import CatBoostRegressor
    return CatBoostRegressor(iterations=80, depth=4, thread_count=1, verbose=False,
                             random_seed=71, allow_writing_files=False)


def train(db, home, market, data):
    import resource
    if data.empty:
        return 0
    trained = 0
    data = data.replace([np.inf, -np.inf], np.nan).dropna(subset=FEATURES + ['future','execution_return'])
    if len(data) < MIN_ROWS:
        print(market, 'insufficient labeled rows', len(data), flush=True)
        return 0
    for name in ('lightgbm', 'catboost'):
        previous = db.execute('select metadata from versions where market=? and model=? order by created desc,rowid desc limit 1', (market,name)).fetchone()
        previous_end = json.loads(previous[0])['test_end'] if previous else 0
        tr, te = split(data, previous_end)
        if len(tr) < MIN_ROWS or len(te) < MIN_NEW or len(data[data.ts > previous_end]) < MIN_NEW:
            print(market, name, 'insufficient new chronological holdout', len(tr), len(te), flush=True)
            continue
        m = model(name)
        m.fit(tr[FEATURES], tr.future)
        pred = m.predict(te[FEATURES])
        first = te[FEATURES].iloc[:1]
        durations = []
        for _ in range(25):
            start = time.perf_counter_ns()
            m.predict(first)
            durations.append((time.perf_counter_ns()-start)/1e6)
        cost = .009 if market == 'crypto' else .013
        meta = dict(economics(pred, te, cost), train_rows=len(tr), train_label_end=int(tr.target.max()),
                    test_start=int(te.ts.min()), test_end=int(te.target.max()),
                    infer_ms_p50=float(np.median(durations)), worker_peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    source='Kraken spot OHLC' if market == 'crypto' else 'Upstox V3 candles',
                    status='challenger', probability_calibrated=False, feature_schema=1)
        version = f'{market}-{name}-{uuid.uuid4().hex[:12]}'
        suffix = 'txt' if name == 'lightgbm' else 'cbm'
        path = home / f'{version}.{suffix}'
        tmp = path.with_suffix('.tmp')
        (m.booster_.save_model if name == 'lightgbm' else m.save_model)(str(tmp))
        os.replace(tmp, path)
        with db:
            db.execute('insert into versions values(?,?,?,?,?)', (version,name,market,int(time.time()),json.dumps(meta, allow_nan=False)))
        print(version, json.dumps(meta), flush=True)
        trained += 1
    return trained


def init_publications(db):
    db.execute('''create table if not exists paper_publications(id integer primary key autoincrement,
        model text not null, version text not null, symbol text not null, feature_ts integer not null,
        published real not null, expires real not null, anchor real not null, expected real not null,
        unique(version,symbol,feature_ts))''')


def save_prediction(db, version, market, symbol, ts, target, predicted, cost, *, publish_nse=False):
    if not np.isfinite(predicted):
        return
    decision = 'BUY' if predicted > cost else 'SELL' if predicted < -cost else 'HOLD'
    reason = f'Forecast {predicted:.4%} versus modeled round-trip friction {cost:.4%}; research only'
    inserted = db.execute('insert or ignore into predictions values(?,?,?,?,?,?,?,?,null)',
                          (version,market,symbol,ts,target,float(predicted),decision,reason))
    if inserted.rowcount and (market == 'crypto' or (market == 'nse' and publish_nse)):
        db.execute('''insert into paper_publications(model,version,symbol,feature_ts,published,expires,anchor,expected)
            select v.model,v.version,b.symbol,b.ts,?, ?,b.c,? from versions v, bars b
            where v.version=? and b.market=? and b.symbol=? and b.ts=? and b.c>0''',
                   (time.time(),target+STEP,float(predicted),version,market,symbol,ts))


def predict(db, home, market, data, *, publish_nse=False):
    if data.empty:
        return
    live = data.replace([np.inf, -np.inf], np.nan).dropna(subset=FEATURES).groupby('symbol').tail(1)
    now = int(time.time())
    live = live[(live.ts >= now-1200) & (live.target + STEP > now)]
    if live.empty:
        return
    for name in ('lightgbm','catboost'):
        row = db.execute('select version,metadata from versions where market=? and model=? order by created desc,rowid desc limit 1',(market,name)).fetchone()
        if not row:
            continue
        version, meta = row[0], json.loads(row[1])
        live_unseen = live[live.ts > meta['test_end']]
        if live_unseen.empty:
            continue
        if name == 'lightgbm':
            from lightgbm import Booster
            m = Booster(model_file=str(home / f'{version}.txt'))
            predicted = m.predict(live_unseen[FEATURES], num_threads=1)
        else:
            m = model(name)
            m.load_model(str(home / f'{version}.cbm'))
            predicted = m.predict(live_unseen[FEATURES])
        with db:
            for (_, r), value in zip(live_unseen.iterrows(), predicted):
                save_prediction(db,version,market,r.symbol,int(r.ts),int(r.target),value,meta['assumed_round_trip_cost'], publish_nse=publish_nse)


KRONOS_VERSION = 'kronos-mini-rolling-1'


def kronos_context(raw, now):
    """48 complete hourly bars ending at a recent 15-minute boundary."""
    if raw.empty:
        return None
    end = min(int(now), int(raw.ts.max())+STEP) // 900 * 900
    start = end-48*3600
    if not 0 <= now-end <= 900:
        return None
    raw = raw[(raw.ts >= start) & (raw.ts < end)].sort_values('ts')
    if not np.array_equal(raw.ts.to_numpy(), np.arange(start,end,STEP)):
        return None
    raw = raw.set_index(pd.to_datetime(raw.ts, unit='s', utc=True))
    groups = raw.resample('1h', origin=pd.Timestamp(start, unit='s', tz='UTC'))
    return end-STEP, groups.agg(dict(o='first',h='max',l='min',c='last',v='sum'))


def kronos(db):
    """Fixed Mini challenger; genuine Kraken OHLC only, no fine-tune."""
    raw = pd.read_sql_query("select ts,o,h,l,c,v from bars where market='crypto' and symbol='BTC/USD' order by ts desc limit 864", db)
    context = kronos_context(raw,time.time())
    if context is None:
        return
    t,hourly = context
    if db.execute('select 1 from predictions where version=? and ts=?',(KRONOS_VERSION,t)).fetchone():
        return
    from kronos_mlx import Kronos, KronosPredictor, KronosTokenizer
    m = KronosPredictor(Kronos.from_pretrained('NeoQuasar/Kronos-mini'),
                       KronosTokenizer.from_pretrained('NeoQuasar/Kronos-Tokenizer-2k'), max_context=128)
    start = time.perf_counter()
    x = pd.Series(hourly.index.tz_convert(None))
    y = pd.Series([x.iloc[-1]+pd.Timedelta(hours=1)])
    out = m.predict(hourly.rename(columns=dict(o='open',h='high',l='low',c='close',v='volume')).reset_index(drop=True),
                    x,y,pred_len=1,sample_count=1,verbose=False)
    with db:
        db.execute('insert or ignore into versions values(?,?,?,?,?)', (KRONOS_VERSION,'kronos-mlx','crypto',int(time.time()),json.dumps(dict(status='fixed challenger',source='Kraken spot OHLC',origin_stride_seconds=900,infer_ms_first=(time.perf_counter()-start)*1000))))
        save_prediction(db,KRONOS_VERSION,'crypto','BTC/USD',t,t+3600,out.close.iloc[-1]/hourly.c.iloc[-1]-1,.009)



def kronos_nse(db, now):
    """Frozen Mini comparator: exact five-minute NSE grid, six-step forecast."""
    version = 'nse-kronos-mini-5m-v1'
    end = int(now) // STEP * STEP
    # Read only the latest context. Prefer liquid instruments with genuine volume.
    raw = pd.read_sql_query("""select symbol,ts,o,h,l,c,v from bars where market='nse'
                            and ts>=? and ts<? order by symbol,ts""", db,
                            params=(end-24*STEP,end))
    candidates = []
    for symbol, group in raw.groupby('symbol', sort=False):
        if (np.array_equal(group.ts.to_numpy(), np.arange(end-24*STEP,end,STEP)) and
                not db.execute('select 1 from predictions where version=? and symbol=? and ts=?',
                               (version,symbol,end-STEP)).fetchone()):
            candidates.append((float((group.c*group.v).sum()),symbol,group))
    if not candidates:
        return
    _, symbol, group = max(candidates, key=lambda item: item[:2])
    from kronos_mlx import Kronos, KronosPredictor, KronosTokenizer
    predictor = KronosPredictor(Kronos.from_pretrained('NeoQuasar/Kronos-mini'),
                               KronosTokenizer.from_pretrained('NeoQuasar/Kronos-Tokenizer-2k'), max_context=128)
    # Input timestamps represent IST wall-clock session times for calendar features.
    ts = pd.to_datetime(group.ts, unit='s', utc=True).dt.tz_convert('Asia/Kolkata').dt.tz_localize(None)
    future = pd.Series(pd.date_range(ts.iloc[-1]+pd.Timedelta(minutes=5), periods=HORIZON, freq='5min'))
    out = predictor.predict(group.rename(columns=dict(o='open',h='high',l='low',c='close',v='volume')).reset_index(drop=True),
                            ts.reset_index(drop=True),future,pred_len=HORIZON,sample_count=1,verbose=False)
    with db:
        db.execute('insert or ignore into versions values(?,?,?,?,?)',
                   (version,'kronos-mlx','nse',int(now),json.dumps(dict(status='fixed challenger',
                    source='Upstox V3 candles',horizon_s=HORIZON*STEP,probability_calibrated=False))))
        save_prediction(db,version,'nse',symbol,end-STEP,end-STEP+HORIZON*STEP,
                        out.close.iloc[-1]/group.c.iloc[-1]-1,.013,publish_nse=True)

def settle(db):
    with db:
        db.execute('''update predictions as p set actual=(
            select 1.0*y.c/x.c-1 from bars x join bars y using(market,symbol)
            where x.market=p.market and x.symbol=p.symbol and x.ts=p.ts and y.ts=p.target
        ) where p.actual is null and p.target <= ?''', (int(time.time())-STEP,))


def compare(db, home):
    rows = db.execute('''select model, p.version, p.market,count(actual),avg(abs(actual-expected)),
       avg(abs(actual)), avg(case when actual*expected>0 then 1.0 else 0.0 end)
       from predictions p join versions v using(version) where actual is not null
       group by model,p.version,p.market''').fetchall()
    forward = []
    for model_name, version, market, count, mae, persistence, direction in rows:
        out = dict(model=model_name, version=version, market=market, samples=count, mae=mae,
                   persistence_mae=persistence, direction_accuracy=direction)
        # Forecasts alone are not evidence of a simulated fill or live P&L.
        out['live_return'] = None
        out['live_return_note'] = 'Forecast error only; see /api/intel/model-paper for version-attributed simulated execution.'
        forward.append(out)
    data = dict(observed_at=int(time.time()), champion='existing operational strategies (unchanged)',
                forward=forward, promotion='disabled; no automatic operational or experimental promotion')
    tmp = home/'comparison.tmp'
    tmp.write_text(json.dumps(data,allow_nan=False))
    os.replace(tmp, home/'comparison.json')


if __name__ == '__main__':
    import fcntl
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (120, 125))
    kind, path = sys.argv[1:]
    home = Path(path)
    # An earlier worker may survive an abrupt backend termination; never run two fits.
    peer = os.getenv('PAPERTRADE_PEER_WORKER_LOCK') if kind in ('nse-train','nse-evaluate') else None
    lock = Path(peer or home/'worker.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(11)
    with sqlite3.connect(home/'learning.db', timeout=15) as db:
        init_publications(db)
        if kind in ('nse-train', 'nse-evaluate'):
            data = panel(db, 'nse', inference=kind == 'nse-evaluate')
            if kind == 'nse-train':
                settle(db)
                if not train(db, home, 'nse', data):
                    sys.exit(10)
            else:
                predict(db, home, 'nse', data, publish_nse=True)
                try:
                    kronos_nse(db, time.time())
                except Exception as exc:
                    print('NSE Kronos unavailable:', type(exc).__name__, str(exc)[:150], flush=True)
                settle(db)
            compare(db, home)
        elif kind == 'train':
            if not sum(train(db, home, market, panel(db, market)) for market in ('crypto','nse')):
                sys.exit(10)
        else:
            if kind == 'evaluate':
                for market in ('crypto','nse'):
                    predict(db,home,market,panel(db,market))
                try:
                    kronos(db)
                except Exception as exc:
                    print('Optional Kronos unavailable:', type(exc).__name__, str(exc)[:150], flush=True)
            settle(db)
            compare(db,home)
