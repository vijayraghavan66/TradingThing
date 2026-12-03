"""Shared market-data ingestion service with non-destructive fan-out.

Problem:
  The old pipeline had separate queues (Kraken _ws_queue, Upstox _ws_msg_queue)
  that were drained independently by the SSE price-stream and traders.  A tick
  consumed by one subscriber was lost to all others.

Solution:
  A single MarketStream per market that receives raw provider ticks and fans
  them out to every registered subscriber via asyncio tasks — non-blocking,
  zero-copy (each subscriber gets the same dict ref; subscribers MUST NOT
  mutate it).

Ticks flow immediately upon arrival — no polling, no artificial sleep, no
batching.  REST fallback supplements the stream only when a WS provider is
disconnected.

Latency tracking (monotonic timestamps at each hop):
  provider_ts > ingest_ts > fanout_start_ts > subscriber_receive_ts

Usage:
    from app.data.market_stream import nse_stream, crypto_stream

    # Provider side (called from WS on_message / REST poll):
    await nse_stream.ingest(symbol="RELIANCE.NS", price=1332.50, source="upstox_ws",
                            provider_ts=..., exchange_ts=...)

    # Subscriber side (SSE endpoint, trader, etc.):
    async for tick in nse_stream.subscribe(symbols=["RELIANCE.NS", "TCS.NS"]):
        ...  # non-blocking fan-out — tick is a dict

    # Metrics:
    metrics = nse_stream.metrics
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Dict, List, Optional, Set


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------
@dataclass
class StreamTick:
    """One normalised market tick flowing through the pipeline."""
    symbol: str
    price: float
    bid: Optional[float] = None
    ask: Optional[float] = None
    volume: Optional[float] = None
    source: str = "unknown"            # "upstox_ws", "upstox_rest", "kraken_ws", "kraken_rest"
    exchange_ts: Optional[str] = None   # original exchange timestamp
    provider_ts: float = 0.0            # time.monotonic() when provider received/created tick
    ingest_ts: float = 0.0              # time.monotonic() when MarketStream.ingest() was called
    ingest_wall_ms: float = 0.0         # time.time()*1000 at ingest (comparable with browser Date.now())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "last_price": self.price,
            "bid": self.bid,
            "ask": self.ask,
            "volume": self.volume,
            "source": self.source,
            "exchange_timestamp_provided": bool(self.exchange_ts),
            "timestamp": self.exchange_ts or datetime.now(timezone.utc).isoformat(),
            "provider_ts": self.provider_ts,
            "ingest_ts": self.ingest_ts,
            "ingest_wall_ms": self.ingest_wall_ms,
        }


@dataclass
class StreamMetrics:
    """Per-market latency counters."""
    ticks_ingested: int = 0
    ticks_dropped: int = 0
    subscribers: int = 0
    avg_provider_to_ingest_ms: float = 0.0
    last_tick_ts: float = 0.0
    ticks_per_second: float = 0.0

    # Rolling window for tps calculation
    _tps_window: List[float] = field(default_factory=list)
    _tps_window_max: int = 50

    def record(self, provider_ts: float, ingest_ts: float) -> None:
        self.ticks_ingested += 1
        latency = (ingest_ts - provider_ts) * 1000  # ms
        # Exponential moving average
        alpha = 0.1
        self.avg_provider_to_ingest_ms = (
            alpha * latency + (1 - alpha) * self.avg_provider_to_ingest_ms
        )
        self.last_tick_ts = ingest_ts
        # Ticks per second (sliding window)
        now = time.monotonic()
        self._tps_window.append(now)
        # Prune window older than 10 s
        cutoff = now - 10
        self._tps_window = [t for t in self._tps_window if t > cutoff]
        if len(self._tps_window) > 1:
            span = self._tps_window[-1] - self._tps_window[0]
            self.ticks_per_second = len(self._tps_window) / span if span > 0 else 0


# ---------------------------------------------------------------------------
# MarketStream — single ingestion point, multiple subscribers
# ---------------------------------------------------------------------------
class MarketStream:
    """Fan-out stream for one market (NSE or crypto).

    Providers call `ingest()`.  Subscribers call `subscribe()`.
    """

    def __init__(self, market: str, max_queue: int = 512) -> None:
        self.market = market
        self._subscribers: Dict[int, asyncio.Queue] = {}
        self._sub_symbols: Dict[int, Set[str]] = {}  # per-subscriber filter
        self._next_id = 0
        self._max_queue = max_queue
        self.metrics = StreamMetrics()
        self.latest: Dict[str, StreamTick] = {}

    # ---- provider API ------------------------------------------------------

    async def ingest(
        self,
        symbol: str,
        price: float,
        source: str = "unknown",
        bid: Optional[float] = None,
        ask: Optional[float] = None,
        volume: Optional[float] = None,
        provider_ts: float = 0.0,
        exchange_ts: Optional[str] = None,
    ) -> None:
        """Called by WS callbacks / REST pollers on every tick.

        Fans out immediately to ALL subscribers — non-blocking (put_nowait).
        Subscribers filter by symbol themselves.
        """
        import logging as _mod_log
        _l = _mod_log.getLogger("market_stream.ingest")
        
        ingest_ts = time.monotonic()
        if provider_ts == 0.0:
            provider_ts = ingest_ts

        self.metrics.record(provider_ts, ingest_ts)

        tick = StreamTick(
            symbol=symbol,
            price=price,
            bid=bid,
            ask=ask,
            volume=volume,
            source=source,
            exchange_ts=exchange_ts,
            provider_ts=provider_ts,
            ingest_ts=ingest_ts,
            ingest_wall_ms=time.time() * 1000.0,
        )

        self.latest[symbol] = tick
        tick_dict = tick.to_dict()

        # Debug: first 20 ticks
        if self.metrics.ticks_ingested <= 20:
            _l.info("%s ingest: %s @ %.2f (source=%s, subs=%d)",
                      self.market, symbol, price, source, len(self._subscribers))

        # Fan-out to all subscribers
        dead: List[int] = []
        for sub_id, q in self._subscribers.items():
            sub_symbols = self._sub_symbols.get(sub_id)
            # If subscriber specified symbols, filter; otherwise all ticks
            if sub_symbols and symbol not in sub_symbols:
                continue
            try:
                q.put_nowait(tick_dict)
            except asyncio.QueueFull:
                self.metrics.ticks_dropped += 1
                # Drop oldest to make room (favour freshness)
                try:
                    q.get_nowait()
                    q.put_nowait(tick_dict)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    _l.exception("Subscriber queue failed after overflow")
            except Exception:
                dead.append(sub_id)

        # Lazy-clean dead subscribers
        for sid in dead:
            self._unsubscribe(sid)

    # ---- subscriber API ----------------------------------------------------

    async def subscribe(self, symbols: Optional[List[str]] = None) -> AsyncIterator[Dict[str, Any]]:
        """Subscribe to this market stream.  Yields StreamTick.to_dict().

        Subscriber creates a private asyncio.Queue that receives a shallow copy
        of every tick ingested, filtered by `symbols` (if provided).
        """
        sub_id = self._next_id
        self._next_id += 1

        q: asyncio.Queue = asyncio.Queue(maxsize=self._max_queue)
        self._subscribers[sub_id] = q
        if symbols:
            self._sub_symbols[sub_id] = set(symbols)
        self.metrics.subscribers = len(self._subscribers)

        try:
            while True:
                try:
                    tick = await asyncio.wait_for(q.get(), timeout=15)
                    yield tick
                except asyncio.TimeoutError:
                    # Send heartbeat to keep SSE alive
                    yield {"heartbeat": True}
        except asyncio.CancelledError:
            pass
        finally:
            self._unsubscribe(sub_id)

    def attach(self, queue: "asyncio.Queue", symbols: Optional[List[str]] = None) -> int:
        """Register an externally-owned queue as a (non-destructive) subscriber."""
        sub_id = self._next_id
        self._next_id += 1
        self._subscribers[sub_id] = queue
        if symbols:
            self._sub_symbols[sub_id] = set(symbols)
        self.metrics.subscribers = len(self._subscribers)
        return sub_id

    def detach(self, sub_id: int) -> None:
        self._unsubscribe(sub_id)

    def _unsubscribe(self, sub_id: int) -> None:
        self._subscribers.pop(sub_id, None)
        self._sub_symbols.pop(sub_id, None)
        self.metrics.subscribers = len(self._subscribers)

    def get_metrics(self) -> Dict[str, Any]:
        m = self.metrics
        return {
            "market": self.market,
            "ticks_ingested": m.ticks_ingested,
            "ticks_dropped": m.ticks_dropped,
            "subscribers": m.subscribers,
            "avg_provider_to_ingest_ms": round(m.avg_provider_to_ingest_ms, 2),
            "ticks_per_second": round(m.ticks_per_second, 2),
            "last_tick_age_s": round(time.monotonic() - m.last_tick_ts, 3) if m.last_tick_ts else None,
        }


# ---------------------------------------------------------------------------
# Global singletons
# ---------------------------------------------------------------------------
nse_stream = MarketStream("nse")
crypto_stream = MarketStream("crypto")

