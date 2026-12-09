"""Compare fixed NSE equity policies at actual order sizes; candle proxy only.

Run with PYTHONPATH=backend. Eligible symbols must be supplied from NSE equity
metadata (exclude funds and non-equity instruments). No paper ledger writes.
"""
import argparse
from contextlib import closing
from decimal import Decimal as D, ROUND_FLOOR, ROUND_UP
import json
import math
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from app.intel.nse_equity_costs import delivery_order, intraday_round_trip

STEP = 300
BUDGET = D('10000')
CAPITAL = 100_000
HALF_FRICTION = D('.001')  # 5 bps spread proxy + 5 bps slippage per side


def after_cost(buy, sell, product, friction=HALF_FRICTION):
    # The input represents candle prices, not quotes. Adverse rounding is to
    # paise, a monetary approximation rather than a listing tick simulation.
    entry = (D(str(buy)) * (1 + friction)).quantize(D('.01'), rounding=ROUND_UP)
    exit_ = (D(str(sell)) * (1 - friction)).quantize(D('.01'), rounding=ROUND_FLOOR)
    if min(entry, exit_) <= 0:
        return None
    qty = int(BUDGET // entry)
    while qty:
        bv, sv = qty * entry, qty * exit_
        buy_reserve = delivery_order(bv, 'BUY') if product == 'delivery' else min(D(20), bv * D('.001')) * D('1.18') + bv * D('.0001')
        if bv + buy_reserve <= BUDGET:
            fee = (delivery_order(bv, 'BUY') + delivery_order(sv, 'SELL') if product == 'delivery'
                   else intraday_round_trip(bv, sv))
            return float(sv - bv - fee), float(bv + buy_reserve)
        qty -= 1
    return None


def prepare(bars, sessions, as_of, hold):
    b = bars[(bars.ts % STEP == 0) & (bars.ts + STEP <= as_of) & np.isfinite(bars.o) & np.isfinite(bars.c)
             & (bars.o > 0) & (bars.c > 0)].sort_values(['symbol','ts']).copy()
    if b.duplicated(['symbol','ts']).any():
        raise ValueError('Duplicate candle timestamps')
    local = pd.to_datetime(b.ts, unit='s', utc=True).dt.tz_convert('Asia/Kolkata')
    b['day'] = local.dt.strftime('%Y-%m-%d')
    minute = local.dt.hour * 60 + local.dt.minute
    b = b[(minute >= 555) & (minute < 930) & b.day.isin(sessions)].copy()
    if hold in (6, 12, 24, 36):
        g = b.groupby(['symbol','day'], sort=False)
        b['momentum'] = b.c / g.c.shift(6) - 1
        # The signal candle has only just closed at ts + STEP. Allow one
        # whole bar for observation/selection; don't take that boundary's open.
        b['entry_price'], b['entry_at'] = g.o.shift(-2), g.ts.shift(-2)
        b['exit_price'], b['exit_at'] = g.c.shift(-(hold+1)), g.ts.shift(-(hold+1)) + STEP
        # A candle close is observed at the next boundary. Avoid final minutes
        # of the session rather than assume free broker square-off at the bell.
        exit_local = pd.to_datetime(b.exit_at, unit='s', utc=True).dt.tz_convert('Asia/Kolkata')
        ok = ((g.ts.shift(6) == b.ts - 6*STEP) & (b.entry_at == b.ts+2*STEP)
              & (b.exit_at == b.ts+(hold+2)*STEP) & (exit_local.dt.hour*60+exit_local.dt.minute <= 915))
        b['exit_day'] = b.day
    else:
        # Complete regular sessions only, and reindex against the common
        # market session list so missing sessions cannot shorten the horizon.
        days = b.groupby(['symbol','day'], sort=False).filter(lambda x: len(x) == 75)
        b = days.groupby(['symbol','day'], sort=False).agg(ts=('ts','last'), o=('o','first'), c=('c','last'), start=('ts','first')).reset_index()
        b = b.set_index(['symbol','day']).reindex(pd.MultiIndex.from_product([b.symbol.unique(), sessions], names=['symbol','day'])).reset_index()
        g = b.groupby('symbol', sort=False)
        b['momentum'] = b.c / g.c.shift(3) - 1
        b['entry_price'], b['entry_at'] = g.o.shift(-1), g.start.shift(-1)
        n = -hold
        b['exit_price'], b['exit_at'], b['exit_day'] = g.c.shift(-n), g.ts.shift(-n)+STEP, g.day.shift(-n)
        ok = g.c.transform(lambda x: x.notna().rolling(n+4).sum().shift(-n).eq(n+4))
    b = b[ok & np.isfinite(b.momentum) & (b.exit_at <= as_of)].copy()
    b['reversion'] = -b.momentum
    b['relative'] = b.momentum - b.groupby('ts').momentum.transform('median')
    return b


def run(frame, product, column, cutoff):
    net = peak = drawdown = gains = losses = 0.
    exposure_seconds = 0.
    trades = 0
    until = 0
    for r in frame.loc[frame[column] >= cutoff].sort_values(['ts',column,'symbol'], ascending=[True,False,True]).itertuples(index=False):
        if r.entry_at < until:
            continue
        trade = after_cost(r.entry_price, r.exit_price, product)
        if trade is None:
            continue
        pnl, cost = trade
        gains += max(pnl, 0)
        losses += max(-pnl, 0)
        net += pnl
        peak = max(peak, net)
        drawdown = max(drawdown, (peak-net)/(CAPITAL+peak))
        exposure_seconds += cost/CAPITAL*(r.exit_at-r.entry_at)
        trades += 1
        until = r.exit_at
    return dict(net_inr=round(net, 2), trades=trades, closed_drawdown=drawdown,
                expectancy_inr=round(net/trades, 2) if trades else None,
                profit_factor=gains/losses if losses else None, capital_weighted_hours=exposure_seconds/3600)


def regular_sessions(bars, as_of):
    from datetime import date, timedelta
    from app.core.market_calendar import SESSION_START, SESSION_END, _calendar

    complete = bars.loc[(bars.ts % STEP == 0) & (bars.ts + STEP <= as_of), 'ts']
    if complete.empty:
        return []
    local = pd.to_datetime(complete, unit='s', utc=True).dt.tz_convert('Asia/Kolkata')
    day, last = local.min().date(), local.max().date()
    days = []
    while day < last:
        bounds, _ = _calendar(day)
        if bounds is None:
            raise ValueError(f'Unverified exchange calendar: {date.isoformat(day)}')
        if bounds == ((SESSION_START, SESSION_END),):
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def study(bars, as_of):
    sessions = regular_sessions(bars, as_of)
    output = []
    for hold in (6, 24, 36, -1, -3):
        b = prepare(bars, sessions, as_of, hold)
        for product in ('intraday','delivery') if hold > 0 else ('delivery',):
            for i in range(10,len(sessions)-4,5):
                train, test = sessions[i-10:i],sessions[i:i+5]
                # Purge any trade whose exit belongs to a different fold.
                train_data = b[b.day.isin(train) & b.exit_day.isin(train)]
                test_data = b[b.day.isin(test) & b.exit_day.isin(test)]
                rules = [(s,t) for s in ('momentum','relative','reversion') for t in (.012,.018,.025)]
                scores = [(run(train_data,product,s,t)['net_inr'],s,t) for s,t in rules]
                best, family, threshold = max(scores)
                selected = run(test_data,product,family,threshold if best > 0 else math.inf)
                fixed = run(test_data,product,'momentum',.018)
                output.append(dict(product=product, bars_held=hold if hold > 0 else None, sessions_held=-hold if hold < 0 else None,
                    train=train, test=test, test_symbols=int(test_data.symbol.nunique()), cash_inr=0,
                    selection=[family,threshold] if best > 0 else ['cash'], training_best_inr=best,
                    selected=selected, fixed_momentum=fixed))
    return dict(bars=len(bars), symbols=int(bars.symbol.nunique()), sessions=len(sessions), comparisons=output)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database', type=Path)
    p.add_argument('equity_roster', type=Path, help='JSON list of symbols verified as equity (not ETF)')
    p.add_argument('--as-of', type=int, required=True)
    a = p.parse_args()
    symbols = set(json.loads(a.equity_roster.read_text()))
    if not symbols:
        p.error('Need a nonempty verified equity roster')
    with closing(sqlite3.connect(a.database.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        bars = pd.read_sql_query("select symbol,ts,o,c from bars where market='nse' and source='upstox_v3' and ts+300<=?",db,params=(a.as_of,))
    print(json.dumps(study(bars[bars.symbol.isin(symbols)], a.as_of), allow_nan=False))


if __name__ == '__main__':
    main()
