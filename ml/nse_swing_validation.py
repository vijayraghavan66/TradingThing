"""Fixed NSE swing hypotheses; score only earlier, non-overlapping outcome windows."""
import argparse
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from app.core.market_calendar import _calendar
from swing_discovery import BASE, FRICTION, fee, panel
from swing_followup import hypotheses

FIRST_SEEN = date(2026, 4, 2)
BLOCK = 25
GROUPS = ('AXISBANK HDFCBANK ICICIBANK SBIN KOTAKBANK INDUSINDBK BANKBARODA CANBK',
          'INFY TCS TECHM HCLTECH WIPRO LTIM COFORGE PERSISTENT',
          'DIVISLAB SUNPHARMA CIPLA DRREDDY APOLLOHOSP AUROPHARMA MANKIND',
          'ADANIPOWER NTPC POWERGRID TATAPOWER JSWENERGY NHPC',
          'ONGC RELIANCE GAIL BPCL IOC', 'HINDUNILVR ITC TATACONSUM BRITANNIA NESTLEIND DABUR GODREJCP',
          'MARUTI EICHERMOT M&M BAJAJ-AUTO HEROMOTOCO TVSMOTOR',
          'TATASTEEL JSWSTEEL HINDALCO JINDALSTEL VEDL')


def read_archive(raw):
    if raw['source'] != 'Upstox V3 daily' or not raw['actions'] or raw['errors']:
        raise ValueError('Require complete daily and action responses')
    records = [(pd.Timestamp(t).tz_convert('Asia/Kolkata').date(), s, o, h, lo, c, v)
               for s, bars in raw['rows'].items() for t, o, h, lo, c, v, *_ in bars]
    daily = pd.DataFrame(records, columns=['day','symbol','o','h','l','c','v'])
    if not set(daily.symbol) <= raw['actions']['covered'].keys():
        raise ValueError('Missing action response')
    if (min(daily.day) < date.fromisoformat(raw['start']) or max(daily.day) > date.fromisoformat(raw['end'])):
        raise ValueError('Rows outside requested dates')
    present = set(daily.day)
    day = min(present)
    while day <= max(present):
        bounds, _ = _calendar(day)
        if bounds is not None and bool(bounds) != (day in present):
            raise ValueError(f'Daily panel disagrees with verified calendar on {day}')
        day += timedelta(days=1)
    return daily


def scores(p, actions):
    c,h,l,v = (p[x] for x in ('c','h','l','v'))
    m = c.pct_change(21, fill_method=None)
    returns = c.pct_change(fill_method=None)
    vol = returns.rolling(21).std().replace(0,np.nan)
    prior_high = h.shift().rolling(20).max()
    prior_volume = v.shift().rolling(20).median()
    width = ((h-l)/c).shift()
    trend = (m/vol).where(m>0)
    multi = hypotheses(p,'nse')['multi']  # unchanged 5/21/63 formula
    breadth = (c > c.rolling(63).mean()).mean(axis=1)
    regime = multi.where(breadth >= .60, axis=0)
    sector = c * np.nan
    for group in GROUPS:
        names = sorted(set(c) & {s+'.NS' for s in group.split()})
        if len(names) >= 2:
            peers = m[names].mean(axis=1)
            sector[names] = ((m[names].sub(peers,axis=0))/vol[names]).where(
                m[names].gt(peers,axis=0) & (m[names]>0)).where(peers>0,axis=0)
    out = dict(multi=multi.copy(), volume_trend=trend.where((c>prior_high)&(v>1.5*prior_volume)),
               contraction=trend.where((c>prior_high)&(width.rolling(5).mean()<.75*width.rolling(20).mean())),
               sector_relative=sector, regime_cash=regime, dynamic=multi.copy())
    for symbol in c:
        for event in actions['covered'][symbol]['events']:
            i = c.index.searchsorted(date.fromisoformat(event['date']))
            for matrix in out.values():
                matrix.iloc[i:i+63, matrix.columns.get_loc(symbol)] = np.nan
    return out


def replay(p, score, start, end, bp, *, dynamic=False, timed=None):
    """Closed-fold liquidation at final open. Decisions precede all fill prices."""
    c,o,h,l = (p[x].to_numpy() for x in ('c','o','h','l'))
    prev = np.vstack([c[:1],c[:-1]])
    tr = np.maximum(h-l,np.maximum(abs(h-prev),abs(l-prev)))
    atr = pd.DataFrame(tr).rolling(14).mean().to_numpy()
    raw = score.to_numpy() if score is not None else None
    cash = BASE['nse']; held = {}; closes = []; marks = [cash]; friction = bp/20_000
    fees = 0.

    def sell(j, px):
        nonlocal cash, fees
        qty, basis, _ = held.pop(j)
        gross = qty*px*(1-friction)
        f = fee('nse',gross,'SELL'); fees += f
        cash += gross-f
        closes.append(gross-f-basis)

    for i in range(start,end+1):
        if i == end:
            for j in list(held):
                sell(j,o[i,j])
        else:
            due = (i-start)%20 == 0 and raw is not None
            exited = set()
            if dynamic:
                for j,(qty,basis,peak) in list(held.items()):
                    peak = max(peak,c[i-1,j])
                    if (peak-c[i-1,j] > 3*atr[i-1,j]) or not np.isfinite(raw[i-1,j]):
                        sell(j,o[i,j]); exited.add(j)
                    else:
                        held[j] = qty,basis,peak
            if due or (dynamic and exited) or (raw is None and i == start):
                if raw is None:
                    slots = o.shape[1]; chosen = list(range(slots))
                else:
                    slots = 5
                    ordered = sorted((j for j in range(o.shape[1]) if j not in exited and np.isfinite(raw[i-1,j])),
                                     key=lambda j:(-raw[i-1,j],j))
                    retain = [j for j in held if not due or j in ordered[:slots+2]]
                    chosen = (retain+[j for j in ordered if j not in retain])[:slots]
                for j in list(held):
                    if j not in chosen:
                        sell(j,o[i,j])
                budget = (cash+sum(q*o[i,j] for j,(q,_,_) in held.items()))/slots
                for j in chosen:
                    if j in held:
                        continue
                    entry = o[i,j] if timed is None else timed[i,j]
                    if not np.isfinite(entry):
                        continue
                    available = min(cash,budget)
                    px = entry*(1+friction)
                    qty = int(max(0,available-fee('nse',available,'BUY'))/px)
                    if qty:
                        gross = qty*px
                        f = fee('nse',gross,'BUY')
                        if gross+f <= cash:
                            cash -= gross+f; fees += f
                            held[j] = qty,gross+f,entry
        marks.append(cash+sum(q*c[i,j] for j,(q,_,_) in held.items()))
    a = np.array(marks)
    return dict(net=cash/BASE['nse']-1, closes=len(closes), pnl=sum(closes), fees=fees,
                drawdown=float(max(1-a/np.maximum.accumulate(a))))


def timing_prices(path, p):
    """Use completed 09:15–09:40 bars; skip the boundary and fill at 09:50."""
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        bars = pd.read_sql_query("select symbol,ts,o,c from bars where source='upstox_v3'",db)
    local = pd.to_datetime(bars.ts,unit='s',utc=True).dt.tz_convert('Asia/Kolkata')
    bars['day'] = local.dt.date
    bars['minute'] = local.dt.hour*60+local.dt.minute
    bars = bars[local.dt.second.eq(0)&bars.minute.isin(range(555,591,5))]
    valid = bars.groupby(['day','symbol']).minute.transform('nunique').eq(8)
    bars = bars[valid].sort_values('minute')
    first = bars[bars.minute.eq(555)].pivot(index='day',columns='symbol',values='o')
    confirm = bars[bars.minute.eq(580)].pivot(index='day',columns='symbol',values='c')
    entry = bars[bars.minute.eq(590)].pivot(index='day',columns='symbol',values='o')
    return entry.where(confirm>first).reindex_like(p['o']).to_numpy(), set(entry.dropna().index)


def study(daily, actions, core, intraday=None):
    out = {}
    for name, subset in [('core',daily[daily.symbol.isin(core)]),
                         ('expansion',daily[~daily.symbol.isin(core)]),('combined',daily)]:
        p = panel(subset,'nse')
        ideas = scores(p,actions)
        last = p['o'].index.searchsorted(FIRST_SEEN)
        blocks = [(i,i+BLOCK-1) for i in range(65,last-BLOCK+1,BLOCK)]
        folds = []
        for start,end in blocks:
            folds.append(dict(first=str(p['c'].index[start]),last=str(p['c'].index[end]),results={
                bp:{**{k:replay(p,s,start,end,bp,dynamic=k=='dynamic') for k,s in ideas.items()},
                    'passive':replay(p,None,start,end,bp), 'cash':dict(net=0,closes=0,pnl=0,fees=0,drawdown=0)}
                for bp in FRICTION}))
        out[name] = dict(symbols=len(p['c'].columns),folds=folds, continuous_passive={
            bp:replay(p,None,blocks[0][0],blocks[-1][1],bp) for bp in FRICTION} if blocks else {})
        if name == 'core' and intraday is not None:
            timing, dates = timing_prices(intraday,p)
            matched = [(s,s+BLOCK-1) for s in range(last,len(p['c'])-BLOCK+1,BLOCK)
                       if set(p['c'].index[s:s+BLOCK]) <= dates]
            out['timing_overlap_only'] = [dict(first=str(p['c'].index[s]), last=str(p['c'].index[e]),
               opening=replay(p,ideas['multi'],s,e,30), confirmed=replay(p,ideas['multi'],s,e,30,timed=timing))
               for s,e in matched]
    return out


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument('archive',type=Path); a.add_argument('--intraday',type=Path)
    args = a.parse_args()
    data = args.archive.read_bytes(); raw = json.loads(data)
    print(json.dumps(dict(archive=sha256(data).hexdigest(),results=study(
        read_archive(raw),raw['actions'],raw['core'],args.intraday)),allow_nan=False,indent=2))


if __name__ == '__main__':
    main()
