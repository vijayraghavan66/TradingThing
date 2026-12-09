"""Bounded market discovery and screening; never calls an operational executor."""
from __future__ import annotations

import asyncio
from collections import Counter, deque
from dataclasses import dataclass, field
from decimal import Decimal
import gzip
import json
from math import isfinite
import os
import threading
import time

import httpx
import websockets

from app.core.logging import get_logger
from app.core.market_calendar import is_market_open
from app.engine.quote_safety import exchange_epoch
from app.intel.signal import COSTS, evaluate

log = get_logger(__name__)
KRAKEN = 'https://api.kraken.com/0/public/'
NSE = 'https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz'
STRATEGIES = ('momentum', 'breakout', 'mean_reversion')
PROFILE = 'intraday'
CRYPTO_CAP = 41
NSE_CAP = 2804
NSE_BATCH = 250
NSE_POLL_S = 5
TOP = 12
TARGET_NOTIONAL = 50


def number(x):
    try:
        n = float(x)
        return n if isfinite(n) and n > 0 else 0.0
    except (ValueError, TypeError, OverflowError):
        return 0.0


def cash_instruments(rows):
    by_isin = {}
    for r in rows:
        isin, sym = r.get('isin'), r.get('trading_symbol')
        if (r.get('segment') == 'NSE_EQ' and r.get('instrument_type') == 'EQ'
                and isin and sym and r.get('instrument_key') == f'NSE_EQ|{isin}'):
            by_isin.setdefault(isin, (f'{sym}.NS', r['instrument_key']))
    return dict(sorted(by_isin.values())[:NSE_CAP])


def spot_instruments(pairs, quotes):
    liquid = {}
    for key, p in pairs.items():
        ws = p.get('wsname', '')
        if p.get('status') != 'online' or p.get('quote') != 'ZUSD' or p.get('darkpool') or not ws.endswith('/USD'):
            continue
        try:
            q = quotes[key]
            bid, ask, vwap, volume = (number(q[k][i]) for k, i in (('b', 0), ('a', 0), ('p', 1), ('v', 1)))
        except (KeyError, IndexError, TypeError):
            continue
        turnover = vwap * volume
        if 0 < bid <= ask <= bid * 1.002 and turnover >= 1_000_000:
            base = ws.split('/', 1)[0]
            base = {'XBT': 'BTC', 'XDG': 'DOGE'}.get(base, base)
            sym = f'{base}/USD'
            liquid[sym] = max(liquid.get(sym, 0), turnover)
    return dict(sorted(liquid.items(), key=lambda x: (-x[1], x[0]))[:CRYPTO_CAP])


@dataclass
class Observations:
    epoch: float
    price: float
    turnover: float
    bid: float = 0
    ask: float = 0
    depth: float = 0
    closes: deque = field(default_factory=lambda: deque(maxlen=30))


class Scanner:
    def __init__(self):
        self.lock = threading.RLock()
        self.cycles = {}
        self.screened_at = {'crypto': {}, 'nse': {}}
        self.metrics = {'crypto': Counter(), 'nse': Counter()}
        self.rows = {'crypto': {}, 'nse': {}}
        self.coverage = {'crypto': set(), 'nse': set()}
        self.universe = {'crypto': 0, 'nse': 0}
        self.book = None
        self.execution = False

    def start(self, book):
        self.book = book
        # Start in observation mode. Explicit rollout flag enables only isolated crypto books.
        self.execution = os.environ.get('PAPERTRADE_MARKETWIDE_FILLS') == '1'
        for strategy in STRATEGIES:
            book.create(f'marketwide-crypto-v1-{strategy}', 'crypto', '1000')
        return [asyncio.create_task(self.crypto(), name='marketwide-kraken'),
                asyncio.create_task(self.nse(), name='marketwide-upstox')]

    def ingest(self, market, symbol, epoch, price, turnover, bid=0, ask=0, depth=0, now=None):
        now = time.time() if now is None else now
        with self.lock:
            counts = self.metrics[market]
            counts['received'] += 1
            if not epoch or not -2 <= now - epoch <= 60 or not price:
                counts['stale_or_invalid'] += 1
                return
            rows = self.rows[market]
            old = rows.get(symbol)
            if old and epoch <= old.epoch:
                counts['duplicate_or_out_of_order'] += 1
                return
            cap = CRYPTO_CAP * 2 if market == 'crypto' else NSE_CAP
            if old is None and len(rows) >= cap:
                del rows[min(rows, key=lambda s: rows[s].epoch)]
            row = Observations(epoch, price, turnover, bid, ask, depth, old.closes if old else deque(maxlen=30))
            interval = 60 if market == 'crypto' else 600
            if old and int(epoch // interval) == int(old.epoch // interval) + 1:
                row.closes.append(old.price)
            elif old and int(epoch // interval) > int(old.epoch // interval) + 1:
                row.closes.clear()
            rows[symbol] = row
            self.coverage[market].add(symbol)
            counts['accepted'] += 1

    def fresh_marks(self, market, now=None):
        now = time.time() if now is None else now
        with self.lock:
            return {symbol: (row.bid, row.epoch) for symbol, row in self.rows[market].items()
                    if row.bid > 0 and -2 <= now - row.epoch <= 60}

    def status(self):
        with self.lock:
            now = time.time()
            return {market: dict(universe=self.universe[market], observed_symbols=len(self.coverage[market]),
                                 fresh_symbols=sum(-2 <= now - r.epoch <= 60 for r in self.rows[market].values()),
                                 screened_last_15m=sum(0 <= now - t <= 900 for t in self.screened_at[market].values()),
                                 totals=dict(self.metrics[market]), latest=self.cycles.get(market),
                                 experimental_execution=market == 'crypto' and self.execution)
                    for market in ('nse', 'crypto')}

    def screen(self, market, now=None):
        started = time.perf_counter()
        now = time.time() if now is None else now
        reasons, evaluated, outcomes = Counter(), Counter(), Counter()
        ranked = {s: [] for s in STRATEGIES}
        with self.lock:
            fresh = [(s, r) for s, r in self.rows[market].items() if -2 <= now - r.epoch <= 60]
            screened_at = self.screened_at[market]
            for sym in tuple(screened_at):
                if now - screened_at[sym] > 900 or sym not in self.rows[market]:
                    del screened_at[sym]
            candidates = []
            self.metrics[market]['screen_cycles'] += 1
            self.metrics[market]['screen_observations'] += len(fresh)
            for sym, row in fresh:
                screened_at[sym] = now
                if row.turnover < (1_000_000 if market == 'crypto' else 5_000_000):
                    reasons['low_turnover'] += 1
                elif market == 'crypto' and (not 0 < row.bid <= row.ask <= row.bid * 1.002 or row.depth < TARGET_NOTIONAL):
                    reasons['spread_or_depth'] += 1
                elif len(row.closes) < 30:
                    reasons['warming_up'] += 1
                else:
                    # Price movement is a shortlist feature, not a calibrated prediction.
                    priority = abs(row.price / row.closes[0] - 1)
                    candidates.append((priority, sym, row))
            candidates.sort(key=lambda x: (-x[0], x[1]))
            if candidates:
                # Reserve half the shortlist for round-robin exploration.
                head, tail = candidates[:TOP // 2], candidates[TOP // 2:]
                offset = int(now // 60) * (TOP // 2) % len(tail) if tail else 0
                shortlist = head + (tail[offset:] + tail[:offset])[:TOP // 2]
            else:
                shortlist = []
            for _, sym, row in shortlist:
                for strategy in STRATEGIES:
                    evaluated[strategy] += 1
                    sig = evaluate(strategy, tuple(row.closes), sym, market, PROFILE, now)
                    if sig.action != 'BUY':
                        reasons['no_entry' if not sig.rejection else 'signal_gate'] += 1
                        continue
                    # NSE has fixed delivery and DP fees. Until its separate cost and
                    # depth calibration is validated, shortlist it but do not rank it as executable.
                    if market == 'nse' or not 0 < row.bid <= row.ask:
                        reasons['no_executable_depth'] += 1
                        continue
                    c = COSTS[market]
                    ratio = row.bid / row.ask * (1-c['fee_side']) / (1+c['fee_side']) * (1-c['slip_side']) / (1+c['slip_side'])
                    net = (1 + sig.expected_return) * ratio - 1
                    conservative = (1 + sig.expected_return * .5) * ratio - 1
                    if conservative <= 0:
                        reasons['below_friction_with_buffer'] += 1
                        continue
                    ranked[strategy].append(dict(symbol=sym, modeled_net=net, buffered_net=conservative,
                                                 bid=row.bid, ask=row.ask, horizon_s=sig.horizon_s))
            for strategy in STRATEGIES:
                self.metrics[market][f'evaluated:{strategy}'] += evaluated[strategy]
                self.metrics[market][f'ranked:{strategy}'] += len(ranked[strategy])
                ranked[strategy].sort(key=lambda x: (-x['buffered_net'] / x['horizon_s'], x['symbol']))
                if market != 'crypto' or self.book is None:
                    continue
                name = f'marketwide-crypto-v1-{strategy}'
                with self.book.lock:
                    held = self.book.open_positions(name)
                    prices = {}
                    for sym, row in fresh:
                        pos = held.get(sym)
                        if pos and row.bid > 0 and row.depth >= float(pos['qty']) * row.bid:
                            prices[sym] = row.bid
                    outcomes['exit:no_fresh_executable_quote'] += len(held) - len(prices)
                    for _, outcome in self.book.check_exits(name, prices, PROFILE, now, 60, {s:r.epoch for s,r in fresh}):
                        outcomes['exit:' + outcome] += 1
                    if self.execution:
                        for candidate in ranked[strategy]:
                            sym = candidate['symbol']
                            row = self.rows[market][sym]
                            sig = evaluate(strategy, tuple(row.closes), sym, market, PROFILE, now)
                            outcome = self.book.buy(name, sig, row.ask, f'{name}:{sym}:{int(now//60)}',
                                                    max_pos=2, alloc=Decimal('.05'), profile=PROFILE, now=now)
                            outcomes['entry:' + outcome] += 1
                    elif ranked[strategy]:
                        outcomes['entry:observation_only'] += len(ranked[strategy])
            self.cycles[market] = dict(at=now, screened=len(fresh), shortlisted=len(shortlist), evaluated=dict(evaluated),
                                       rejected=dict(reasons), rankings=ranked, paper_outcomes=dict(outcomes),
                                       screen_ms=round((time.perf_counter()-started)*1000, 3))

    async def crypto(self):
        while True:
            try:
                async with httpx.AsyncClient(timeout=12) as client:
                    async def get(path):
                        response = await client.get(KRAKEN + path)
                        response.raise_for_status()
                        data = response.json()
                        if data.get('error'):
                            raise ValueError('Kraken public data error')
                        return data['result']
                    symbols = spot_instruments(await get('AssetPairs'), await get('Ticker'))
                held = set()
                for strategy in STRATEGIES:
                    with self.book.lock:
                        held.update(self.book.open_positions(f'marketwide-crypto-v1-{strategy}'))
                subscribed = set(symbols) | held
                if not subscribed:
                    raise ValueError('No eligible Kraken instruments')
                with self.lock:
                    self.universe['crypto'] = len(subscribed)
                    self.rows['crypto'].clear()  # do not bridge disconnections or universe changes
                    self.coverage['crypto'].clear()
                async with websockets.connect('wss://ws.kraken.com/v2', open_timeout=12, max_queue=16) as ws:
                    await ws.send(json.dumps(dict(method='subscribe', params=dict(channel='ticker', symbol=sorted(subscribed), event_trigger='bbo'))))
                    # Daily metadata refresh, instead of discarding warm-up every hour.
                    until, next_screen = time.monotonic() + 86400, time.monotonic() + 30
                    while time.monotonic() < until:
                        raw = json.loads(await asyncio.wait_for(ws.recv(), 20))
                        if raw.get('success') is False:
                            with self.lock:
                                self.metrics['crypto']['subscription_rejected'] += 1
                        if raw.get('channel') == 'ticker':
                            for r in raw.get('data', []):
                                if r.get('symbol') not in subscribed:
                                    continue
                                bid, ask = number(r.get('bid')), number(r.get('ask'))
                                self.ingest('crypto', r['symbol'], exchange_epoch(r.get('timestamp')), number(r.get('last')),
                                            number(r.get('vwap')) * number(r.get('volume')), bid, ask,
                                            min(bid * number(r.get('bid_qty')), ask * number(r.get('ask_qty'))))
                        if time.monotonic() >= next_screen:
                            await asyncio.to_thread(self.screen, 'crypto')
                            with self.lock:
                                self.coverage['crypto'].intersection_update(subscribed)
                            next_screen = time.monotonic() + 60
            except Exception as exc:
                with self.lock:
                    self.metrics['crypto']['worker_errors'] += 1
                log.warning('Broad Kraken feed unavailable (%s); retry in 30s', type(exc).__name__)
                await asyncio.sleep(30)

    async def nse(self):
        from app.data import upstox_client
        instruments, updated, cursor = {}, 0, 0
        while True:
            delay = 30
            try:
                if time.monotonic() - updated >= 86400 or not instruments:
                    async with httpx.AsyncClient(timeout=15) as client:
                        response = await client.get(NSE)
                        response.raise_for_status()
                        instruments = await asyncio.to_thread(lambda: cash_instruments(json.loads(gzip.decompress(response.content))))
                    updated, cursor = time.monotonic(), 0
                    with self.lock:
                        self.universe['nse'] = len(instruments)
                        self.coverage['nse'].intersection_update(instruments)
                opened = is_market_open()
                with self.lock:
                    self.metrics['nse']['market_open'] = int(opened)
                    self.metrics['nse']['provider_authorized'] = int(bool(upstox_client.auth_valid))
                if opened and upstox_client.auth_valid and instruments:
                    # At most 12 calls/minute and one in flight. No catch-up queue.
                    pairs = list(instruments.items())
                    batch = dict(pairs[cursor:cursor + NSE_BATCH])
                    quotes = await upstox_client.get_quotes_by_key(batch)
                    with self.lock:
                        self.metrics['nse']['batches'] += 1
                        if not quotes:
                            self.metrics['nse']['empty_batches'] += 1
                    cursor = (cursor + NSE_BATCH) if cursor + NSE_BATCH < len(pairs) else 0
                    for sym, q in quotes.items():
                        price = number(q.get('last_price'))
                        self.ingest('nse', sym, exchange_epoch(q.get('exchange_timestamp')), price, price * number(q.get('volume')))
                    await asyncio.to_thread(self.screen, 'nse')
                    delay = NSE_POLL_S if quotes else 30
            except Exception as exc:
                with self.lock:
                    self.metrics['nse']['worker_errors'] += 1
                log.warning('Broad NSE feed unavailable (%s); retry in 30s', type(exc).__name__)
            await asyncio.sleep(delay)


scanner = Scanner()
