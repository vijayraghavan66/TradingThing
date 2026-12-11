"""Shared Kraken market-data hub: one WebSocket, many local consumers.

Run: python -m app.marketdata.hub --state DIR --port 8020

* One public WS v2 connection (instrument + book depth 10 + trade channels).
* Checksum-verified books; invalid books are reported as non-executable.
* Exchange timestamps preserved alongside local receive time.
* Trades kept in a bounded ring with monotonically increasing sequence numbers
  so consumers can detect gaps (`/trades?after=`) .
* Reconnect with exponential backoff; disconnect/gap counters exposed.
* Read-only public data. No authenticated endpoints, no order capability.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from collections import deque
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import uvicorn
import websockets
from fastapi import FastAPI, HTTPException, Query

from app.marketdata.book import OrderBook

KRAKEN_WS = 'wss://ws.kraken.com/v2'
DEFAULT_SYMBOLS = ('BTC/USD', 'ETH/USD', 'SOL/USD', 'XRP/USD', 'DOGE/USD', 'ADA/USD', 'LINK/USD', 'LTC/USD')
EXECUTABLE_MAX_AGE_S = 2.0
TRADE_RING = 50_000


def parse_ts(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


class Hub:
    def __init__(self, symbols, depth=10):
        self.symbols = list(symbols)
        self.depth = depth
        self.books = {s: OrderBook(s, depth) for s in self.symbols}
        self.trades = deque(maxlen=TRADE_RING)
        self.seq = 0
        self.connected = False
        self.started = time.time()
        self.connects = self.disconnects = self.messages = self.resyncs = 0
        self.last_message = None
        self.last_error = None
        self.ws = None
        self.lag = deque(maxlen=2000)  # exchange->receive seconds (book updates)

    # ---- consumer views -------------------------------------------------
    def executable(self, book: OrderBook, now: float) -> tuple[bool, str | None]:
        if not self.connected:
            return False, 'feed_disconnected'
        if not book.valid:
            return False, 'book_invalid_or_resyncing'
        if book.received_ts is None or now - book.received_ts > EXECUTABLE_MAX_AGE_S * 30:
            return False, 'no_recent_observation'
        return True, None

    def snapshot(self, symbol, levels=10):
        book = self.books.get(symbol)
        if book is None:
            raise KeyError(symbol)
        now = time.time()
        ok, why = self.executable(book, now)
        v = book.view(levels)
        v.update(served_ts=now, executable=ok, reason=why,
                 age_s=None if book.received_ts is None else round(now - book.received_ts, 3))
        return v

    def trades_after(self, after, limit=5000):
        """O(limit) slice: seqs in the ring are contiguous, so the start index is arithmetic.
        (The previous full 50k-ring scan per request was the main source of fetch spikes.)"""
        ring = self.trades
        oldest = ring[0]['seq'] if ring else self.seq + 1
        start = max(0, after + 1 - oldest)
        out = [ring[i] for i in range(start, min(len(ring), start + limit))]
        # gap=True: the consumer's cursor fell out of the ring; trade history incomplete.
        return dict(seq=self.seq, gap=after > 0 and after + 1 < oldest, trades=out)

    def health(self):
        now = time.time()
        lags = sorted(self.lag)
        pct = lambda q: round(lags[min(len(lags) - 1, int(q * len(lags)))], 4) if lags else None
        fresh = sum(1 for s, b in self.books.items() if self.executable(b, now)[0]
                    and b.received_ts and now - b.received_ts <= EXECUTABLE_MAX_AGE_S * 30)
        return dict(at=now, paper_only=True, connected=self.connected, started=self.started, fresh_quotes=fresh,
                    connects=self.connects, disconnects=self.disconnects, resyncs=self.resyncs,
                    messages=self.messages, trade_seq=self.seq, last_error=self.last_error,
                    last_message_age_s=None if self.last_message is None else round(now - self.last_message, 3),
                    exchange_lag_s=dict(p50=pct(.5), p95=pct(.95), n=len(lags)),
                    books={s: dict(valid=b.valid, checksum_failures=b.checksum_failures, updates=b.updates,
                                   age_s=None if b.received_ts is None else round(now - b.received_ts, 2))
                           for s, b in self.books.items()},
                    error=None if self.connected else (self.last_error or 'disconnected'))

    # ---- feed -------------------------------------------------------------
    async def run(self):
        backoff = 1
        while True:
            try:
                async with websockets.connect(KRAKEN_WS, open_timeout=10, ping_interval=20, max_queue=4096) as ws:
                    self.ws = ws
                    self.connects += 1
                    for b in self.books.values():
                        b.valid = False
                    await ws.send(json.dumps(dict(method='subscribe', params=dict(channel='instrument', snapshot=True))))
                    await ws.send(json.dumps(dict(method='subscribe', params=dict(channel='book', symbol=self.symbols, depth=self.depth))))
                    await ws.send(json.dumps(dict(method='subscribe', params=dict(channel='trade', symbol=self.symbols, snapshot=False))))
                    self.connected = True
                    backoff = 1
                    async for raw in ws:
                        self.handle(raw, time.time())
                        for s, b in self.books.items():
                            if not b.valid and b.bids and b.checksum_failures and b.updates >= 0:
                                await self.resync(ws, s)
            except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as exc:
                self.last_error = f'{type(exc).__name__}: {exc}'[:200]
            self.connected = False
            self.ws = None
            self.disconnects += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    async def resync(self, ws, symbol):
        book = self.books[symbol]
        book.bids.clear(); book.asks.clear()
        self.resyncs += 1
        await ws.send(json.dumps(dict(method='unsubscribe', params=dict(channel='book', symbol=[symbol], depth=self.depth))))
        await ws.send(json.dumps(dict(method='subscribe', params=dict(channel='book', symbol=[symbol], depth=self.depth))))

    def handle(self, raw, received):
        self.messages += 1
        self.last_message = received
        msg = json.loads(raw, parse_float=Decimal)
        channel = msg.get('channel')
        if channel == 'instrument':
            for pair in (msg.get('data') or {}).get('pairs', []):
                b = self.books.get(pair.get('symbol'))
                if b:
                    b.price_precision = int(pair['price_precision'])
                    b.qty_precision = int(pair['qty_precision'])
        elif channel == 'book':
            for d in msg.get('data', []):
                b = self.books.get(d.get('symbol'))
                if b is None:
                    continue
                ts = parse_ts(d.get('timestamp'))
                if msg.get('type') == 'snapshot':
                    b.snapshot(d, received, ts)
                else:
                    b.update(d, received, ts)
                if ts:
                    self.lag.append(received - ts)
        elif channel == 'trade':
            for t in msg.get('data', []):
                self.seq += 1
                self.trades.append(dict(seq=self.seq, symbol=t['symbol'], side=t['side'], price=float(t['price']),
                                        qty=float(t['qty']), ord_type=t.get('ord_type'), trade_id=t.get('trade_id'),
                                        exchange_ts=parse_ts(t.get('timestamp')), received_ts=received))


def build_app(hub: Hub, state: Path | None):
    app = FastAPI(title='PaperTrade market-data hub', docs_url=None, redoc_url=None)

    async def publish_status():
        while True:
            if state:
                tmp = state / 'status.json.tmp'
                tmp.write_text(json.dumps(hub.health()))
                os.replace(tmp, state / 'status.json')
            await asyncio.sleep(5)

    @app.on_event('startup')
    async def start():
        asyncio.create_task(hub.run())
        asyncio.create_task(publish_status())

    # Handlers are `async def` so they run on the event loop between WS messages: no threadpool
    # hop, no GIL contention with the feed task, and every response is an atomic snapshot.
    @app.get('/health')
    async def health():
        return hub.health()

    @app.get('/book')
    async def book(symbol: str, levels: int = Query(10, ge=1, le=25)):
        try:
            return hub.snapshot(symbol, levels)
        except KeyError:
            raise HTTPException(404, 'unknown symbol')

    @app.get('/books')
    async def books(levels: int = Query(10, ge=1, le=25)):
        return dict(connected=hub.connected, at=time.time(), books=[hub.snapshot(s, levels) for s in hub.symbols])

    @app.get('/trades')
    async def trades(after: int = 0, limit: int = Query(5000, ge=1, le=20000)):
        return hub.trades_after(after, limit)

    @app.get('/tick')
    async def tick(after: int = 0, levels: int = Query(10, ge=1, le=25), limit: int = Query(5000, ge=1, le=20000)):
        """Books + trades in one consistent response (halves consumer round trips)."""
        return dict(connected=hub.connected, at=time.time(), books=[hub.snapshot(s, levels) for s in hub.symbols],
                    **hub.trades_after(after, limit))

    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--state', type=Path)
    ap.add_argument('--port', type=int, default=8020)
    ap.add_argument('--symbols', default=','.join(DEFAULT_SYMBOLS))
    a = ap.parse_args()
    if a.state:
        a.state.mkdir(parents=True, exist_ok=True)
    hub = Hub(a.symbols.split(','))
    uvicorn.run(build_app(hub, a.state), host='127.0.0.1', port=a.port, log_level='warning', access_log=False)


if __name__ == '__main__':
    main()
