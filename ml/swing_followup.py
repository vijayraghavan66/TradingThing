"""Fixed supplemental swing hypotheses; read-only and never used by forward workers."""
import argparse
import json
from pathlib import Path

import numpy as np

from swing_discovery import FRICTION, load, panel, replay, targets


def hypotheses(prices, market):
    c = prices['c']
    original = targets(prices, market)
    returns = c.pct_change(fill_method=None)
    bench = (1 + returns.mean(axis=1).fillna(0)).cumprod()
    vol = returns.rolling(21).std().replace(0, np.nan)
    risk_on = bench > bench.rolling(63).mean()
    market_vol = vol.median(axis=1)
    vol_base = market_vol.shift(1).rolling(63, min_periods=40).median()
    usable = market_vol.notna() & vol_base.notna()
    calm = market_vol < vol_base
    # No threshold fit: choose trend in a rising, calm market; breakout in
    # a rising volatile market; otherwise hold cash, including missing context.
    adaptive = original['trend'].where(risk_on & usable & calm, axis=0).combine_first(
        original['breakout'].where(risk_on & usable & ~calm, axis=0))
    m5, m21, m63 = (c / c.shift(n) - 1 for n in (5, 21, 63))
    multi = ((m21 + m63) / vol).where((m5 > 0) & (m21 > 0) & (m63 > 0))
    out = {**{k: original[k] for k in ('trend', 'breakout')}, 'adaptive': adaptive, 'multi': multi}
    if market == 'nse':
        out['sector'] = original['sector']
    return out


def study(frame, market, actions=None):
    p = panel(frame, market)
    variants = hypotheses(p, market)
    if actions:
        for symbol, entry in actions['covered'].items():
            if symbol not in p['o']:
                continue
            for e in entry['events']:
                i = p['o'].index.searchsorted(np.datetime64(e['date']).astype(object))
                for scores in variants.values():
                    scores.iloc[i:i+63, scores.columns.get_loc(symbol)] = np.nan
    length = 25 if market == 'nse' else 90
    folds = []
    for start in range(65, len(p['o'])-length+1, length):
        end = start+length-1
        cases = {}
        for bp in FRICTION:
            runs = {name: replay(p, signal, market, start, end, name, bp)
                    for name, signal in variants.items()}
            runs.update({name: replay(p, None, market, start, end, name, bp)
                         for name in (('passive_equal',) if market == 'nse' else ('passive_equal', 'passive_btc'))})
            cases[bp] = {name: r['net'] for name, r in runs.items()}
            cases[bp]['cash'] = 0
            # Arithmetic sleeve blend is descriptive; not a capital-constrained trade replay.
            cases[bp]['trend_breakout_blend'] = (runs['trend']['net'] + runs['breakout']['net']) / 2
        folds.append(dict(start=str(p['c'].index[start]), end=str(p['c'].index[end]), cases=cases))
    summary = {bp: {k: dict(chained=float(np.prod([1+f['cases'][bp][k] for f in folds])-1),
                               positive=int(sum(f['cases'][bp][k]>0 for f in folds)))
                    for k in folds[0]['cases'][bp]} for bp in FRICTION} if folds else {}
    return dict(folds=folds, summary=summary, independent_confirmation=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('market', choices=('nse','kraken'))
    parser.add_argument('archive',type=Path)
    parser.add_argument('--actions',type=Path)
    args = parser.parse_args()
    if args.market == 'nse' and not args.actions:
        parser.error('Provide the NSE action snapshot')
    actions = json.loads(args.actions.read_text()) if args.actions else None
    print(json.dumps(study(load(args.archive,args.market),args.market,actions),allow_nan=False,indent=2))
