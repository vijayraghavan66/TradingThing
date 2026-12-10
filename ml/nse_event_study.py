"""Fixed NSE event rules on a reserved daily archive; research only, no broker I/O."""
import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from pandas import DataFrame

from nse_swing_validation import GROUPS, read_archive, replay
from swing_discovery import BASE, FRICTION, fee, panel

RESERVED_END = date(2024, 11, 30)  # ends before the preceding study's archive starts
WARMUP = 65
BLOCK = 40
HOLD = 5
SLOTS = 5


def signals(p, actions):
    o, h, low, close, v = (p[k] for k in ('o', 'h', 'l', 'c', 'v'))
    r = close.pct_change(fill_method=None)
    vol = r.shift().rolling(20).std().replace(0, np.nan)
    rv = v / v.shift().rolling(20).median().replace(0, np.nan)
    market = r.mean(axis=1)  # basket proxy, not an index
    width = (h-low) / close
    high = h.shift().rolling(20).max()
    gap = o / close.shift() - 1
    tape = close / o - 1
    m = close.pct_change(5, fill_method=None)
    perf = DataFrame(np.nan, index=close.index, columns=close.columns)
    leadership = perf.copy()
    weak_peers = DataFrame(False, index=close.index, columns=close.columns)
    for group in GROUPS:
        names = sorted(set(close.columns) & {s+'.NS' for s in group.split()})
        if len(names) < 3:
            continue
        for name in names:
            peers = [s for s in names if s != name]
            peer_return = r[peers].mean(axis=1)
            perf[name] = r[name] - peer_return
            weak_peers[name] = peer_return < 0
            sector = m[peers].mean(axis=1)
            rotation = sector.sub(m.mean(axis=1))
            leadership[name] = (m[name]/vol[name]).where(
                (rotation > 0) & (rotation.shift() <= 0) & (m[name] > sector) & (sector > 0))
    accumulating = (v.where(r > 0, 0).rolling(5).sum() > 1.5*v.where(r < 0, 0).rolling(5).sum())
    result = {
        'relative_volume': (r/vol).where((rv >= 2) & (r > vol)),
        'sector_leadership': leadership,
        'weak_sector_outperformance': (perf/vol).where((perf > vol) & (r > 0) & weak_peers).where(market < 0, axis=0),
        'consolidation_breakout': ((close/high-1)/vol).where((close > high) & (rv >= 1.5) &
            (width.shift().rolling(5).mean() < .75*width.shift().rolling(20).mean())),
        # Both gap signals require the session close; entry is never at that morning's open.
        'positive_gap_continuation': (tape/vol).where((gap > vol) & (tape > 0)),
        'negative_gap_reversal': (tape/vol).where((gap < -vol) & (tape > 0) & (close < close.shift())),
        'market_recovery_strength': (r.sub(market, axis=0)/vol).where(r.gt(market, axis=0)).where(
            (market > 0) & (market.shift().rolling(5).sum() < 0), axis=0),
        'accumulation_proxy': (m/vol).where(accumulating & (m > 0) & (rv >= 1.25)),
    }
    for symbol in close:
        for e in actions['covered'][symbol]['events']:
            # Suppress new signals after the effective date; never pre-screen using knowledge
            # of actions reported after the historical decision.
            d = date.fromisoformat(e['date'])
            if close.index[0] <= d <= close.index[-1]:
                i = close.index.searchsorted(d)
                for scores in result.values():
                    scores.iloc[i:i+WARMUP, scores.columns.get_loc(symbol)] = np.nan
    return result


def evaluate(p, score, start, end, bp):
    opens, closes = (p[k].to_numpy() for k in ('o', 'c'))
    values = score.to_numpy()
    cash = BASE['nse']; held = {}; pnl = []; marks = [cash]; friction = bp/20_000
    fees = 0.; exposure = []
    for i in range(start, end+1):
        exited = set()
        for j, (qty, cost, due) in list(held.items()):
            if due == i:
                gross = qty*opens[i,j]*(1-friction)
                charge = fee('nse',gross,'SELL'); fees += charge
                cash += gross-charge; pnl.append(gross-charge-cost)
                del held[j]; exited.add(j)
        if i+HOLD <= end:
            candidates = sorted((j for j, s in enumerate(values[i-1])
                                 if np.isfinite(s) and j not in held and j not in exited),
                                key=lambda j: (-values[i-1,j],j))
            # Prior close sizes the sleeves; next opening price is used only for affordability.
            budget = (cash+sum(q*closes[i-1,j] for j,(q,_,_) in held.items()))/SLOTS
            for j in candidates:
                if len(held) == SLOTS:
                    break
                px = opens[i,j]*(1+friction)
                cap = min(cash,budget)
                qty = int(max(0,cap-fee('nse',cap,'BUY'))/px) if cap > 0 else 0
                if qty == 0:
                    continue
                gross = qty*px
                charge = fee('nse',gross,'BUY')
                if gross+charge <= cap:
                    held[j] = qty,gross+charge,i+HOLD
                    cash -= gross+charge; fees += charge
        deployed = sum(q*closes[i,j] for j,(q,_,_) in held.items())
        marks.append(cash+deployed); exposure.append(deployed/marks[-1])
    if held:
        raise RuntimeError('fold ended with open holdings')
    a = np.asarray(marks)
    return dict(net=cash/BASE['nse']-1, closes=len(pnl), pnl=sum(pnl), fees=fees,
                wins=sum(int(x>0) for x in pnl), positive=sum(x for x in pnl if x>0),
                negative=-sum(x for x in pnl if x<0), exposure=float(np.mean(exposure)),
                drawdown=float(max(1-a/np.maximum.accumulate(a))))


def study(raw):
    if date.fromisoformat(raw['end']) > RESERVED_END:
        raise ValueError('outcome dates overlap prior archive')
    daily = read_archive(raw)
    p = panel(daily,'nse')
    scores = signals(p,raw['actions'])
    starts = list(range(WARMUP,len(p['c'])-BLOCK+1,BLOCK))
    if not starts:
        raise ValueError('no complete reserved blocks')
    return dict(symbols=len(p['c'].columns), sessions=len(p['c']), rows=len(daily), folds=[
        dict(first=str(p['c'].index[s]), last=str(p['c'].index[s+BLOCK-1]), results={
            bp:{**{k:evaluate(p,z,s,s+BLOCK-1,bp) for k,z in scores.items()},
                'passive':replay(p,None,s,s+BLOCK-1,bp), 'cash':dict(net=0)} for bp in FRICTION})
        for s in starts], continuous_passive={bp:replay(p,None,starts[0],starts[-1]+BLOCK-1,bp)
                                               for bp in FRICTION})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    args = parser.parse_args()
    data = args.archive.read_bytes()
    print(json.dumps(dict(archive=sha256(data).hexdigest(), results=study(json.loads(data))),
                     allow_nan=False,indent=2))
