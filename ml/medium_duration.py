"""Read-only, fixed-hypothesis Kraken candle study. Never imported by execution workers.

Nonoverlapping long-only opportunity labels, not a portfolio backtest or forward fills.
Inputs are completed official candles; next-bar execution is delayed a full extra bar.
No fitting, threshold search, queue inference, annualization or automatic deployment.
"""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from statistics import median

FEE = .004
HORIZONS = ((30,30), (30,120), (30,360), (240,720), (240,1440), (240,4320))


def net_return(buy, sell, friction):
    return sell*(1-friction)*(1-FEE)/(buy*(1+friction)*(1+FEE))-1


def summarize(labels):
    if not labels:
        return dict(labels=0, mean_net_bp=None, mean_stressed_net_bp=None, positive_fraction=None)
    net = [r['net'] for r in labels]
    return dict(labels=len(labels), entry_days=len({int(r['entry']//86400) for r in labels}),
                mean_net_bp=sum(net)/len(net)*10000, median_net_bp=median(net)*10000,
                mean_stressed_net_bp=sum(r['stress'] for r in labels)/len(labels)*10000,
                positive_fraction=sum(r>0 for r in net)/len(net),
                downside_10pct_bp=sorted(net)[int((len(net)-1)*.1)]*10000)


def study(archive):
    results = []
    for interval, horizon in HORIZONS:
        symbols = archive['intervals'][str(interval)]
        step, hold = interval*60, horizon//interval
        lookback = 7*86400//step
        observations = []
        inputs = {}
        for symbol, raw in symbols.items():
            rows = [(int(r[0]), *map(float,r[1:5]), float(r[6])) for r in raw]
            if not rows or any(
                not all(map(math.isfinite,r)) or r[0]%step or r[0]+step>archive['as_of']
                or not 0<r[3]<=min(r[1],r[4])<=max(r[1],r[4])<=r[2] or r[5]<0
                for r in rows):
                raise ValueError(f'Invalid/incomplete {interval}-minute candles for {symbol}')
            if any(b[0]<=a[0] for a,b in zip(rows,rows[1:])):
                raise ValueError(f'Unordered/duplicate candles for {symbol}')
            inputs[symbol] = dict(bars=len(rows), first=rows[0][0], last=rows[-1][0])
            i = lookback
            while i+2+hold < len(rows):
                end = i+2+hold
                window = rows[i-lookback:end+1]
                if any(b[0]-a[0]!=step for a,b in zip(window,window[1:])):
                    i += 1
                    continue
                previous_day = rows[i-86400//step][4]
                move = rows[i][4]/previous_day-1
                regime = rows[i][4] > sum(r[4] for r in rows[i-lookback+1:i+1])/lookback
                recent = rows[i-86400//step:i]
                breakout = rows[i][4] > max(r[2] for r in recent) and rows[i][5] > 1.5*median(r[5] for r in recent)
                buy, sell = rows[i+2][1], rows[end][1]
                observations.append(dict(symbol=symbol, entry=rows[i+2][0], exit=rows[end][0],
                    gross=sell/buy-1, net=net_return(buy,sell,.001), stress=net_return(buy,sell,.002),
                    momentum=move>.01 and regime, pullback=move<-.03 and regime, breakout=breakout))
                i = end  # No overlapping label windows within a symbol.
        if not observations:
            results.append(dict(horizon_minutes=horizon, inputs=inputs, verdict='insufficient_contiguous_data'))
            continue
        first = min(r['entry'] for r in observations)
        last = max(r['exit'] for r in observations)
        boundary = first+.6*(last-first)
        earlier = [r for r in observations if r['exit']<boundary]
        later = [r for r in observations if r['entry']>=boundary]
        cases = {}
        for name in ('always','momentum','pullback','breakout'):
            selected = lambda rows: rows if name=='always' else [r for r in rows if r[name]]
            cases[name] = dict(earlier=summarize(selected(earlier)), later=summarize(selected(later)))
        results.append(dict(horizon_minutes=horizon, inputs=inputs, first_entry=first, last_exit=last,
            diagnostic_boundary=boundary, purged=len(observations)-len(earlier)-len(later),
            all_labels=len(observations), mean_absolute_gross_bp=sum(abs(r['gross']) for r in observations)/len(observations)*10000,
            cost_covering_up_fraction=sum(r['net']>0 for r in observations)/len(observations), cases=cases))
    return dict(as_of=archive['as_of'], evaluated_at=datetime.now(timezone.utc).isoformat(),
        source=archive['source'], actual_trades=0, execution_enabled=False,
        assumptions='0.40% fee each side, 10 bp adverse friction each side; stress 20 bp each side. '
                    'OHLC open-price proxies, no observed spread/depth/market-impact validation.',
        limitation='Retrospective fixed-hypothesis diagnostics, not untouched confirmation or forward performance. '
                   'Labels across symbols share market regimes and are not independent. No portfolio capital constraints modeled.',
        break_even_gross_bp=((1+.001)*(1+FEE)/((1-.001)*(1-FEE))-1)*10000,
        results=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(study(json.loads(args.archive.read_text())),allow_nan=False,indent=2))
