"""Shared, read-only NSE depth hub (Upstox V3 market-data feed, `full` mode = 5-level depth).

Run: python -m app.marketdata.nse_hub --state DIR --port 8021 [--symbols-file roster.json ...]

Parallel to the incumbent feeds: it opens ONE extra Upstox socket, consumes nothing
from the existing workers and is not used by any execution path until it passes the
comparative acceptance (`/acceptance`) during a live session.

* Read-only analytics token from the keychain; no order/portfolio endpoints exist here.
* Only connects while the verified NSE calendar says the session is open (no idle socket).
* Exchange timestamps kept: feed `currentTs`, last-trade `ltt`; local receive time separate.
* A quote is executable only if: connected, session open, both sides present, exchange
  frame <= MAX_FRAME_LAG_S behind receipt and last update <= EXECUTABLE_MAX_AGE_S old.
* Trades are INFERRED from cumulative volume (`vtt`) deltas and labelled `inferred=True`;
  the aggressor side uses the quote rule against the previous BBO (unknown at mid).
* Missing observations: a symbol with no update for > GAP_S during the session counts
  as a gap; a reconnect bumps `epoch` so consumers know continuity was lost.
* 1 Hz per-symbol samples are written to SQLite for short-horizon research.
* Upstox rate limits: authorize is retried with exponential backoff (max 5 min); HTTP 429
  honours Retry-After; the instrument master is downloaded at most once per day and cached.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
import sqlite3
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
import uvicorn
import websockets
from fastapi import FastAPI, HTTPException, Query

IST = ZoneInfo('Asia/Kolkata')
AUTHORIZE = 'https://api.upstox.com/v3/feed/market-data-feed/authorize'
MASTER = 'https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz'
EXECUTABLE_MAX_AGE_S = 5.0     # NSE large caps update several times a second; 5 s is conservative
MAX_FRAME_LAG_S = 3.0
GAP_S = 30.0
TRADE_RING = 100_000
MAX_SYMBOLS = 100


def session_open(now: float) -> bool:
    from app.core.market_calendar import _calendar
    local = datetime.fromtimestamp(now, IST)
    bounds, _ = _calendar(local.date())
    return bool(bounds) and any(a <= local.time().replace(tzinfo=None) < b for a, b in bounds)


def instruments(rows):
    out = {}
    for r in rows:
        isin, sym, key = r.get('isin', ''), r.get('trading_symbol', ''), r.get('instrument_key')
        if r.get('segment') == 'NSE_EQ' and r.get('instrument_type') == 'EQ' and sym and key == f'NSE_EQ|{isin}':
            out[sym + '.NS'] = key
    return out


class Quote:
    __slots__ = ('symbol', 'bids', 'asks', 'ltp', 'ltt', 'ltq', 'vtt', 'tbq', 'tsq', 'exchange_ts', 'received_ts', 'updates')

    def __init__(self, symbol):
        self.symbol = symbol
        self.bids, self.asks = [], []
        self.ltp = self.ltt = self.ltq = self.vtt = self.tbq = self.tsq = None
        self.exchange_ts = self.received_ts = None
        self.updates = 0


class NSEHub:
    def __init__(self, symbols: dict[str, str], state: Path | None):
        self.keys = {k: s for s, k in symbols.items()}       # instrument_key -> symbol
        self.quotes = {s: Quote(s) for s in symbols}
        self.trades = deque(maxlen=TRADE_RING)
        self.seq = self.epoch = 0
        self.connected = False
        self.started = time.time()
        self.connects = self.disconnects = self.messages = self.frames = self.gaps = 0
        self.dropped_stale_frames = 0
        self.last_message = self.last_error = None
        self.retry_at = 0.0
        self.lag = deque(maxlen=5000)       # receive - exchange currentTs
        self.state = state
        self.db = None
        if state:
            self.db = sqlite3.connect(state / 'nse_ticks.sqlite3', isolation_level=None, check_same_thread=False)
            self.db.execute('pragma journal_mode=wal')
            self.db.executescript('''create table if not exists samples(symbol text, at real, exchange_ts real,
                bid real, ask real, bid_qty real, ask_qty real, depth_bid5 real, depth_ask5 real, ltp real,
                vtt real, tbq real, tsq real, epoch integer, primary key(symbol, at));
                create table if not exists sessions(epoch integer primary key, connected real, disconnected real, reason text);''')
            self.epoch = self.db.execute('select coalesce(max(epoch), 0) from sessions').fetchone()[0]
        self.last_sample = {}
        self.start_after = None   # datetime.time in IST, optional

    # ---------------- consumer views ----------------
    def executable(self, q: Quote, now: float):
        if not self.connected:
            return False, 'feed_disconnected'
        if not session_open(now):
            return False, 'session_closed'
        if not q.bids or not q.asks or q.bids[0][0] <= 0 or q.asks[0][0] < q.bids[0][0]:
            return False, 'one_sided_or_crossed'
        if q.received_ts is None or now - q.received_ts > EXECUTABLE_MAX_AGE_S:
            return False, 'stale_quote'
        if q.exchange_ts is None or q.received_ts - q.exchange_ts > MAX_FRAME_LAG_S:
            return False, 'exchange_frame_lagged'
        return True, None

    def snapshot(self, symbol):
        q = self.quotes.get(symbol)
        if q is None:
            raise KeyError(symbol)
        now = time.time()
        ok, why = self.executable(q, now)
        return dict(symbol=symbol, bids=q.bids, asks=q.asks, ltp=q.ltp, ltt=q.ltt, ltq=q.ltq, vtt=q.vtt,
                    tbq=q.tbq, tsq=q.tsq, exchange_ts=q.exchange_ts, received_ts=q.received_ts, epoch=self.epoch,
                    executable=ok, reason=why, age_s=None if q.received_ts is None else round(now - q.received_ts, 3))

    def trades_after(self, after, limit=5000):
        ring = self.trades
        oldest = ring[0]['seq'] if ring else self.seq + 1
        start = max(0, after + 1 - oldest)
        return dict(seq=self.seq, epoch=self.epoch, gap=after > 0 and after + 1 < oldest,
                    trades=[ring[i] for i in range(start, min(len(ring), start + limit))])

    def health(self):
        now = time.time()
        lags = sorted(self.lag)
        pct = lambda p: round(lags[min(len(lags) - 1, int(p * len(lags)))], 4) if lags else None
        fresh = sum(1 for q in self.quotes.values() if self.executable(q, now)[0])
        is_open = session_open(now)
        err = None
        if is_open and not self.connected:
            err = self.last_error or 'disconnected_during_session'
        return dict(at=now, paper_only=True, read_only=True, provider='upstox_v3_full', session_open=is_open,
                    connected=self.connected, symbols=len(self.quotes), fresh_quotes=fresh, epoch=self.epoch,
                    connects=self.connects, disconnects=self.disconnects, messages=self.messages,
                    frames=self.frames, gaps=self.gaps, dropped_stale_frames=self.dropped_stale_frames,
                    trade_seq=self.seq, retry_in_s=max(0, round(self.retry_at - now, 1)),
                    last_message_age_s=None if self.last_message is None else round(now - self.last_message, 3),
                    exchange_lag_s=dict(p50=pct(.5), p95=pct(.95), n=len(lags)),
                    phase='scanning' if self.connected else 'idle', last_error=self.last_error, error=err)

    # ---------------- feed ----------------
    def handle(self, raw: bytes, received: float):
        from upstox_client.feeder.proto.MarketDataFeedV3_pb2 import FeedResponse, live_feed
        self.messages += 1
        self.last_message = received
        msg = FeedResponse.FromString(raw)
        if msg.type != live_feed:
            return
        ex_ts = msg.currentTs / 1000
        if not 0 <= received - ex_ts <= 10:
            self.dropped_stale_frames += 1     # replayed / delayed frame: never treated as current
            return
        self.lag.append(received - ex_ts)
        for key, feed in msg.feeds.items():
            sym = self.keys.get(key)
            if sym is None or not feed.fullFeed.HasField('marketFF'):
                continue
            self.frames += 1
            m = feed.fullFeed.marketFF
            q = self.quotes[sym]
            prev_bid = q.bids[0][0] if q.bids else None
            prev_ask = q.asks[0][0] if q.asks else None
            levels = list(m.marketLevel.bidAskQuote)
            q.bids = [[l.bidP, float(l.bidQ)] for l in levels if l.bidP > 0]
            q.asks = [[l.askP, float(l.askQ)] for l in levels if l.askP > 0]
            vtt = float(m.vtt)
            if q.vtt is not None and vtt > q.vtt and m.ltpc.ltp > 0:
                px = m.ltpc.ltp
                side = ('buy' if prev_ask and px >= prev_ask else 'sell' if prev_bid and px <= prev_bid else 'unknown')
                self.seq += 1
                self.trades.append(dict(seq=self.seq, symbol=sym, side=side, price=px, qty=vtt - q.vtt,
                                        inferred=True, exchange_ts=m.ltpc.ltt / 1000, received_ts=received))
            q.vtt, q.ltp, q.ltt, q.ltq = vtt, m.ltpc.ltp, m.ltpc.ltt / 1000, float(m.ltpc.ltq)
            q.tbq, q.tsq = float(m.tbq), float(m.tsq)
            q.exchange_ts, q.received_ts = ex_ts, received
            q.updates += 1
            self.sample(q, received)

    def sample(self, q: Quote, now: float):
        if self.db is None or not q.bids or not q.asks or now - self.last_sample.get(q.symbol, 0) < 1:
            return
        self.last_sample[q.symbol] = now
        self.db.execute('insert or ignore into samples values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (q.symbol, round(now, 3), q.exchange_ts, q.bids[0][0], q.asks[0][0], q.bids[0][1], q.asks[0][1],
                         sum(p * s for p, s in q.bids), sum(p * s for p, s in q.asks), q.ltp, q.vtt, q.tbq, q.tsq, self.epoch))

    def check_gaps(self, now):
        for q in self.quotes.values():
            if q.received_ts and now - q.received_ts > GAP_S and q.updates:
                self.gaps += 1
                q.updates = 0          # count each silence once until the symbol updates again

    async def authorize(self, client: httpx.AsyncClient) -> str:
        from app.core.keychain import get_analytics_token
        token = get_analytics_token()
        if not token:
            raise PermissionError('analytics_token_unavailable')
        r = await client.get(AUTHORIZE, headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'})
        if r.status_code == 429:
            raise RateLimited(float(r.headers.get('Retry-After') or 60))
        r.raise_for_status()
        uri = r.json()['data']['authorized_redirect_uri']
        p = urlsplit(uri)
        if p.scheme != 'wss' or p.hostname != 'wsfeeder-api.upstox.com' or p.username or p.fragment:
            raise ValueError('unexpected_feed_destination')
        return uri

    async def run(self):
        backoff = 5
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            while True:
                now = time.time()
                local = datetime.fromtimestamp(now, IST).time()
                if not session_open(now) or (self.start_after and local < self.start_after):
                    # start_after keeps this extra Upstox socket closed through the frozen swing opening window.
                    self.connected = False
                    await asyncio.sleep(15)
                    continue
                try:
                    uri = await self.authorize(client)
                    async with websockets.connect(uri, open_timeout=10, close_timeout=2, ping_interval=None,
                                                  max_queue=256, max_size=2 ** 22) as ws:
                        self.epoch += 1
                        self.connects += 1
                        self.connected = True
                        backoff = 5
                        if self.db:
                            self.db.execute('insert into sessions values(?,?,null,null)', (self.epoch, time.time()))
                        await ws.send(json.dumps(dict(guid='papertrade-nse-depth-hub', method='sub',
                                                      data=dict(mode='full', instrumentKeys=list(self.keys)))).encode())
                        last = time.monotonic()
                        while session_open(time.time()):
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=1)
                            except asyncio.TimeoutError:
                                raw = None
                            if raw is not None:
                                last = time.monotonic()
                                if isinstance(raw, bytes):
                                    self.handle(raw, time.time())
                            self.check_gaps(time.time())
                            if time.monotonic() - last > 30:
                                raise TimeoutError('no_fresh_updates_30s')
                    self.last_error = None
                except RateLimited as exc:
                    self.last_error = f'rate_limited retry_after={exc.wait:.0f}s'
                    backoff = max(backoff, exc.wait)
                except PermissionError as exc:
                    self.last_error = str(exc)
                    backoff = 300
                except (OSError, httpx.HTTPError, websockets.WebSocketException, asyncio.TimeoutError,
                        TimeoutError, ValueError, KeyError) as exc:
                    self.last_error = f'{type(exc).__name__}: {exc}'[:200]
                if self.connected:
                    self.disconnects += 1
                    if self.db:
                        self.db.execute('update sessions set disconnected=?, reason=? where epoch=?',
                                        (time.time(), self.last_error, self.epoch))
                self.connected = False
                self.retry_at = time.time() + backoff
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 300)


class RateLimited(Exception):
    def __init__(self, wait):
        super().__init__(wait)
        self.wait = wait


def load_symbols(state: Path, files: list[Path], extra: list[str]) -> dict[str, str]:
    wanted = list(extra)
    for f in files:
        try:
            wanted += json.loads(f.read_text()).get('roster', [])
        except (OSError, ValueError):
            pass
    wanted = list(dict.fromkeys(wanted))[:MAX_SYMBOLS]
    cache = state / 'instruments.json'
    if not cache.exists() or time.time() - cache.stat().st_mtime > 86400:   # at most one download/day
        r = httpx.get(MASTER, timeout=30, trust_env=False)
        r.raise_for_status()
        tmp = cache.with_suffix('.tmp')
        tmp.write_text(json.dumps(instruments(json.loads(gzip.decompress(r.content)))))
        os.replace(tmp, cache)
    master = json.loads(cache.read_text())
    return {s: master[s] for s in wanted if s in master}


def build_app(hub: NSEHub):
    app = FastAPI(title='PaperTrade NSE depth hub (read-only)', docs_url=None, redoc_url=None)

    async def publish():
        while True:
            if hub.state:
                tmp = hub.state / 'status.json.tmp'
                tmp.write_text(json.dumps(hub.health()))
                os.replace(tmp, hub.state / 'status.json')
            await asyncio.sleep(5)

    @app.on_event('startup')
    async def start():
        asyncio.create_task(hub.run())
        asyncio.create_task(publish())

    @app.get('/health')
    async def health():
        return hub.health()

    @app.get('/book')
    async def book(symbol: str):
        try:
            return hub.snapshot(symbol)
        except KeyError:
            raise HTTPException(404, 'unknown symbol')

    @app.get('/tick')
    async def tick(after: int = 0, limit: int = Query(5000, ge=1, le=20000)):
        return dict(connected=hub.connected, at=time.time(), books=[hub.snapshot(s) for s in hub.quotes],
                    **hub.trades_after(after, limit))

    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--state', type=Path, required=True)
    ap.add_argument('--port', type=int, default=8021)
    ap.add_argument('--symbols-file', type=Path, action='append', default=[])
    ap.add_argument('--symbols', default='')
    ap.add_argument('--start-after', default='', help='IST HH:MM before which no socket is opened')
    a = ap.parse_args()
    a.state.mkdir(parents=True, exist_ok=True)
    syms = load_symbols(a.state, a.symbols_file, [s for s in a.symbols.split(',') if s])
    if not syms:
        raise SystemExit('no symbols resolved against the instrument master')
    hub = NSEHub(syms, a.state)
    if a.start_after:
        from datetime import time as dtime
        hub.start_after = dtime.fromisoformat(a.start_after)
    uvicorn.run(build_app(hub), host='127.0.0.1', port=a.port, log_level='warning', access_log=False)


if __name__ == '__main__':
    main()
