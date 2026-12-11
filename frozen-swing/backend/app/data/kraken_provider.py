"""Kraken market-data provider — free public REST + WebSocket (no API key needed).

REST API:  https://docs.kraken.com/rest/
WebSocket: wss://ws.kraken.com/v2  (ticker, OHLC, trade channels)

Used for crypto paper trading only.  Never submits real orders.
"""

from __future__ import annotations

import asyncio
import json
from math import isfinite
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

import pandas as pd
import requests
import websockets

from app.core.logging import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Kraken symbol mapping — our internal keys → Kraken REST/WS symbols
# ---------------------------------------------------------------------------
KRAKEN_SYMBOLS = {
    "BTC/USD":   "XXBTZUSD",
    "ETH/USD":   "XETHZUSD",
    "SOL/USD":   "SOLUSD",
    "DOGE/USD":  "XDGUSD",
    "ADA/USD":   "ADAUSD",
    "DOT/USD":   "DOTUSD",
    "LINK/USD":  "LINKUSD",
    "XRP/USD":   "XRPUSD",
    "LTC/USD":   "XLTCZUSD",
}

# User-facing display symbols
DISPLAY_SYMBOLS = list(KRAKEN_SYMBOLS.keys())

# Kraken REST base URL (public, no auth)
KRAKEN_REST = "https://api.kraken.com/0/public"

# Kraken V2 WebSocket (public, no auth)
KRAKEN_WS = "wss://ws.kraken.com/v2"

# Default fee schedule (Kraken spot: 0.16 % maker / 0.26 % taker)
MAKER_FEE = 0.0016
TAKER_FEE = 0.0026

# Stale threshold — 60 s for crypto (24/7 market)
STALE_THRESHOLD_S = 60


# ---------------------------------------------------------------------------
# Kraken Provider
# ---------------------------------------------------------------------------
class KrakenProvider:
    """Free public Kraken data — REST quotes + WebSocket streaming."""

    def __init__(self) -> None:
        # REST state
        self._last_rest_update: float = 0.0
        self._quotes: Dict[str, Dict[str, Any]] = {}
        self._rest_ok: bool = False

        # WebSocket state
        self._ws: Optional[websockets.WebSocketClientProtocol] = None
        self._ws_task: Optional[asyncio.Task] = None
        self._ws_connected: bool = False
        self._ws_message_count: int = 0
        self._ws_last_msg: float = 0.0
        self._ws_last_error: Optional[str] = None
        self._ws_queue: asyncio.Queue = asyncio.Queue(maxsize=1000)

        # Subscribed symbols
        self._ws_symbols: Set[str] = set()

        # Per-symbol freshness (monotonic timestamp of last WS tick by internal symbol)
        self._symbol_last_tick: Dict[str, float] = {}
        self._last_key: Dict[str, tuple] = {}

    # ------------------------------------------------------------------
    # REST — market quotes
    # ------------------------------------------------------------------
    async def get_quotes(
        self, symbols: Optional[List[str]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Fetch live ticker via Kraken REST.  No API key needed.

        Returns: {our_symbol: {bid, ask, last, volume, timestamp}}
        """
        if symbols is None:
            symbols = DISPLAY_SYMBOLS[:10]

        kraken_symbols = []
        reverse: Dict[str, str] = {}
        for s in symbols:
            ks = KRAKEN_SYMBOLS.get(s)
            if ks:
                kraken_symbols.append(ks)
                reverse[ks] = s

        if not kraken_symbols:
            return {}

        pairs = ",".join(kraken_symbols)
        url = f"{KRAKEN_REST}/Ticker?pair={pairs}"

        try:
            resp = await asyncio.to_thread(
                requests.get, url, timeout=10,
                headers={"Accept": "application/json"},
            )
            data = resp.json()
        except Exception as exc:
            logger.warning("Kraken REST error: %s", exc)
            return {}

        if data.get("error"):
            # Batch may fail due to one invalid pair — retry individually
            logger.warning("Kraken REST batch error: %s — retrying individually", str(data["error"])[:80])
            batch_results: Dict[str, Dict] = {}
            for ks, our in reverse.items():
                try:
                    resp2 = await asyncio.to_thread(
                        requests.get, f"{KRAKEN_REST}/Ticker?pair={ks}", timeout=10,
                        headers={"Accept": "application/json"},
                    )
                    d2 = resp2.json()
                    if d2.get("result") and not d2.get("error"):
                        ticker = d2["result"].get(ks)
                        if ticker:
                            ask = float(ticker["a"][0])
                            bid = float(ticker["b"][0])
                            last = float(ticker["c"][0])
                            vol = float(ticker["v"][1])
                            batch_results[our] = {
                                "symbol": our, "bid": bid, "ask": ask,
                                "last_price": last if last > 0 else round((bid + ask) / 2, 6),
                                "spread": round(ask - bid, 6),
                                "spread_pct": round((ask - bid) / bid * 100, 4) if bid > 0 else 0.0,
                                "volume_24h": vol,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                                "source": "kraken_rest",
                            }
                except Exception:
                    pass
            if batch_results:
                self._last_rest_update = time.monotonic()
                self._rest_ok = True
                for our, q in batch_results.items():
                    self._quotes[our] = q
                return batch_results
            return {}

        results: Dict[str, Dict] = {}
        for ks, ticker in data.get("result", {}).items():
            our = reverse.get(ks)
            if not our:
                continue
            ask = float(ticker["a"][0])
            bid = float(ticker["b"][0])
            last = float(ticker["c"][0])
            vol = float(ticker["v"][1])  # 24h volume
            results[our] = {
                "symbol": our,
                "bid": bid,
                "ask": ask,
                "last_price": last if last > 0 else round((bid + ask) / 2, 6),
                "spread": round(ask - bid, 6),
                "spread_pct": round((ask - bid) / bid * 100, 4) if bid > 0 else 0.0,
                "volume_24h": vol,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "source": "kraken_rest",
            }
            self._quotes[our] = results[our]

        self._last_rest_update = time.monotonic()
        self._rest_ok = True
        return results

    async def get_quote(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Get a single quote."""
        quotes = await self.get_quotes([symbol])
        return quotes.get(symbol)

    def is_stale(self, threshold_s: int = STALE_THRESHOLD_S) -> bool:
        """True if last REST quote is older than threshold_s."""
        if self._last_rest_update == 0:
            return True
        return (time.monotonic() - self._last_rest_update) > threshold_s

    def is_symbol_stale(self, symbol: str, threshold_s: int = STALE_THRESHOLD_S) -> bool:
        """True unless this symbol has a recent ticker on the current socket."""
        last = self._symbol_last_tick.get(symbol)
        if not self._ws_connected or last is None:
            return True
        return (time.monotonic() - last) > threshold_s

    # ------------------------------------------------------------------
    # REST — historical OHLC candles
    # ------------------------------------------------------------------
    async def get_historical(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
        interval: int = 1440,  # minutes: 1, 5, 15, 30, 60, 240, 1440, 10080
    ) -> pd.DataFrame:
        """Fetch OHLC candles via Kraken REST.

        Interval options (minutes): 1, 5, 15, 30, 60, 240, 1440 (1d), 10080 (1w), 21600.
        Max 720 candles per request.
        """
        ks = KRAKEN_SYMBOLS.get(symbol)
        if not ks:
            logger.warning("Unknown Kraken symbol: %s", symbol)
            return pd.DataFrame()

        # Kraken expects Unix timestamps in seconds
        since = int(start.timestamp())
        url = f"{KRAKEN_REST}/OHLC?pair={ks}&interval={interval}&since={since}"

        try:
            resp = await asyncio.to_thread(
                requests.get, url, timeout=15,
                headers={"Accept": "application/json"},
            )
            data = resp.json()
        except Exception as exc:
            logger.error("Kraken OHLC %s: %s", symbol, exc)
            return pd.DataFrame()

        if data.get("error"):
            logger.warning("Kraken OHLC error: %s", data["error"])
            return pd.DataFrame()

        result_key = list(data.get("result", {}).keys())[0] if data.get("result") else None
        if not result_key or result_key == "last":
            return pd.DataFrame()

        candles = data["result"][result_key]
        if not candles:
            return pd.DataFrame()

        rows = []
        for c in candles:
            ts = datetime.fromtimestamp(c[0], tz=timezone.utc)
            if ts > end:
                break
            rows.append({
                "timestamp": ts,
                "open": float(c[1]),
                "high": float(c[2]),
                "low": float(c[3]),
                "close": float(c[4]),
                "volume": float(c[6]),
                "symbol": symbol,
            })

        df = pd.DataFrame(rows)
        if df.empty:
            return df

        # Deduplicate and sort
        df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        df.attrs["source"] = "kraken"
        logger.info("Kraken OHLC: %s %d candles (%s)", symbol, len(df), interval)
        return df

    # ------------------------------------------------------------------
    # WebSocket — real-time ticker streaming
    # ------------------------------------------------------------------
    async def connect_websocket(self, symbols=None):
        if not hasattr(self, '_connect_lock'):
            self._connect_lock = asyncio.Lock()
        async with self._connect_lock:
            if self._ws_task and not self._ws_task.done() and not self._ws_connected:
                if self._ws_task is not asyncio.current_task():
                    self._ws_symbols.update(symbols or DISPLAY_SYMBOLS[:5])
                    return False  # The existing reader owns reconnect and backoff.
            return await self._connect_websocket(symbols)

    async def _connect_websocket(
        self, symbols: Optional[List[str]] = None,
    ) -> bool:
        """Connect to Kraken V2 WebSocket and subscribe to ticker."""
        if symbols is None:
            symbols = DISPLAY_SYMBOLS[:5]

        if self._ws_connected and self._ws:
            # Already connected — just subscribe new symbols
            new_syms = set(symbols) - self._ws_symbols
            if new_syms:
                await self._ws_subscribe(new_syms)
                self._ws_symbols.update(new_syms)
            return True

        self._ws_symbols = set(symbols)

        try:
            self._ws = await asyncio.wait_for(
                websockets.connect(
                    KRAKEN_WS,
                    max_size=2**20,
                    ping_interval=30,
                    ping_timeout=10,
                    close_timeout=5,
                ),
                timeout=15,
            )
            self._symbol_last_tick.clear()
            self._last_key.clear()
            self._ws_connected = True
            self._ws_last_msg = time.monotonic()
            self._ws_last_error = None

            # Subscribe
            await self._ws_subscribe(self._ws_symbols)

            # Start reader loop
            self._ws_task = asyncio.create_task(self._ws_reader())
            logger.info("📡 Kraken WS connected — %d symbols", len(self._ws_symbols))
            from app.core.events import publish_connection
            publish_connection("crypto", "websocket", "connected", f"{len(self._ws_symbols)} symbols")
            return True

        except (Exception, asyncio.CancelledError) as exc:
            socket, self._ws = self._ws, None
            self._ws_connected = False
            if socket is not None:
                try:
                    await asyncio.wait_for(socket.close(), timeout=3)
                except (OSError, TimeoutError, websockets.ConnectionClosed):
                    logger.warning('Kraken socket cleanup failed')
            if isinstance(exc, asyncio.CancelledError):
                raise
            self._ws_last_error = str(exc)
            logger.error("Kraken WS connect failed: %s", exc)
            from app.core.events import publish_connection
            publish_connection("crypto", "websocket", "disconnected", str(exc)[:100])
            return False

    async def disconnect_websocket(self) -> None:
        """Cleanly close the WebSocket."""
        self._ws_connected = False
        if self._ws_task:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except (asyncio.CancelledError, Exception):
                pass
            self._ws_task = None
        if self._ws:
            try:
                await asyncio.wait_for(self._ws.close(), timeout=3)
            except Exception:
                pass
            self._ws = None

    @property
    def ws_connected(self) -> bool:
        return self._ws_connected

    @property
    def ws_stale(self) -> bool:
        if not self._ws_connected:
            return True
        latest_ticker = max(self._symbol_last_tick.values(), default=0)
        return time.monotonic() - latest_ticker > STALE_THRESHOLD_S

    @property
    def ws_message_count(self) -> int:
        return self._ws_message_count

    async def _ws_subscribe(self, symbols: Set[str]) -> None:
        if not self._ws:
            return
        # Kraken V2 WebSocket expects symbols like "BTC/USD", "ETH/USD", etc.
        ws_symbols = [s for s in symbols if s in KRAKEN_SYMBOLS]
        if not ws_symbols:
            return
        sub = {
            "method": "subscribe",
            "params": {
                "channel": "ticker",
                "symbol": ws_symbols,
            },
        }
        await self._ws.send(json.dumps(sub))
        logger.debug("Kraken WS subscribed: %s", ws_symbols)

    async def _ws_reader(self) -> None:
        """Read loop — parses ticker messages, pushes into queue + market_stream."""
        logger.info("Kraken WS reader loop started")
        while self._ws_connected and self._ws:
            try:
                raw = await asyncio.wait_for(self._ws.recv(), timeout=30)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                raise
            except websockets.ConnectionClosed:
                break
            except (OSError, RuntimeError) as exc:
                logger.warning('Kraken WS read failed: %s', type(exc).__name__)
                break

            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue

            if not isinstance(msg, dict):
                continue
            self._ws_last_msg = time.monotonic()
            self._ws_message_count += 1

            # Periodic WS tick event (every 50 messages)
            if self._ws_message_count % 50 == 0:
                from app.core.events import publish_ws_tick
                publish_ws_tick("crypto", self._ws_message_count, list(self._ws_symbols)[:3])

            ch = msg.get("channel")
            if ch == "ticker" and "data" in msg:
                provider_ts = time.monotonic()
                for d in msg['data'] if isinstance(msg['data'], list) else ():
                    if not isinstance(d, dict):
                        continue
                    sym = d.get('symbol')
                    if isinstance(sym, str) and sym in KRAKEN_SYMBOLS:
                        try:
                            bid, ask, last = (float(d[k]) for k in ('bid', 'ask', 'last'))
                            volume = float(d.get('volume', 0))
                            if not all(map(isfinite, (bid, ask, last, volume))) or not (0 < bid <= ask and last > 0 and volume >= 0):
                                raise ValueError('Invalid price or volume')
                        except (KeyError, ValueError, TypeError, OverflowError):
                            logger.warning('Invalid Kraken ticker skipped for %s', sym)
                            continue
                        tick = {
                            "symbol": sym,
                            "bid": bid,
                            "ask": ask,
                            "last_price": round(last, 6),
                            "spread": round(ask - bid, 6),
                            "volume_24h": volume,
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "source": "kraken_ws",
                        }
                        key = (tick["bid"], tick["ask"], tick["last_price"])
                        self._symbol_last_tick[sym] = time.monotonic()
                        if self._last_key.get(sym) == key:
                            continue  # genuine ticker refresh, but no new price event
                        self._last_key[sym] = key
                        tick["exchange_ts"] = d.get("timestamp") or msg.get("timestamp")
                        self._quotes[sym] = tick
                        from app.data.market_stream import crypto_stream
                        await crypto_stream.ingest(
                            sym, tick["last_price"], source="kraken_ws",
                            bid=bid, ask=ask, volume=tick["volume_24h"],
                            provider_ts=provider_ts,
                            exchange_ts=tick["exchange_ts"],
                        )

        # Reconnect on close (exponential backoff, indefinite retry).
        self._ws_connected = False
        if self._ws is not None:
            try:
                await asyncio.wait_for(self._ws.close(), timeout=3)
            except (OSError, TimeoutError, websockets.ConnectionClosed):
                logger.warning('Kraken socket cleanup failed before reconnect')
        self._ws = None
        backoff = 5
        max_backoff = 60
        reconnect_attempt = 0
        saved_symbols = list(self._ws_symbols) if self._ws_symbols else []
        while saved_symbols:
            reconnect_attempt += 1
            jitter = (hash(str(reconnect_attempt)) % 1000) / 1000.0  # 0-1s random jitter
            wait = min(backoff, max_backoff) + jitter
            logger.warning(
                "📡 Kraken WS disconnected — reconnecting in %.1fs (attempt %d)",
                wait, reconnect_attempt,
            )
            await asyncio.sleep(wait)
            try:
                ok = await self.connect_websocket(list(self._ws_symbols))
                if ok:
                    logger.info("📡 Kraken WS reconnected (attempt %d)", reconnect_attempt)
                    return
            except Exception as exc:
                logger.debug("Kraken WS reconnect error: %s", exc)
            # Exponential backoff, reset after 2 min of trying (= 10 attempts at 60s)
            backoff = min(backoff * 2, max_backoff)



# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
kraken_client = KrakenProvider()
