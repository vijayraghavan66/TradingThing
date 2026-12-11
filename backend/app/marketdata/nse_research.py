"""NSE short-duration research on genuine 1 Hz depth samples recorded by the NSE depth hub.

python -m app.marketdata.nse_research --db ".../nse_ticks.sqlite3" [--notional 50000]

Read-only. For each horizon (5s, 15s, 30s, 60s, 300s) and symbol:
* Non-overlapping labels: one observation per symbol per horizon window, chronological.
* Features at t only (book imbalance top level and 5-level, tbq/tsq imbalance, spread, momentum).
* Require exchange lag <=3 s and continuous <=2 s observations across feature/label intervals.
* Purged chronological holdout: training labels must settle before holdout begins.
* Long-only hypothetical taker opportunities: ask entry after 1 s, bid exit after horizon+1 s,
  whole shares, both legs fully covered by displayed top-level size, fees and a 5 bp buffer.
* These snapshots cannot establish queue priority, fill probability, hidden liquidity,
  intervening book changes or market impact. No result is an actual/executable trade.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from bisect import bisect_left
from collections import defaultdict
from decimal import Decimal

HORIZONS = (5, 15, 30, 60, 300)


def round_trip_cost_fraction(notional: float) -> float:
    try:
        from app.intel.nse_equity_costs import intraday_round_trip
    except ImportError:   # PaperTradingWebapp checkout: same published Upstox schedule, conservative
        def intraday_round_trip(b, s):
            brokerage = sum(min(Decimal(20), v * Decimal('.001')) for v in (b, s))
            taxable = brokerage + (b + s) * (Decimal('.0000307') + Decimal('.000001'))
            stt = ((b + s) / 2 * Decimal('.00025')).quantize(Decimal(1))
            return taxable * Decimal('1.18') + stt + b * Decimal('.00003')
    v = Decimal(str(notional))
    return float(intraday_round_trip(v, v) / v)


def bucket(x, cut):
    return 1 if x > cut else -1 if x < -cut else 0


def load(db):
    rows = defaultdict(list)
    for r in db.execute('select symbol,at,bid,ask,bid_qty,ask_qty,depth_bid5,depth_ask5,tbq,tsq,epoch '
                        ',exchange_ts from samples order by symbol,at'):
        rows[r[0]].append(r[1:])
    return rows


def study(samples, h, cost, notional=50_000):
    obs = []
    for sym, xs in samples.items():
        ts = [x[0] for x in xs]
        # Prefix sums reject gaps/stale observations anywhere inside an interval,
        # not merely at its endpoints.
        bad = [0]
        for i, x in enumerate(xs):
            valid = (all(v is not None and math.isfinite(v) for v in x)
                     and 0 <= x[0]-x[10] <= 3 and 0 < x[1] <= x[2]
                     and x[3] > 0 and x[4] > 0)
            discontinuous = i > 0 and (x[9] != xs[i-1][9] or not 0 < x[0]-xs[i-1][0] <= 2)
            bad.append(bad[-1] + int(not valid or discontinuous))
        nxt = 0.0
        for i, (at, bid, ask, bq, aq, db5, da5, tbq, tsq, ep, _) in enumerate(xs):
            if at < nxt or bid <= 0 or ask < bid:
                continue
            j = bisect_left(ts, at + h + 1)
            entry = bisect_left(ts, at + 1)
            if j >= len(xs) or xs[j][0] - (at + h + 1) > 2 or xs[j][9] != ep:
                continue
            k = bisect_left(ts, at - h)
            if k >= i or at - xs[k][0] > h + 2 or xs[k][9] != ep:
                continue
            if bad[j+1] != bad[k]:
                continue
            qty = math.floor(notional / xs[entry][2])
            if qty < 1 or xs[entry][4] < qty or xs[j][3] < qty:
                continue
            mid, mid1 = (bid + ask) / 2, (xs[j][1] + xs[j][2]) / 2
            mid0 = (xs[k][1] + xs[k][2]) / 2
            f = dict(obi=(bq - aq) / (bq + aq) if bq + aq else 0, obi5=(db5 - da5) / (db5 + da5) if db5 + da5 else 0,
                     tq=(tbq - tsq) / (tbq + tsq) if (tbq or 0) + (tsq or 0) else 0, mom=mid / mid0 - 1,
                     spread=(ask - bid) / mid)
            entry_gross, exit_gross = qty * xs[entry][2], qty * xs[j][1]
            fee_base = max(entry_gross, exit_gross)
            fees = max(cost, round_trip_cost_fraction(fee_base) * fee_base / entry_gross)
            obs.append((at, (bucket(f['obi5'], .3), bucket(f['tq'], .2), bucket(f['mom'], 5e-4 * math.sqrt(h / 60))),
                        mid1 / mid - 1, f['spread'], xs[j][0],
                        xs[j][1] / xs[entry][2] - 1 - fees, fees))
            nxt = xs[j][0]
    obs.sort()
    if len(obs) < 50:
        return dict(horizon_s=h, observations=len(obs), verdict='insufficient_data')
    cut = int(len(obs) * .6)
    train = defaultdict(list)
    train_count = 0
    boundary = obs[cut][0]
    for _, k, r, _, end, _, _ in obs[:cut]:
        if end < boundary:
            train[k].append(r)
            train_count += 1
    means = {k: sum(v) / len(v) for k, v in train.items() if len(v) >= 30}
    hold = [(means[k], r, s, net, fees) for _, k, r, s, _, net, fees in obs[cut:] if k in means]
    if not hold:
        return dict(horizon_s=h, observations=len(obs), verdict='no_state_with_30_train_obs')
    gross = [r if p > 0 else -r for p, r, _, _, _ in hold if r != 0]
    hits = sum(1 for g in gross if g > 0)
    mean = sum(gross) / len(gross) if gross else 0
    sd = math.sqrt(sum((g - mean) ** 2 for g in gross) / max(len(gross) - 1, 1)) if gross else 0
    traded = [net for p, _, spread, net, fees in hold if p > fees + spread + .0005]
    wins = [x for x in traded if x > 0]; losses = [-x for x in traded if x < 0]
    return dict(horizon_s=h, observations=len(obs), train=train_count, purged=cut-train_count, holdout=len(hold),
                last_training_label=max(o[4] for o in obs[:cut] if o[4] < boundary), holdout_start=boundary,
                holdout_accuracy=hits / len(gross) if gross else None,
                gross_edge_bp=mean * 1e4, gross_t=mean / (sd / math.sqrt(len(gross))) if sd else None,
                median_spread_bp=sorted(s for _, _, s, _, _ in hold)[len(hold) // 2] * 1e4, fees_bp=cost * 1e4,
                hypothetical_candidates=len(traded), actual_trades=0,
                net_expectancy_bp=(sum(traded) / len(traded) * 1e4) if traded else None,
                profit_factor=(sum(wins) / sum(losses)) if losses else None,
                verdict=('no_cost_beating_signal' if not traded else
                         'positive_net_holdout' if sum(traded) > 0 else 'negative_net_holdout'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True)
    ap.add_argument('--notional', type=float, default=50_000)
    a = ap.parse_args()
    if not math.isfinite(a.notional) or a.notional <= 0:
        ap.error('--notional must be a positive finite amount')
    db = sqlite3.connect(f'file:{a.db}?mode=ro', uri=True)
    cost = round_trip_cost_fraction(a.notional)
    samples = load(db)
    print(json.dumps(dict(notional_inr=a.notional, fee_round_trip_bp=cost * 1e4, symbols=len(samples),
                          execution_proof=False, queue_position_identifiable=False,
                          model='exploratory long-only delayed BBO taker proxy; no impact or queue model',
                          results=[study(samples, h, cost, a.notional) for h in HORIZONS]), indent=1))


if __name__ == '__main__':
    main()
