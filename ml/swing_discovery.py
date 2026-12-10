"""Read-only, fixed-rule cash/spot swing discovery. No execution integration."""
import argparse
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from urllib.request import urlopen
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from app.intel.nse_equity_costs import delivery_order

PAIRS = ('XBTUSD', 'ETHUSD', 'SOLUSD', 'XRPUSD', 'ADAUSD', 'DOGEUSD', 'LINKUSD',
         'LTCUSD', 'BCHUSD', 'DOTUSD', 'AVAXUSD', 'ATOMUSD')
# Illustrative static groupings, not an effective-dated sector membership feed.
GROUPS = ('AXISBANK HDFCBANK ICICIBANK SBIN', 'INFY TCS', 'DIVISLAB SUNPHARMA',
          'ADANIPOWER NTPC POWERGRID', 'ONGC RELIANCE', 'HINDUNILVR ITC TATACONSUM')
BASE = {'nse': 100_000, 'kraken': 1_000}
RULES = ('trend', 'relative', 'sector', 'breakout', 'residual_reversal', 'low_vol', 'event_proxy')
FRICTION = (10, 30, 60)  # round trip, in addition to explicit commissions/taxes


def download(path):
    archive = {}
    for pair in PAIRS:
        url = 'https://api.kraken.com/0/public/OHLC?' + urlencode(dict(pair=pair, interval=1440))
        with urlopen(url, timeout=15) as response:
            payload = json.load(response)
        if payload['error']:
            raise ValueError(f'Kraken rejected {pair}')
        rows, = (v for k, v in payload['result'].items() if k != 'last')
        archive[pair] = rows[:-1]  # official endpoint's last row is incomplete
    with path.open('x') as dest:
        json.dump(archive, dest)


def load(path, market):
    if market == 'kraken':
        data = json.loads(path.read_text())
        return pd.DataFrame([(s, int(t), float(o), float(h), float(l), float(c), float(v))
                             for s, rows in data.items() for t, o, h, l, c, _, v, _ in rows],
                            columns=['symbol', 'ts', 'o', 'h', 'l', 'c', 'v']).assign(
                                day=lambda x: pd.to_datetime(x.ts, unit='s', utc=True).dt.date)
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        bars = pd.read_sql_query("select symbol,ts,o,h,l,c,v from bars where source='upstox_v3' order by ts", db)
    local = pd.to_datetime(bars.ts, unit='s', utc=True).dt.tz_convert(ZoneInfo('Asia/Kolkata'))
    bars['day'] = local.dt.date
    bars['minute'] = local.dt.hour * 60 + local.dt.minute
    bars['on_grid'] = (bars.minute.between(555, 925) & (bars.minute % 5 == 0) & (local.dt.second == 0))
    grouped = bars.groupby(['day', 'symbol'], sort=True)
    daily = grouped.agg(o=('o','first'), h=('h','max'), l=('l','min'), c=('c','last'), v=('v','sum'),
                        unique=('minute','nunique'), on_grid=('on_grid','all'),
                        count=('minute','size'), ts=('ts','first')).reset_index()
    return daily[daily.on_grid & (daily['count'] == 75) & (daily.unique == 75)]


def panel(daily, market):
    if daily.duplicated(['day', 'symbol']).any() or not np.isfinite(daily[['o','h','l','c','v']]).all().all():
        raise ValueError('Invalid daily data')
    if ((daily[['o','h','l','c']] <= 0).any().any() or (daily.v < 0).any()
            or (daily.h < daily[['o','l','c']].max(axis=1)).any()
            or (daily.l > daily[['o','h','c']].min(axis=1)).any()):
        raise ValueError('Invalid OHLCV geometry')
    dates, names = daily.day.nunique(), daily.symbol.nunique()
    if len(daily) != dates * names:
        raise ValueError('Incomplete common panel; cannot skip sessions or fill missing prices')
    out = {f: daily.pivot(index='day', columns='symbol', values=f) for f in ['o','h','l','c','v']}
    units = out['c'].index
    if market == 'kraken' and any((b-a).days != 1 for a,b in zip(units[:-1], units[1:])):
        raise ValueError('Missing UTC crypto day')
    return out


def targets(p, market):
    c, h, v, o = (p[k] for k in ('c','h','v','o'))
    r = c.pct_change(fill_method=None)
    momentum = c / c.shift(21) - 1
    vol = r.rolling(21).std().replace(0, np.nan)
    residual = r.sub(r.mean(axis=1), axis=0).rolling(3).sum()
    benchmark = (1+r.mean(axis=1).fillna(0)).cumprod()
    regime = benchmark >= benchmark.rolling(63).mean()
    trend = c >= c.rolling(63).mean()
    out = {
        'trend': (momentum / vol).where(trend & (momentum > 0)),
        'relative': (c.shift(5) / c.shift(63) - 1).where(trend & regime.to_numpy()[:, None]),
        'breakout': (c / h.shift(1).rolling(40).max() - 1).where(
            (c > h.shift(1).rolling(40).max()) & (v > 1.25 * v.shift(1).rolling(20).median())),
        # Long-only residual reversal, not a market-neutral pairs trade.
        'residual_reversal': (-residual / vol).where(trend & (residual < -2 * vol)),
        'low_vol': (1 / vol).where(trend & regime.to_numpy()[:, None]),
        # Observable price/volume shock proxy, not an earnings or news event study.
        'event_proxy': (c / o - 1).where((o / c.shift(1) - 1 > 2 * vol) & (c > o)
                                        & (v > 2 * v.shift(1).rolling(20).median())),
    }
    if market == 'nse':
        sector = pd.DataFrame(np.nan, index=c.index, columns=c.columns)
        for group in GROUPS:
            names = sorted(set(c.columns) & {s+'.NS' for s in group.split()})
            if len(names) < 2:
                continue
            avg = momentum[names].mean(axis=1)
            sector[names] = momentum[names].mul(.25).add(avg, axis=0).where(avg > 0, axis=0)
        out['sector'] = sector.where(trend)
    return out


def fee(market, gross, side):
    return float(delivery_order(Decimal(str(gross)), side)) if market == 'nse' else gross * .004


def replay(p, signals, market, start, end, rule, bp):
    """Separate fold accounts, delayed open fills, terminal open liquidation for all books."""
    initial = cash = BASE[market]
    open_px = p['o'].to_numpy()
    close_px = p['c'].to_numpy()
    cost = bp / 20_000
    positions = {}
    profits, equity, deployed = [], [initial], []
    turns = fees = 0.
    buy_count = 0
    delay = 1 if market == 'nse' else 2  # crypto close and immediate next open coincide
    cadence = {'event_proxy': 5, 'residual_reversal': 5, 'breakout': 10}.get(rule, 20)
    slots = 5 if market == 'nse' else 4
    score = signals.to_numpy() if signals is not None else None

    def transaction(i, j, budget=None):
        nonlocal cash, turns, fees, buy_count
        sell = budget is None
        px = open_px[i, j] * (1-cost if sell else 1+cost)
        if sell:
            qty, basis = positions.pop(j)
        else:
            qty = (budget-fee(market, budget, 'BUY')) / px
            if market == 'nse':
                qty = int(qty)
            if qty <= 0:
                return
        gross = px * qty
        f = fee(market, gross, 'SELL' if sell else 'BUY')
        if not sell and gross + f > cash + 1e-8:
            return
        turns += gross
        fees += f
        if sell:
            cash += gross - f
            profits.append(gross-f-basis)
        else:
            cash -= gross + f
            positions[j] = qty, gross+f
            buy_count += 1

    for i in range(start, end+1):
        if i == end:
            for j in list(positions):
                transaction(i, j)
        elif rule.startswith('passive_') and i == start:
            chosen = (list(range(open_px.shape[1])) if rule == 'passive_equal' else
                      [p['o'].columns.get_loc('XBTUSD')])
            for j in chosen:
                transaction(i, j, initial/len(chosen))
        elif score is not None and (i-start) % cadence == 0:
            values = score[i-delay]
            ordered = sorted((j for j in range(len(values)) if np.isfinite(values[j])),
                             key=lambda j: (-values[j], j))
            # Keep incumbents inside the wider retention band to reduce turnover.
            retain = [j for j in positions if j in ordered[:slots+2]]
            chosen = (retain+[j for j in ordered if j not in retain])[:slots]
            for j in list(positions):
                if j not in chosen:
                    transaction(i, j)
            nav = cash + sum(open_px[i,j]*qty for j,(qty,_) in positions.items())
            for j in chosen:
                if j not in positions:
                    transaction(i, j, min(nav/slots, cash))
        invested = sum(close_px[i,j]*qty for j,(qty,_) in positions.items())
        equity.append(cash+invested)
        deployed.append(invested/equity[-1])
    a = np.array(equity)
    wins = int(sum(x > 0 for x in profits))
    loss = -sum(x for x in profits if x < 0)
    return dict(net=cash/initial-1, closes=len(profits), entries=buy_count, wins=wins,
                expectancy=float(np.mean(profits)) if profits else None,
                gross_wins=sum(x for x in profits if x > 0), gross_losses=loss,
                fees=fees, turnover=turns/initial, utilization=float(np.mean(deployed)),
                drawdown=float(max(1-a/np.maximum.accumulate(a))))


def study(daily, market, actions=None):
    p = panel(daily, market)
    scores = targets(p, market)
    # Exclude signals when a reported action is already in the feature window;
    # do not skip future executions or exclude positions using future events.
    if actions:
        for symbol, snapshot in actions['covered'].items():
            if symbol not in p['o']:
                continue
            for event in snapshot['events']:
                index = p['o'].index.searchsorted(pd.Timestamp(event['date']).date())
                for score in scores.values():
                    score.iloc[index:index+63, score.columns.get_loc(symbol)] = np.nan
    size = 25 if market == 'nse' else 90
    idx = p['o'].index
    starts = list(range(65, len(idx)-size+1, size))
    folds = []
    passive = ['passive_equal'] + (['passive_btc'] if market == 'kraken' else [])
    rules = [*scores, 'cash', *passive]
    for start in starts:
        end = start + size - 1
        folds.append(dict(start=str(idx[start]), end=str(idx[end]), runs={
            bp: {r: replay(p, scores.get(r), market, start, end, r, bp) for r in rules} for bp in FRICTION}))
    candidates = []
    for rule in scores:
        # Fixed acceptance criteria; later observation, coverage and venue risk checks still required.
        def wins(fold, bp):
            runs = fold['runs'][bp]
            return runs[rule]['net'] > max(0, *(runs[b]['net'] for b in passive))
        central = [x['runs'][30][rule] for x in folds]
        stressed = [x['runs'][60][rule] for x in folds]
        if (len(folds) >= 5 and sum(x['closes'] for x in central) >= 25
                and sum(wins(f, 30) for f in folds[:-2]) / (len(folds)-2) >= .75
                and all(wins(f, 60) for f in folds[-2:]) and sum(x['net'] for x in stressed) > 0):
            candidates.append(rule)
    continuous_passive = {bp: {r: replay(p, None, market, starts[0], starts[-1]+size-1, r, bp)
                               for r in passive} for bp in FRICTION} if starts else {}
    return dict(market=market, sessions=len(idx), days=[str(idx[0]), str(idx[-1])],
                symbols=len(p['o'].columns), folds=folds, retrospective_gate=candidates,
                continuous_passive=continuous_passive,
                action_symbols=len(actions['covered']) if actions else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('market', choices=BASE)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--actions', type=Path)
    parser.add_argument('--download', action='store_true')
    args = parser.parse_args()
    if args.download:
        if args.market != 'kraken' or args.archive.exists():
            parser.error('Download requires a new Kraken archive path')
        download(args.archive)
    actions = json.loads(args.actions.read_text()) if args.actions else None
    if args.market == 'nse' and not actions:
        parser.error('NSE research requires a corporate-action snapshot')
    result = study(load(args.archive, args.market), args.market, actions)
    result['archive_sha256'] = sha256(args.archive.read_bytes()).hexdigest()
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == '__main__':
    main()
