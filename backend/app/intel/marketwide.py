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
from app.intel.history import CandleCache, KEEP, STEP, completed, feature_window
from app.intel.model_candidates import assess, decision_rows
from app.intel.rotation import CAPITAL, LIMITS, compare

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
    sampled: deque = field(default_factory=lambda: deque(maxlen=KEEP))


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
        self.rotation_execution = False
        self.model_rows = []
        self.model_paper = None
        self.model_entries = False
        self.last_recorded = {'nse': -1, 'crypto': -1}
        self.history = {'crypto': {}, 'nse': {}}
        self.instruments = {'crypto': {}, 'nse': {}}
        self.attempted = {'crypto': {}, 'nse': {}}

    def start(self, book):
        self.book = book
        # Start in observation mode. Explicit rollout flag enables only isolated crypto books.
        self.execution = os.environ.get('PAPERTRADE_MARKETWIDE_FILLS') == '1'
        self.rotation_execution = os.environ.get('PAPERTRADE_NSE_ROTATION_FILLS') == '1'
        for limit in LIMITS:
            book.create(f'marketwide-nse-v2-rotation-{limit}', 'nse', CAPITAL)
        for strategy in STRATEGIES:
            book.create(f'marketwide-crypto-v1-{strategy}', 'crypto', '1000')
        from app.intel.learning import HOME
        from app.intel.model_paper import ModelPaper
        self.model_entries = os.environ.get('PAPERTRADE_MODEL_PAPER') == '1'
        path = HOME / 'model_paper.sqlite3'
        if self.model_entries or path.is_file():
            HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.model_paper = ModelPaper(path, HOME / 'learning.db')
        tasks = [asyncio.create_task(self.crypto(), name='marketwide-kraken'),
                 asyncio.create_task(self.nse(), name='marketwide-upstox'),
                 asyncio.create_task(self.bootstrap(), name='marketwide-history')]
        if self.model_paper is not None:
            tasks.append(asyncio.create_task(self.run_model_paper(), name='model-paper'))
        return tasks

    def model_quotes(self):
        with self.lock:
            # A value snapshot: reconnect invalidation must not mutate it in place.
            return {s: Observations(q.epoch,q.price,q.turnover,q.bid,q.ask,q.depth)
                    for s,q in self.rows['crypto'].items()}

    async def run_model_paper(self):
        def step():
            self.model_paper.step(self.model_quotes(), time.time(), entries=self.model_entries)
        while True:
            try:
                await asyncio.to_thread(step)
            except Exception:
                log.exception('Model paper cycle failed; will retry')
            await asyncio.sleep(5)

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
                dropped = min(rows, key=lambda s: rows[s].epoch)
                del rows[dropped]
                self.history[market].pop(dropped, None)
                self.attempted[market].pop(dropped, None)
            row = Observations(epoch, price, turnover, bid, ask, depth, old.sampled if old else deque(maxlen=KEEP))
            step = STEP[market]
            if old and old.epoch and int(epoch // step) > int(old.epoch // step):
                row.sampled.append((int(old.epoch // step) * step, old.price))
                if int(epoch // step) > int(old.epoch // step) + 1:
                    counts['sample_gaps'] += 1
            rows[symbol] = row
            self.coverage[market].add(symbol)
            counts['accepted'] += 1

    def features(self, market, symbol, row):
        key, bars = self.history[market].get(symbol, (None, {}))
        if key != self.instruments[market].get(symbol):
            bars = {}
        return feature_window(bars, dict(row.sampled), market, row.epoch)

    def history_job(self, market, now):
        with self.lock:
            candidates = []
            for sym, row in self.rows[market].items():
                key = self.instruments[market].get(sym)
                threshold = 1_000_000 if market == 'crypto' else 5_000_000
                previous = self.attempted[market].get(sym, 0)
                if key and -2 <= now - row.epoch <= 60 and row.turnover >= threshold and now - previous >= 180:
                    if not self.features(market, sym, row)[0]:
                        candidates.append((previous, -row.turnover, sym, key))
            if candidates:
                _, _, sym, key = min(candidates)
                self.attempted[market][sym] = now
                return sym, key

    async def bootstrap(self):
        from pathlib import Path
        from app.data import upstox_client

        default = Path(__file__).resolve().parents[2] / 'marketwide_history.db'
        cache = None
        next_prune = 0
        async with httpx.AsyncClient(timeout=10) as client:
            while True:
                for market in ('crypto', 'nse'):
                    job = None
                    try:
                        cache = cache or await asyncio.to_thread(CandleCache, os.getenv('PAPERTRADE_HISTORY_DB', default))
                        now = time.time()
                        if now >= next_prune:
                            await asyncio.to_thread(cache.prune, now)
                            next_prune = now + 3600
                        if market == 'nse' and (not is_market_open() or not upstox_client.auth_valid):
                            continue
                        job = await asyncio.to_thread(self.history_job, market, now)
                        if not job:
                            continue
                        sym, key = job
                        bars = await asyncio.to_thread(cache.load, market, key, now)
                        with self.lock:
                            row = self.rows[market].get(sym)
                            cache_hit = bool(row and feature_window(bars, dict(row.sampled), market, row.epoch)[0])
                        if not cache_hit:
                            if market == 'crypto':
                                pair = {'BTC/USD': 'XBTUSD', 'DOGE/USD': 'XDGUSD'}.get(key, key.replace('/', ''))
                                response = await client.get(KRAKEN + 'OHLC', params=dict(pair=pair, interval=1, since=int(now) - KEEP * 60))
                                response.raise_for_status()
                                payload = response.json()
                                pairs = [v for k, v in payload.get('result', {}).items() if k != 'last']
                                if payload.get('error') or len(pairs) != 1:
                                    raise ValueError('Unexpected Kraken OHLC response')
                                # Kraken explicitly marks the last row as uncommitted.
                                raw = pairs[0][:-1]
                            else:
                                response = await client.get(f'https://api.upstox.com/v3/historical-candle/intraday/{key}/minutes/1',
                                                            headers={'Authorization': f'Bearer {upstox_client.token}'})
                                response.raise_for_status()
                                payload = response.json()
                                if payload.get('status') != 'success':
                                    raise ValueError('Upstox candle request failed')
                                raw = payload['data']['candles']
                            bars.update(completed(raw, market, now))
                            await asyncio.to_thread(cache.store, market, key, bars, now)
                        with self.lock:
                            if self.instruments[market].get(sym) == key and sym in self.rows[market]:
                                self.history[market][sym] = (key, bars)
                            self.metrics[market]['history_cache_hits' if cache_hit else 'history_fetches'] += 1
                            self.metrics[market]['history_bars_loaded'] += len(bars)
                    except Exception as exc:
                        with self.lock:
                            self.metrics[market]['history_errors'] += 1
                        log.warning('Broad %s history unavailable (%s)', market, type(exc).__name__)
                # No queue or catch-up burst. At most six calls/minute per provider.
                await asyncio.sleep(10)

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
                                 experimental_execution=self.execution if market == 'crypto' else self.rotation_execution)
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
                else:
                    closes, official = self.features(market, sym, row)
                    if not closes:
                        reasons['history_gap_or_warming_up'] += 1
                        continue
                    # Price movement is a shortlist feature, not a calibrated prediction.
                    priority = abs(row.price / closes[0] - 1)
                    candidates.append((priority, sym, row, closes, official))
            candidates.sort(key=lambda x: (-x[0], x[1]))
            if candidates:
                # Reserve half the shortlist for round-robin exploration.
                head, tail = candidates[:TOP // 2], candidates[TOP // 2:]
                offset = int(now // 60) * (TOP // 2) % len(tail) if tail else 0
                shortlist = head + (tail[offset:] + tail[:offset])[:TOP // 2]
            else:
                shortlist = []
            decisions = Counter()
            decision_details = []
            setup_rankings = {s: [] for s in STRATEGIES}
            signals = {}
            for _, sym, row, closes, official in shortlist:
                for strategy in STRATEGIES:
                    evaluated[strategy] += 1
                    sig = evaluate(strategy, closes, sym, market, PROFILE, now)
                    signals[strategy, sym] = sig
                    decisions[sig.action] += 1
                    decision_details.append(dict(sig.to_dict(), quote_epoch=row.epoch, provider_bars=official))
                    setup_rankings[strategy].append(dict(symbol=sym, gross_estimate=sig.expected_return,
                                                         decision=sig.action, rejection=sig.rejection))
                    if sig.action != 'BUY':
                        reasons['no_entry' if not sig.rejection else 'signal_gate'] += 1
                        continue
                    # NSE ranks separately for each allocation, since fixed fees change with size.
                    if market == 'nse':
                        continue
                    if not 0 < row.bid <= row.ask:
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
            for action, count in decisions.items():
                self.metrics[market][f'decisions:{action}'] += count
            for strategy in STRATEGIES:
                setup_rankings[strategy].sort(key=lambda x: (-x['gross_estimate'], x['symbol']))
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
                            sig = signals[strategy, sym]
                            outcome = self.book.buy(name, sig, row.ask, f'{name}:{sym}:{int(now//60)}',
                                                    max_pos=2, alloc=Decimal('.05'), profile=PROFILE, now=now)
                            outcomes['entry:' + outcome] += 1
                    elif ranked[strategy]:
                        outcomes['entry:observation_only'] += len(ranked[strategy])
            quoted = {sym: row for sym, row in fresh if 0 < row.bid <= row.ask <= row.bid * 1.002 and row.depth > 0}
            rotation, models = {}, []
            if market == 'nse' and self.book is not None:
                # A single horizon and signal family for comparing incumbent and challenger.
                # Require authoritative closes for this new execution lane.
                estimates = {sym: dict(estimate=signals['momentum', sym].expected_return, closes=closes,
                                       signal=signals['momentum', sym]) for _, sym, _, closes, official in shortlist
                             if official == len(closes)}
                with self.book.lock:
                    held_symbols = {sym for limit in LIMITS for sym in self.book.open_positions(f'marketwide-nse-v2-rotation-{limit}')}
                for sym in (held_symbols & quoted.keys()) - estimates.keys():
                    closes, official = self.features(market, sym, quoted[sym])
                    if closes and official == len(closes):
                        sig = evaluate('momentum', closes, sym, market, PROFILE, now)
                        estimates[sym] = dict(estimate=sig.expected_return, closes=closes, signal=sig)
                rotation = compare(self.book, quoted, estimates, now, self.rotation_execution)
            elif market == 'crypto':
                models = decision_rows(self.model_rows, quoted, now)
            minute = int(now // 60)
            if self.book is not None and decision_details and minute > self.last_recorded[market]:
                journal = f'marketwide-scan-{market}-v2'
                for decision in decision_details:
                    self.book.record_decision(journal, decision)
                self.last_recorded[market] = minute
            self.cycles[market] = dict(at=now, screened=len(fresh), shortlisted=len(shortlist), evaluated=dict(evaluated),
                                       rotation=rotation, model_candidates=models,
                                       rejected=dict(reasons), decisions=dict(decisions), decision_details=decision_details,
                                       rankings=ranked, indicative_setup_rankings=setup_rankings, paper_outcomes=dict(outcomes),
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
                if self.model_paper is not None:
                    from app.data.kraken_provider import DISPLAY_SYMBOLS
                    held.update(await asyncio.to_thread(self.model_paper.held))
                    held.update(DISPLAY_SYMBOLS)  # existing learning universe
                subscribed = set(symbols) | held
                if not subscribed:
                    raise ValueError('No eligible Kraken instruments')
                with self.lock:
                    self.universe['crypto'] = len(subscribed)
                    self.instruments['crypto'] = {s: s for s in subscribed}
                    # Keep timestamped history, but never use a pre-reconnect quote as a live mark.
                    for sym in tuple(self.rows['crypto']):
                        if sym not in subscribed:
                            self.rows['crypto'].pop(sym)
                            self.history['crypto'].pop(sym, None)
                            self.attempted['crypto'].pop(sym, None)
                        else:
                            self.rows['crypto'][sym].epoch = 0
                    self.coverage['crypto'].intersection_update(subscribed)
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
                            from app.intel.learning import HOME
                            try:
                                self.model_rows = await asyncio.to_thread(assess, HOME / 'learning.db', time.time())
                            except Exception as exc:
                                self.model_rows = []
                                log.warning('Broad model forecasts unavailable (%s)', type(exc).__name__)
                            await asyncio.to_thread(self.screen, 'crypto')
                            with self.lock:
                                self.coverage['crypto'].intersection_update(subscribed)
                            next_screen = time.monotonic() + 60
            except Exception as exc:
                with self.lock:
                    self.metrics['crypto']['worker_errors'] += 1
                    for row in self.rows['crypto'].values():
                        row.epoch = 0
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
                        self.instruments['nse'] = instruments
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
                        stamp = exchange_epoch(q.get('exchange_timestamp'))
                        bid, ask = number(q.get('bid')), number(q.get('ask'))
                        quote_stamp = exchange_epoch(q.get('quote_timestamp'))
                        # The book timestamp must independently pass the freshness gate.
                        now = time.time()
                        if quote_stamp is None or not -2 <= now - quote_stamp <= 60:
                            bid = ask = 0
                        elif stamp is not None:
                            stamp = min(stamp, quote_stamp)
                        self.ingest('nse', sym, stamp, price, price * number(q.get('volume')), bid, ask,
                                    min(bid * number(q.get('bid_qty')), ask * number(q.get('ask_qty'))), now=now)
                    await asyncio.to_thread(self.screen, 'nse')
                    delay = NSE_POLL_S if quotes else 30
            except Exception as exc:
                with self.lock:
                    self.metrics['nse']['worker_errors'] += 1
                log.warning('Broad NSE feed unavailable (%s); retry in 30s', type(exc).__name__)
            await asyncio.sleep(delay)


scanner = Scanner()
