"""Multi-horizon microstructure paper experiments on the shared Kraken hub.

python -m app.experiments.scalper --state DIR [--hub http://127.0.0.1:8020]

Books (independent virtual capital, independent risk limits):
  scalp-5s, scalp-15s, scalp-30s, trade-1m, trade-5m   (order-flow edge, maker entry)
  intraday-momentum-5m, intraday-meanrev-5m            (5m momentum / reversal)

Each book scans all hub symbols each second (cross-sectional capital rotation:
only the best qualifying symbol is entered), posts a queue-aware maker bid,
manages the position with a volatility-adjusted trailing stop (adaptive profit
protection), exits via maker offer and falls back to a depth-walking taker exit
at the horizon deadline. Proceeds are reinvested by the next entry.

Learning: per-book online conditional-mean model over discretised order-book
imbalance / trade-flow / momentum states. Predictions are scored BEFORE their
outcome is known (prequential, strictly chronological holdout); a state is only
tradable once it has >= MIN_OBS resolved observations and its mean forward mid
return exceeds round-trip fees + spread + a safety buffer.

Strictly paper: no broker client is imported or reachable from this module.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import sqlite3
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

import signal

import httpx

from app.experiments.fills import MAKER_FEE, TAKER_FEE, RestingOrder, apply_trade, taker_fill

MICRO = 1_000_000
INITIAL_USD = 1_000.0
MIN_OBS = 200
BUFFER = 0.0005
MAX_QUOTE_AGE = 2.0
MAX_POSITION_FRACTION = 0.5
DAILY_LOSS_LIMIT = 0.03
KILL_DRAWDOWN = 0.10


@dataclass
class Spec:
    name: str
    horizon: int        # seconds
    family: str         # 'flow' | 'momentum' | 'meanrev'


SPECS = [Spec('scalp-5s', 5, 'flow'), Spec('scalp-15s', 15, 'flow'), Spec('scalp-30s', 30, 'flow'),
         Spec('trade-1m', 60, 'flow'), Spec('trade-5m', 300, 'flow'),
         Spec('intraday-momentum-5m', 300, 'momentum'), Spec('intraday-meanrev-5m', 300, 'meanrev'),
         # Lower-turnover additions (2026-12-10): same gate, costs, queue model and risk limits; longer
         # horizons so a ~0.7 % round trip is small relative to the typical move.
         Spec('swing-momentum-15m', 900, 'momentum'), Spec('swing-momentum-1h', 3600, 'momentum'),
         Spec('swing-meanrev-1h', 3600, 'meanrev')]


PROFILE = defaultdict(lambda: deque(maxlen=3000))   # stage -> seconds


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(len(xs) * q))] * 1000, 3) if xs else None


def gross_stats(g):
    """Pre-cost value of frozen predictions: mean sign(pred)*r, its t-stat, and the cost it would need to beat."""
    n, s, ss = g
    if n < 2:
        return dict(n=n, mean=None, t=None)
    mean = s / n
    var = max(ss / n - mean * mean, 0.0) * n / (n - 1)
    return dict(n=n, mean=mean, t=mean / math.sqrt(var / n) if var > 0 else None,
                round_trip_cost=MAKER_FEE + TAKER_FEE)


def bucket(x, cut):
    return 1 if x > cut else -1 if x < -cut else 0


class Features:
    """Rolling per-symbol microstructure features from 1 Hz book samples + trade prints."""

    def __init__(self):
        self.mids = defaultdict(lambda: deque(maxlen=900))      # (ts, mid)
        self.flow = defaultdict(lambda: deque(maxlen=20000))    # (ts, signed qty, qty)
        self.spreads = defaultdict(lambda: deque(maxlen=900))
        self.depth = defaultdict(lambda: deque(maxlen=900))
        self.depth_sum = defaultdict(float)
        self.minute_mids = defaultdict(lambda: deque(maxlen=1800))  # (ts, mid) ~30 h at 1/min
        self.cache = {}

    def on_book(self, b, now):
        bid, ask = b['bids'][0][0], b['asks'][0][0]
        self.mids[b['symbol']].append((now, (bid + ask) / 2))
        mm = self.minute_mids[b['symbol']]
        if not mm or now - mm[-1][0] >= 60:
            mm.append((now, (bid + ask) / 2))
        self.spreads[b['symbol']].append((ask - bid) / ((bid + ask) / 2))
        d, s = self.depth[b['symbol']], b['symbol']
        if len(d) == d.maxlen:
            self.depth_sum[s] -= d[0]
        v = sum(q * p for p, q in b['bids'][:5]) + sum(q * p for p, q in b['asks'][:5])
        d.append(v)
        self.depth_sum[s] += v

    def on_trade(self, t):
        s = 1 if t['side'] == 'buy' else -1
        self.flow[t['symbol']].append((t['received_ts'], s * t['qty'], t['qty']))

    def mid_at(self, sym, ts):
        mids = self.mids[sym]
        if mids and mids[0][0] <= ts:
            for t, m in reversed(mids):
                if t <= ts:
                    return m
            return None
        # Older than the 1 Hz window: last minute sample at or before ts (low-turnover horizons).
        for t, m in reversed(self.minute_mids[sym]):
            if t <= ts:
                return m if ts - t <= 120 else None   # never bridge a missing interval
        return None

    def vector(self, sym, b, h, now):
        """Cached per loop (cache cleared by caller each tick): books share identical inputs."""
        key = (sym, h)
        hit = self.cache.get(key)
        if hit is None:
            hit = self.cache[key] = self._vector(sym, b, h, now)
        return hit

    def _vector(self, sym, b, h, now):
        bq = sum(q for _, q in b['bids'][:5]); aq = sum(q for _, q in b['asks'][:5])
        obi = (bq - aq) / (bq + aq) if bq + aq else 0.0
        signed = total = 0.0
        for ts, sq, q in reversed(self.flow[sym]):
            if ts < now - h:
                break
            signed += sq; total += q
        flow = signed / total if total else 0.0
        mids = self.mids[sym]
        past = self.mid_at(sym, now - h)
        mom = (mids[-1][1] / past - 1) if past and mids else 0.0
        if past is None and h >= 900:
            # Low-turnover books: no momentum until a full horizon of history exists (no zero-fill).
            # Existing <=5m books keep their original behaviour unchanged.
            return dict(obi=obi, flow=0.0, mom=0.0, vol=None, liq=0.0, spread=None, trades=0.0)
        rets = [mids[i][1] / mids[i - 1][1] - 1 for i in range(max(1, len(mids) - 120), len(mids))]
        vol = math.sqrt(sum(r * r for r in rets) / len(rets)) if len(rets) > 10 else None
        depth_now = self.depth[sym][-1] if self.depth[sym] else 0
        depth_avg = self.depth_sum[sym] / len(self.depth[sym]) if self.depth[sym] else 0
        liq = depth_now / depth_avg - 1 if depth_avg else 0.0
        spread = self.spreads[sym][-1] if self.spreads[sym] else None
        return dict(obi=obi, flow=flow, mom=mom, vol=vol, liq=liq, spread=spread, trades=total)


class Learner:
    """Online conditional mean of forward mid return per discrete state; prequential scoring."""

    def __init__(self, h):
        self.h = h
        self.stats = defaultdict(lambda: [0, 0.0, 0.0])  # n, sum, sumsq
        self.pending = deque()
        self.oos = dict(n=0, hits=0, signal_n=0, signal_sum=0.0)
        self.gross = [0, 0.0, 0.0]   # n, sum, sumsq of sign(pred)*r (counted from 2026-12-10 deploy)
        self.next_obs = {}

    def key(self, spec, f):
        vol_cut = (f['vol'] or 1e-4) * math.sqrt(spec.horizon)
        if spec.family == 'flow':
            return (bucket(f['obi'], .3), bucket(f['flow'], .3), bucket(f['mom'], vol_cut * .5))
        return (bucket(f['mom'], vol_cut), bucket(f['flow'], .3), bucket(f['liq'], .2))

    def predict(self, k):
        n, s, _ = self.stats[k]
        return (s / n if n else None), n

    def observe(self, sym, k, mid, now, pred):
        """Non-overlapping labels: one observation per symbol per horizon, so each label window
        [t, t+h] is disjoint from the previous one for that symbol (no overlapping-label inflation)."""
        if now < self.next_obs.get(sym, 0.0):
            return False
        self.next_obs[sym] = now + self.h
        self.pending.append((now + self.h, sym, k, mid, pred))
        return True

    def resolve(self, features, now, cost):
        while self.pending and self.pending[0][0] <= now:
            due, sym, k, mid0, pred = self.pending.popleft()
            mid1 = features.mid_at(sym, due)
            if not mid1 or now - due > 5:   # missing observation: discard, never interpolate
                continue
            r = mid1 / mid0 - 1
            # pred was frozen at observation time from strictly earlier settled labels (prequential).
            st = self.stats[k]; st[0] += 1; st[1] += r; st[2] += r * r
            if pred is not None and r != 0:
                self.oos['n'] += 1
                self.oos['hits'] += (r > 0) == (pred > 0)
                # Pre-cost predictive value: return captured by trading the frozen prediction's sign.
                g = r if pred > 0 else -r
                self.gross[0] += 1; self.gross[1] += g; self.gross[2] += g * g
                if pred > cost:
                    self.oos['signal_n'] += 1; self.oos['signal_sum'] += r - cost


class Ledger:
    """SQLite ledger in integer micro-USD. Single writer enforced by flock."""

    def __init__(self, path: Path):
        self.cx = sqlite3.connect(path, isolation_level=None)
        self.cx.execute('pragma journal_mode=wal')
        self.cx.executescript('''
        create table if not exists books(name text primary key, cash integer not null, initial integer not null,
            realized integer not null default 0, fees integer not null default 0, peak integer not null,
            day text, day_start integer, halted text, created real not null);
        create table if not exists positions(book text primary key, symbol text, qty real, entry_px real,
            entry_fee integer, opened real, deadline real, high real, stop real, reason text);
        create table if not exists fills(id integer primary key, book text, symbol text, side text, qty real,
            price real, liquidity text, fee integer, notional integer, slippage integer, at real, purpose text,
            reason text, pnl integer, hold_s real, market_driven integer not null default 1);
        create table if not exists rejections(book text, reason text, n integer, primary key(book, reason));
        create table if not exists equity(book text, at integer, equity integer, primary key(book, at));
        create table if not exists learner(book text, state text, n integer, s real, ss real, primary key(book, state));
        -- v2: non-overlapping settled labels only. v1 (`learner`) used 1 Hz overlapping labels and is
        -- kept untouched for audit but never loaded into the gate.
        create table if not exists learner_v2(book text, state text, n integer, s real, ss real, primary key(book, state));
        create table if not exists learner_oos(book text primary key, n integer, hits integer, signal_n integer,
            signal_sum real, updated real);
        create table if not exists learner_gross(book text primary key, n integer, s real, ss real, since real);
        create table if not exists pending_orders(book text primary key, payload text not null);
        create table if not exists recovery_events(id integer primary key, at real not null,
            book text not null, reason text not null, detail text not null);
        ''')

    def save_learner(self, name, stats, oos=None, gross=None):
        owns_transaction = not self.cx.in_transaction
        if owns_transaction:
            self.cx.execute('begin')
        try:
            self.cx.executemany('insert or replace into learner_v2 values(?,?,?,?,?)',
                                [(name, json.dumps(list(k)), *v) for k, v in stats.items()])
            if oos is not None:
                self.cx.execute('insert or replace into learner_oos values(?,?,?,?,?,?)',
                                (name, oos['n'], oos['hits'], oos['signal_n'], oos['signal_sum'], time.time()))
            if gross is not None:
                self.cx.execute('''insert into learner_gross values(?,?,?,?,?) on conflict(book) do update
                                   set n=excluded.n, s=excluded.s, ss=excluded.ss''', (name, *gross, time.time()))
            if owns_transaction:
                self.cx.execute('commit')
        except BaseException:
            if owns_transaction:
                self.cx.execute('rollback')
            raise

    def load_learner(self, name, stats, oos=None, gross=None):
        for state, n, s, ss in self.cx.execute('select state,n,s,ss from learner_v2 where book=?', (name,)):
            stats[tuple(json.loads(state))] = [n, s, ss]
        if oos is not None:
            r = self.cx.execute('select n,hits,signal_n,signal_sum from learner_oos where book=?', (name,)).fetchone()
            if r:
                oos.update(n=r[0], hits=r[1], signal_n=r[2], signal_sum=r[3])
        if gross is not None:
            r = self.cx.execute('select n,s,ss from learner_gross where book=?', (name,)).fetchone()
            if r:
                gross[:] = list(r)

    def ensure(self, name):
        if not self.cx.execute('select 1 from books where name=?', (name,)).fetchone():
            c = int(INITIAL_USD * MICRO)
            self.cx.execute('insert into books(name,cash,initial,peak,created) values(?,?,?,?,?)', (name, c, c, c, time.time()))

    def book(self, name):
        r = self.cx.execute('select cash,initial,realized,fees,peak,day,day_start,halted from books where name=?', (name,)).fetchone()
        return dict(zip(('cash', 'initial', 'realized', 'fees', 'peak', 'day', 'day_start', 'halted'), r))

    def position(self, name):
        r = self.cx.execute('select symbol,qty,entry_px,entry_fee,opened,deadline,high,stop,reason from positions where book=?', (name,)).fetchone()
        return dict(zip(('symbol', 'qty', 'entry_px', 'entry_fee', 'opened', 'deadline', 'high', 'stop', 'reason'), r)) if r else None

    def save_order(self, name, order):
        if order:
            self.cx.execute('insert or replace into pending_orders values(?,?)',
                            (name, json.dumps(order.to_dict(), allow_nan=False)))
        else:
            self.cx.execute('delete from pending_orders where book=?', (name,))

    def reject(self, name, reason):
        self.cx.execute('insert into rejections values(?,?,1) on conflict(book,reason) do update set n=n+1', (name, reason))


class Book:
    def __init__(self, spec: Spec, ledger: Ledger):
        self.spec, self.ledger = spec, ledger
        self.learner = Learner(spec.horizon)
        self.order: RestingOrder | None = None
        self.events = deque(maxlen=60)
        self.last_obs = 0.0
        ledger.ensure(spec.name)
        ledger.load_learner(spec.name, self.learner.stats, self.learner.oos, self.learner.gross)

    def cost(self, spread):
        return MAKER_FEE + TAKER_FEE + (spread or 0) + BUFFER

    def event(self, now, action, reason, **detail):
        self.events.append(dict(at=now, action=action, reason=reason, model=self.spec.name, **detail))

    def equity(self, marks):
        b = self.ledger.book(self.spec.name)
        p = self.ledger.position(self.spec.name)
        val = b['cash'] / MICRO
        if p:
            val += p['qty'] * marks.get(p['symbol'], p['entry_px'])
        if self.order and self.order.purpose == 'entry':
            val += self.order.cost
        return val

    def record_fill(self, sym, side, qty, px, liq, ref_px, purpose, reason, now, pnl=None, hold=None):
        fee = qty * px * (MAKER_FEE if liq == 'maker' else TAKER_FEE)
        slip = abs(px - ref_px) * qty
        self.ledger.cx.execute('insert into fills(book,symbol,side,qty,price,liquidity,fee,notional,slippage,at,purpose,reason,pnl,hold_s)'
                               ' values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                               (self.spec.name, sym, side, qty, px, liq, round(fee * MICRO), round(qty * px * MICRO),
                                round(slip * MICRO), now, purpose, reason, None if pnl is None else round(pnl * MICRO), hold))
        self.event(now, 'BUY' if side == 'buy' else 'SELL', reason, symbol=sym, price=px, qty=qty, liquidity=liq, fee=round(fee, 6))
        return fee

    # ---- main step ---------------------------------------------------------
    def step(self, now, books, feats, trades, gap):
        name, L = self.spec.name, self.ledger
        marks = {s: (b['bids'][0][0] + b['asks'][0][0]) / 2 for s, b in books.items() if b['bids'] and b['asks']}
        # learning: observe every executable symbol once per second
        prof = PROFILE
        t = time.perf_counter()
        if now - self.last_obs >= 1:
            self.last_obs = now
            for s, b in books.items():
                if now < self.learner.next_obs.get(s, 0.0):
                    continue
                f = feats.vector(s, b, self.spec.horizon, now)
                if f['spread'] is None or f['vol'] is None:
                    continue
                k = self.learner.key(self.spec, f)
                pred, _ = self.learner.predict(k)
                self.learner.observe(s, k, marks[s], now, pred)
            self.learner.resolve(feats, now, self.cost(0))
        t1 = time.perf_counter(); prof['learn'].append(t1 - t)
        if gap and self.order:
            self.cancel(now, 'trade_stream_gap_queue_unknown')
        if self.order:
            self.work_order(now, books, trades)
        pos = L.position(name)
        if pos:
            self.manage(now, pos, books, feats)
        elif not self.order:
            self.scan(now, books, feats)
        t2 = time.perf_counter(); prof['decide_execute'].append(t2 - t1)
        self.risk(now, marks)
        prof['ledger'].append(time.perf_counter() - t2)

    def risk(self, now, marks):
        name = self.spec.name
        b = self.ledger.book(name)
        eq = self.equity(marks)
        day = time.strftime('%Y-%m-%d', time.gmtime(now))
        if b['day'] != day:
            self.ledger.cx.execute('update books set day=?, day_start=? where name=?', (day, round(eq * MICRO), name))
            if b['halted'] == 'daily_loss_limit':
                self.ledger.cx.execute('update books set halted=null where name=?', (name,))
            b = self.ledger.book(name)
        peak = max(b['peak'], round(eq * MICRO))
        self.ledger.cx.execute('update books set peak=? where name=?', (peak, name))
        if not b['halted']:
            if eq * MICRO < b['day_start'] * (1 - DAILY_LOSS_LIMIT):
                self.ledger.cx.execute("update books set halted='daily_loss_limit' where name=?", (name,))
                self.event(now, 'HALT', 'daily_loss_limit')
            elif eq * MICRO < peak * (1 - KILL_DRAWDOWN):
                self.ledger.cx.execute("update books set halted='max_drawdown_kill' where name=?", (name,))
                self.event(now, 'HALT', 'max_drawdown_kill')
        minute = int(now // 60) * 60
        self.ledger.cx.execute('insert or replace into equity values(?,?,?)', (name, minute, round(eq * MICRO)))

    def scan(self, now, books, feats):
        name, L = self.spec.name, self.ledger
        b = L.book(name)
        if b['halted']:
            return
        best = None
        for s, bk in books.items():
            f = feats.vector(s, bk, self.spec.horizon, now)
            if f['spread'] is None or f['vol'] is None:
                L.reject(name, 'insufficient_feature_history'); continue
            k = self.learner.key(self.spec, f)
            pred, n = self.learner.predict(k)
            if self.spec.family == 'meanrev' and k[0] != -1:
                continue
            if self.spec.family == 'momentum' and k[0] != 1:
                continue
            need = self.cost(f['spread'])
            if n < MIN_OBS:
                L.reject(name, 'state_under_sampled'); continue
            if pred is None or pred <= need:
                L.reject(name, 'edge_below_fees_spread_buffer'); continue
            if best is None or pred - need > best[0]:
                best = (pred - need, s, bk, f, k, pred)
        if not best:
            return
        _, s, bk, f, k, pred = best
        bid, bid_qty = bk['bids'][0]
        notional = b['cash'] / MICRO * MAX_POSITION_FRACTION
        qty = round(notional / bid, 8)
        if qty <= 0:
            return
        self.order = RestingOrder(s, 'buy', bid, qty, queue_ahead=bid_qty, placed_ts=now,
                                  expires_ts=now + max(self.spec.horizon / 2, 3), purpose='entry')
        L.cx.execute('update books set cash=cash-? where name=?', (round(qty * bid * MICRO), name))  # reserve
        self.event(now, 'ORDER', 'maker_bid_posted', symbol=s, price=bid, qty=qty, state=list(k),
                   predicted=round(pred, 6), queue_ahead=bid_qty)

    def work_order(self, now, books, trades):
        o = self.order
        for t in trades:
            apply_trade(o, t)
        if o.purpose == 'entry':
            if o.remaining <= 1e-12 or (now >= o.expires_ts and o.filled > 0):
                self.complete_entry(now, books)
            elif now >= o.expires_ts:
                self.cancel(now, 'entry_unfilled_queue_not_reached')
        else:
            if o.remaining <= 1e-12:
                self.complete_exit(now, 'maker', o.price, o.qty, o.cost, books, 'take_profit_maker')

    def complete_entry(self, now, books):
        o, name, L = self.order, self.spec.name, self.ledger
        opened = o.last_fill_ts if o.last_fill_ts is not None else now
        unused = (o.qty - o.filled) * o.price
        fee = self.record_fill(o.symbol, 'buy', o.filled, o.price, 'maker', o.price, 'entry', 'flow_edge', opened)
        L.cx.execute('update books set cash=cash+?-?, fees=fees+? where name=?',
                     (round(unused * MICRO), round(fee * MICRO), round(fee * MICRO), name))
        stop = o.price * (1 - self.stop_width(books.get(o.symbol)))
        L.cx.execute('insert into positions values(?,?,?,?,?,?,?,?,?,?)',
                     (name, o.symbol, o.filled, o.price, round(fee * MICRO), opened, opened + self.spec.horizon, o.price, stop, 'flow_edge'))
        self.order = None

    def stop_width(self, book):
        return 0.004 if self.spec.horizon < 60 else 0.008

    def cancel(self, now, reason):
        o = self.order
        if o.purpose == 'entry':
            if o.filled > 0:
                self.complete_entry(now, {})
            else:
                self.ledger.cx.execute('update books set cash=cash+? where name=?', (round(o.qty * o.price * MICRO), self.spec.name))
            self.ledger.reject(self.spec.name, reason)
        elif o.filled > 0:
            self.complete_exit(o.last_fill_ts if o.last_fill_ts is not None else now,
                               'maker', o.price, o.filled, o.cost, {}, reason)
        self.event(now, 'CANCEL', reason, symbol=o.symbol)
        self.order = None

    def manage(self, now, pos, books, feats):
        bk = books.get(pos['symbol'])
        if not bk:
            return  # no executable quote: hold, never mark-to-stale for execution
        bid, ask = bk['bids'][0][0], bk['asks'][0][0]
        mid = (bid + ask) / 2
        f = feats.vector(pos['symbol'], bk, self.spec.horizon, now)
        vol = (f['vol'] or 1e-4) * math.sqrt(max(self.spec.horizon, 1))
        high = max(pos['high'], mid)
        stop = max(pos['stop'], high * (1 - max(3 * vol, 0.0015)))  # volatility-adjusted trail
        self.ledger.cx.execute('update positions set high=?, stop=? where book=?', (high, stop, self.spec.name))
        reason = None
        if mid <= stop:
            reason = 'trailing_stop' if high > pos['entry_px'] else 'stop_loss'
        elif now >= pos['deadline']:
            reason = 'horizon_expired'
        elif self.spec.family == 'flow' and f['obi'] < -0.5 and f['flow'] < -0.5:
            reason = 'order_flow_deteriorated'
        if reason:
            if self.order:
                self.order = None
            fill = taker_fill(bk, 'sell', pos['qty'])
            if fill is None:
                self.ledger.reject(self.spec.name, 'exit_depth_insufficient')
                return
            self.complete_exit(now, 'taker', fill[0], pos['qty'], fill[0] * pos['qty'], books, reason, ref=bid)
        elif not self.order and mid > pos['entry_px'] * (1 + MAKER_FEE * 2 + 0.0005):
            self.order = RestingOrder(pos['symbol'], 'sell', ask, pos['qty'], queue_ahead=bk['asks'][0][1],
                                      placed_ts=now, expires_ts=pos['deadline'], purpose='exit')
            self.event(now, 'ORDER', 'maker_offer_posted', symbol=pos['symbol'], price=ask)

    def complete_exit(self, now, liq, px, qty, proceeds, books, reason, ref=None):
        name, L = self.spec.name, self.ledger
        pos = L.position(name)
        fee = self.record_fill(pos['symbol'], 'sell', qty, px, liq, ref or px, 'exit', reason, now)
        allocated_fee = round(pos['entry_fee'] * qty / pos['qty'])
        pnl = proceeds - fee - qty * pos['entry_px'] - allocated_fee / MICRO
        L.cx.execute('update fills set pnl=?, hold_s=? where id=(select max(id) from fills where book=?)',
                     (round(pnl * MICRO), now - pos['opened'], name))
        L.cx.execute('update books set cash=cash+?, fees=fees+?, realized=realized+? where name=?',
                     (round((proceeds - fee) * MICRO), round(fee * MICRO), round(pnl * MICRO), name))
        remaining = pos['qty'] - qty
        if remaining > 1e-12:
            L.cx.execute('update positions set qty=?, entry_fee=? where book=?',
                         (remaining, pos['entry_fee']-allocated_fee, name))
        else:
            L.cx.execute('delete from positions where book=?', (name,))
        self.order = None

    def learning_progress(self, books, feats, now):
        """Live gate state for the dashboard, computed from the same inputs the scanner uses."""
        oos = self.learner.oos
        best = None
        for s, bk in books.items():
            f = feats.vector(s, bk, self.spec.horizon, now)
            if f['spread'] is None or f['vol'] is None:
                continue
            k = self.learner.key(self.spec, f)
            pred, n = self.learner.predict(k)
            net = None if pred is None else pred - self.cost(f['spread'])
            cand = dict(symbol=s, state=list(k), observations=n, expected_net=net)
            if best is None or (n, net or -1) > (best['observations'], best['expected_net'] or -1):
                best = cand
        rej = self.ledger.cx.execute('select reason,n from rejections where book=? order by n desc limit 5',
                                     (self.spec.name,)).fetchall()
        eligible = bool(best and best['observations'] >= MIN_OBS and (best['expected_net'] or 0) > 0)
        return dict(required=MIN_OBS, label='non_overlapping_settled',
                    observations_total=sum(v[0] for v in self.learner.stats.values()),
                    states=len(self.learner.stats),
                    states_ready=sum(1 for v in self.learner.stats.values() if v[0] >= MIN_OBS),
                    accuracy=oos['hits'] / oos['n'] if oos['n'] else None, scored=oos['n'],
                    signal_trades=oos['signal_n'],
                    signal_net_mean=oos['signal_sum'] / oos['signal_n'] if oos['signal_n'] else None,
                    pending_labels=len(self.learner.pending),
                    gross=gross_stats(self.learner.gross),
                    best_current=best, entry_eligible=eligible,
                    rejections=[dict(reason=r, n=n) for r, n in rej])

    def status(self, marks):
        b = self.ledger.book(self.spec.name)
        p = self.ledger.position(self.spec.name)
        eq = self.equity(marks)
        return dict(model=self.spec.name, cash=b['cash'], initial_capital=b['initial'], equity=round(eq * MICRO),
                    realized=b['realized'], fees=b['fees'], halted=b['halted'], created=None,
                    positions=[p] if p else [], pending=self.order.to_dict() if self.order else None)


def recover_orders(ledger, books, now, reason):
    """Settle only already observed partial fills; queue priority never survives a gap."""
    for bk in books:
        if bk.order is None:
            row = ledger.cx.execute('select payload from pending_orders where book=?', (bk.spec.name,)).fetchone()
            if row:
                bk.order = RestingOrder(**json.loads(row[0]))
        if bk.order:
            detail = bk.order.to_dict()
            bk.cancel(now, reason)
            ledger.cx.execute('insert into recovery_events(at,book,reason,detail) values(?,?,?,?)',
                              (now, bk.spec.name, reason, json.dumps(detail, allow_nan=False)))
        ledger.save_order(bk.spec.name, None)


def run(state: Path, hub: str):
    state.mkdir(parents=True, exist_ok=True)
    lock = open(state / 'writer.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)   # exclusive ledger writer or crash
    ledger = Ledger(state / 'ledger.sqlite3')
    books = [Book(s, ledger) for s in SPECS]
    ledger.cx.execute('begin')
    try:
        recover_orders(ledger, books, time.time(), 'restart_queue_unknown')
        # Also release legacy pre-journal reservations; existing positions/learning are retained.
        for bk in books:
            ledger.cx.execute('''update books set cash = initial + realized
                 - coalesce((select round(qty*entry_px*1000000) + entry_fee from positions where book=books.name),0)
                 where name=?''', (bk.spec.name,))
        ledger.cx.execute('commit')
    except BaseException:
        ledger.cx.execute('rollback')
        raise
    feats = Features()
    client = httpx.Client(base_url=hub, timeout=2)
    ledger.cx.execute('pragma synchronous=full')
    cursor, last_status, error, gaps = 0, 0.0, None, 0
    loop_ms = deque(maxlen=600)
    paused: set = set()
    use_tick = True
    last_tick = time.time()

    stopping = []
    # Controlled restart: flag only (never write mid-transaction); the loop persists learning and exits.
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(1))
    while True:
        if stopping:
            ledger.cx.execute('begin')
            try:
                recover_orders(ledger, books, time.time(), 'shutdown_queue_unknown')
                ledger.cx.execute('commit')
            except BaseException:
                ledger.cx.execute('rollback')
                raise
            for bk in books:
                ledger.save_learner(bk.spec.name, bk.learner.stats, bk.learner.oos, bk.learner.gross)
            raise SystemExit(0)
        t0 = time.time()
        resumed = t0 - last_tick > 5
        if resumed:
            ledger.cx.execute('begin')
            try:
                recover_orders(ledger, books, t0, 'wake_or_loop_gap_queue_unknown')
                ledger.cx.execute('commit')
            except BaseException:
                ledger.cx.execute('rollback')
                raise
            feats = Features()
            cursor = 0
            for bk in books:
                bk.learner.pending.clear()
                bk.learner.next_obs.clear()
        feats.cache.clear()
        try:
            snap = tr = None
            if use_tick:
                r = client.get('/tick', params=dict(levels=10, after=cursor))
                if r.status_code == 404:
                    use_tick = False      # older hub: fall back to two requests
                else:
                    snap = tr = r.raise_for_status().json()
            if snap is None:
                snap = client.get('/books', params=dict(levels=10)).json()
                tr = client.get('/trades', params=dict(after=cursor)).json()
            PROFILE['fetch'].append(time.time() - t0)
            ti = time.perf_counter()
            if tr['seq'] < cursor:          # hub restarted: sequence reset, history lost
                tr = dict(trades=[], gap=True, seq=tr['seq'])
            elif cursor == 0:
                tr = dict(trades=[], gap=False, seq=tr['seq'])
            cursor = tr['seq'] if not tr['trades'] else tr['trades'][-1]['seq']
            if tr['gap']:
                feats = Features()
                for bk in books:
                    bk.learner.pending.clear()
                    bk.learner.next_obs.clear()
            for t in tr['trades']:
                feats.on_trade(t)
            now = time.time()
            last_tick = now
            usable = {}
            for b in snap['books']:
                if b['executable'] and b['bids'] and b['asks'] and b['age_s'] is not None and b['age_s'] <= MAX_QUOTE_AGE:
                    usable[b['symbol']] = b
                    feats.on_book(b, now)
            error = None if snap['connected'] else 'hub_feed_disconnected'
            try:
                paused = set(json.loads((state / 'control.json').read_text()).get('paused', []))
            except (OSError, ValueError):
                paused = set()
            PROFILE['ingest'].append(time.perf_counter() - ti)
            if tr['gap']:
                gaps += 1
            # One transaction per tick: a single WAL commit instead of dozens of autocommits
            # (the per-statement fsyncs were the source of the ~2 s p95 spikes under I/O load).
            ledger.cx.execute('begin')
            try:
                for bk in books:
                    if bk.spec.name in paused and not ledger.position(bk.spec.name) and not bk.order:
                        continue   # paused: no new entries; open positions still managed
                    bk.step(now, usable, feats, tr['trades'], tr['gap'])
                    ledger.save_order(bk.spec.name, bk.order)
                    ledger.save_learner(bk.spec.name, bk.learner.stats, bk.learner.oos, bk.learner.gross)
                tc = time.perf_counter()
                ledger.cx.execute('commit')
                PROFILE['commit'].append(time.perf_counter() - tc)
            except BaseException:
                ledger.cx.execute('rollback')
                raise
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            error = f'hub_unavailable: {type(exc).__name__}'
            usable = {}
        loop_ms.append((time.time() - t0) * 1000)
        if time.time() - last_status >= 2:
            last_status = time.time()
            marks = {s: (b['bids'][0][0] + b['asks'][0][0]) / 2 for s, b in usable.items()}
            events = sorted((e for bk in books for e in bk.events), key=lambda e: e['at'])[-100:]
            rej = ledger.cx.execute('select book,reason,n from rejections order by n desc').fetchall()
            lm = sorted(loop_ms)
            st = dict(paper_only=True, money_unit='USD micro', market='kraken', updated_at=time.time(),
                      error=error, fresh_quotes=len(usable), paused=sorted(paused),
                      books=[bk.status(marks) for bk in books],
                      versions=[dict(model=bk.spec.name, horizon_seconds=bk.spec.horizon, family=bk.spec.family,
                                     entries=ledger.cx.execute("select count(*) from fills where book=? and purpose='entry'", (bk.spec.name,)).fetchone()[0],
                                     exits=ledger.cx.execute("select count(*) from fills where book=? and purpose='exit'", (bk.spec.name,)).fetchone()[0],
                                     learned_states=sum(1 for v in bk.learner.stats.values() if v[0] >= MIN_OBS),
                                     oos=bk.learner.oos, learning=bk.learning_progress(usable, feats, now))
                                for bk in books],
                      profile_ms={k: dict(p50=pct(v, .5), p95=pct(v, .95), max=pct(v, 1.0), n=len(v)) for k, v in PROFILE.items()},
                      trade_stream=dict(cursor=cursor, gaps=gaps),
                      rejections=[dict(book=a, reason=r, n=n) for a, r, n in rej],
                      events=events,
                      metrics=dict(loop_ms=dict(p50=lm[len(lm) // 2], p95=lm[int(len(lm) * .95)], n=len(lm)) if lm else None))
            tmp = state / 'status.json.tmp'
            tmp.write_text(json.dumps(st, default=str))
            os.replace(tmp, state / 'status.json')
        time.sleep(max(0.0, 1.0 - (time.time() - t0)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--state', type=Path, required=True)
    ap.add_argument('--hub', default='http://127.0.0.1:8020')
    a = ap.parse_args()
    run(a.state, a.hub)


if __name__ == '__main__':
    main()
