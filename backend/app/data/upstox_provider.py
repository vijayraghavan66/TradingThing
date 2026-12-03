"""Upstox V3 market-data provider using the official upstox-python-sdk.

Uses:
  - upstox_client.ApiClient + Configuration (access_token = Analytics Token)
  - MarketQuoteV3Api  → /v3/market-quote/quotes
  - HistoryV3Api      → /v3/historical-candle/{key}/{interval}/{to_date}/{from_date}
  - MarketDataStreamerV3 → wss://api.upstox.com/v3/feed/market-data-feed
  - Protobuf decoding via the SDK's compiled MarketDataFeedV3_pb2

Token stored in macOS Keychain; never logged, never in URLs.
"""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

import pandas as pd

from app.core.keychain import get_analytics_token
from app.core.logging import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
UPSTOX_V3_BASE = "https://api.upstox.com"
STALE_PRICE_SECONDS = 120

# NSE symbol → Upstox instrument key
NSE_SYMBOL_MAP: Dict[str, str] = {
    "RELIANCE.NS":    "NSE_EQ|INE002A01018",
    "TATASTEEL.NS":   "NSE_EQ|INE081A01020",
    "INFY.NS":        "NSE_EQ|INE009A01021",
    "HDFCBANK.NS":    "NSE_EQ|INE040A01034",
    "ICICIBANK.NS":   "NSE_EQ|INE090A01013",
    "SBIN.NS":        "NSE_EQ|INE062A01020",
    "BHARTIARTL.NS":  "NSE_EQ|INE397D01024",
    "ITC.NS":         "NSE_EQ|INE154A01025",
    "HINDUNILVR.NS":  "NSE_EQ|INE030A01027",
    "LT.NS":          "NSE_EQ|INE018A01030",
    "TCS.NS":         "NSE_EQ|INE467B01029",
    "AXISBANK.NS":    "NSE_EQ|INE238A01034",
    "KOTAKBANK.NS":   "NSE_EQ|INE237A01028",
    "ASIANPAINT.NS":  "NSE_EQ|INE021A01026",
    "MARUTI.NS":      "NSE_EQ|INE585B01010",
    "SUNPHARMA.NS":   "NSE_EQ|INE044A01036",
    "WIPRO.NS":       "NSE_EQ|INE075A01022",
    "NTPC.NS":        "NSE_EQ|INE733E01010",
    "BAJFINANCE.NS":  "NSE_EQ|INE296A01024",
    "JSWSTEEL.NS":    "NSE_EQ|INE019A01038",
}

INSTRUMENT_KEY_TO_SYMBOL = {v: k for k, v in NSE_SYMBOL_MAP.items()}


def nse_symbol_to_instrument_key(symbol: str) -> str:
    return NSE_SYMBOL_MAP.get(symbol.upper(), f"NSE_EQ|{symbol.upper().replace('.NS','')}")


# ---------------------------------------------------------------------------
# UpstoxClient — wraps official SDK for our async app
# ---------------------------------------------------------------------------
class UpstoxClient:
    """Upstox V3 client authenticated via Analytics Token."""

    def __init__(self) -> None:
        self.token: Optional[str] = None
        self._api_client: Any = None          # upstox_client.ApiClient
        self._mq_api: Any = None              # MarketQuoteV3Api
        self._hist_api: Any = None            # HistoryV3Api
        self._streamer: Any = None            # MarketDataStreamerV3

        # WebSocket state
        self._ws_connected: bool = False
        self._ws_authorized: bool = False
        self._subscribed: set = set()
        self._price_callbacks: List[Callable] = []
        self._last_price_ts: Dict[str, float] = {}

        # Auth state
        self.auth_valid: bool = False
        self.last_auth_check: Optional[datetime] = None

        # Data source tracking
        self._data_mode: str = "live"
        self._last_data_update: Optional[datetime] = None

        # Async bridge for WS (lazy init — no event loop at import time)
        self._ws_msg_queue: Any = None
        self._ws_loop: Optional[asyncio.AbstractEventLoop] = None
        import queue as _stdlib_queue
        self._ws_thread_queue: _stdlib_queue.Queue = _stdlib_queue.Queue()
        self._ws_reconnect_count: int = 0
        self._ws_connecting: bool = False

    # ---- lifecycle ---------------------------------------------------------

    async def initialize(self) -> bool:
        """Load token from Keychain, configure SDK ApiClient."""
        token = get_analytics_token()
        if not token:
            logger.warning("No Analytics Token in Keychain — run: python -m app.cli set")
            return False

        self.token = token

        try:
            from upstox_client import ApiClient, Configuration
        except ImportError:
            logger.error("upstox-python-sdk not installed — pip install upstox-python-sdk")
            return False

        config = Configuration()
        config.access_token = self.token
        config.host = UPSTOX_V3_BASE

        self._api_client = ApiClient(config)

        # Lazy-import APIs (correct SDK method names)
        from upstox_client import MarketQuoteV3Api, HistoryV3Api
        self._mq_api = MarketQuoteV3Api(self._api_client)
        self._hist_api = HistoryV3Api(self._api_client)

        token_preview = "configured"
        logger.info("Upstox V3 client initialized (token %s)", token_preview)
        return True

    async def close(self) -> None:
        await self.disconnect_websocket()
        self._api_client = None
        self._mq_api = None
        self._hist_api = None

    # ---- mode management ---------------------------------------------------

    @property
    def data_mode(self) -> str:
        return self._data_mode

    @data_mode.setter
    def data_mode(self, mode: str) -> None:
        if mode not in ("live", "historical", "replay"):
            raise ValueError(f"Invalid data mode: {mode}")
        self._data_mode = mode

    @property
    def ws_connected(self) -> bool:
        return self._ws_connected

    def is_stale(self, max_age_seconds: int = STALE_PRICE_SECONDS) -> bool:
        if not self._last_data_update:
            return True
        age = (datetime.now(timezone.utc) - self._last_data_update).total_seconds()
        return age > max_age_seconds

    # ---- authentication ----------------------------------------------------

    async def verify_authentication(self) -> Dict[str, Any]:
        """Verify Analytics Token against V3 market-quote endpoint.

        Uses get_full_market_quote_v3 which accepts instrument_key as query param.
        """
        if not self._api_client:
            if not await self.initialize():
                return {"success": False, "message": "No Analytics Token in Keychain"}

        test_key = "NSE_EQ|INE002A01018"
        try:
            from upstox_client import MarketQuoteV3Api
            mq = MarketQuoteV3Api(self._api_client)
            response = mq.get_full_market_quote_v3(instrument_key=test_key)
            data = response.to_dict() if hasattr(response, "to_dict") else response

            if data.get("status") == "success":
                self.auth_valid = True
                self.last_auth_check = datetime.now(timezone.utc)
                logger.info("✅ Upstox V3 authentication verified (via SDK)")
                return {"success": True, "message": "Authentication successful", "data": data}
            else:
                self.auth_valid = False
                errors = data.get("errors", [])
                err_msg = errors[0].get("message", "Unknown") if errors else "Unknown"
                return {"success": False, "message": f"Upstox error: {err_msg}"}
        except Exception as e:
            self.auth_valid = False
            return {"success": False, "message": f"Auth verification failed: {e}"}

    # ---- HTTP quotes (V3) --------------------------------------------------

    async def get_quote(self, symbol: str) -> Optional[Dict]:
        quotes = await self.get_market_quotes([symbol])
        return quotes.get(symbol)

    async def get_market_quotes(self, symbols: List[str]) -> Dict[str, Any]:
        """Batch quote fetch via V3 REST (MarketQuoteV3Api).

        The SDK returns data indexed by a colon-formatted key like
        ``NSE_EQ:RELIANCE`` rather than the pipe format we pass in
        (``NSE_EQ|INE002A01018``).  We build a reverse map so we can
        always return results indexed by the caller's yfinance-style
        symbol (RELIANCE.NS, etc.).
        """
        if not self._api_client:
            if not await self.initialize():
                return {}

        keys = [nse_symbol_to_instrument_key(s) for s in symbols]
        key_str = ",".join(keys)

        # Build a mapper from the API's colon-format keys back to our symbols.
        # The API key is e.g. "NSE_EQ:RELIANCE"; we derive it from the pipe key.
        _api_key_to_symbol: Dict[str, str] = {}
        for sym, pk in zip(symbols, keys):
            # "NSE_EQ|INE002A01018" → "NSE_EQ:RELIANCE"
            # Cheapest way: extract the NSE segment part and use the
            # symbol's yfinance name minus ".NS".
            seg = pk.split("|")[0]  # "NSE_EQ"
            short = sym.replace(".NS", "").upper()
            _api_key_to_symbol[f"{seg}:{short}"] = sym
            # Also try raw pipe key as fallback
            _api_key_to_symbol[pk] = sym

        try:
            from upstox_client import MarketQuoteV3Api
            mq = MarketQuoteV3Api(self._api_client)
            response = await asyncio.to_thread(mq.get_full_market_quote_v3, instrument_key=key_str)
            data = response.to_dict() if hasattr(response, "to_dict") else response

            if data.get("status") == "success":
                quotes = data.get("data", {})
                result: Dict[str, Any] = {}
                for api_key, q in quotes.items():
                    mapped = _api_key_to_symbol.get(api_key)
                    if mapped is None:
                        # Last resort: try substring match
                        for sym in symbols:
                            short = sym.replace(".NS", "").upper()
                            if short in api_key or api_key.endswith(f":{short}"):
                                mapped = sym
                                break
                    if mapped is None:
                        continue
                    ohlc = q.get("ohlc", {})
                    exch_ts = q.get("last_trade_time") or q.get("timestamp")
                    if exch_ts and isinstance(exch_ts, (int, float)):
                        from datetime import timezone as tz
                        exch_ts = datetime.fromtimestamp(exch_ts / 1000, tz=tz.utc).isoformat()
                    result[mapped] = {
                        "last_price": q.get("last_price"),
                        "change": q.get("net_change"),
                        "change_percent": (
                            round(q.get("net_change", 0) / q.get("ohlc", {}).get("close", 1) * 100, 2)
                            if q.get("net_change") and ohlc.get("close") else None
                        ),
                        "exchange_timestamp": exch_ts,
                        "volume": q.get("volume"),
                        "open": ohlc.get("open") if ohlc else None,
                        "high": ohlc.get("high") if ohlc else None,
                        "low": ohlc.get("low") if ohlc else None,
                        "close": ohlc.get("close") if ohlc else None,
                    }
                if result:
                    self._last_data_update = datetime.now(timezone.utc)
                return result
            else:
                logger.warning("V3 quote API error: %s", data.get("errors"))
        except Exception as e:
            logger.error("V3 quote fetch failed: %s", e)
        return {}

    # ---- historical candles (V3) -------------------------------------------

    async def get_historical_candles(
        self,
        symbol: str,
        start_date: datetime,
        end_date: datetime,
        interval: str = "days",
    ) -> pd.DataFrame:
        """Fetch OHLCV from V3 historical-candle endpoint.

        Daily:     /v3/historical-candle/{key}/days/1/{to_date}/{from_date}
        Intraday:  /v3/historical-candle/intraday/{key}/minutes/5

        Uses direct HTTP requests for reliable URL path control.
        Deduplicates and sorts candles on the API timestamp.
        """
        if not self._api_client:
            if not await self.initialize():
                return pd.DataFrame()

        instrument_key = nse_symbol_to_instrument_key(symbol)
        to_str = end_date.strftime("%Y-%m-%d")
        from_str = start_date.strftime("%Y-%m-%d")

        import re
        match = re.match(r"^(\d+)?(minute|hour|day|week|month)s?", interval)
        if match:
            step_str = match.group(1)
            unit = match.group(2) + "s"
            step = int(step_str) if step_str else 1
        else:
            unit = "days"
            step = 1

        url = f"{UPSTOX_V3_BASE}/v3/historical-candle/{instrument_key}/{unit}/{step}/{to_str}/{from_str}"
        import requests
        from zoneinfo import ZoneInfo
        headers = {"Accept": "application/json", "Authorization": f"Bearer {self.token}"}

        async def fetch(url):
            response = await asyncio.to_thread(requests.get, url, headers=headers, timeout=15)
            response.raise_for_status()
            return response.json()

        try:
            data = await fetch(url)
            # Upstox dated intraday history can omit today's completed session.
            if unit in ('minutes', 'hours') and end_date.astimezone(ZoneInfo('Asia/Kolkata')).date() == datetime.now(ZoneInfo('Asia/Kolkata')).date():
                try:
                    today = await fetch(f"{UPSTOX_V3_BASE}/v3/historical-candle/intraday/{instrument_key}/{unit}/{step}")
                    if today.get('status') == 'success' and data.get('status') == 'success':
                        data['data']['candles'].extend(today.get('data', {}).get('candles', []))
                except requests.RequestException as exc:
                    logger.warning('Current session candles unavailable for %s: %s', symbol, type(exc).__name__)

            if data.get("status") == "success":
                candle_data = data.get("data", {}).get("candles", [])
                if not candle_data:
                    return pd.DataFrame()

                df = pd.DataFrame(
                    candle_data,
                    columns=["timestamp", "open", "high", "low", "close", "volume", "open_interest"],
                )
                df["timestamp"] = pd.to_datetime(df["timestamp"])
                df = df.set_index("timestamp")
                df = df.drop(columns=["open_interest"], errors="ignore")
                df = df.astype(float)
                # Sort by timestamp and drop duplicates
                df = df.sort_index()
                df = df[~df.index.duplicated(keep="last")]
                df.attrs["source"] = "upstox_v3"
                logger.info(
                    "V3 historical: %d candles for %s (unit=%s step=%s, intraday=%s)",
                    len(df), symbol, unit, step, unit in ("minutes", "hours"),
                )
                return df
            else:
                logger.warning("V3 historical API error for %s: %s", symbol, data.get("errors"))
                return pd.DataFrame()
        except Exception as e:
            logger.error("V3 historical error for %s: %s", symbol, e)
            return pd.DataFrame()

    # ---- WebSocket V3 (MarketDataStreamerV3) -------------------------------

    def connect_websocket(self, main_loop: Optional[asyncio.AbstractEventLoop] = None) -> bool:
        """Connect using the official MarketDataStreamerV3.

        The SDK uses a synchronous websocket-client thread that calls
        back through `on()` listeners. We bridge to our asyncio loop
        via a thread-safe queue.Queue → asyncio.Queue pump.

        Auto-reconnect is handled by the on_close callback.
        """
        # Guard against concurrent connections (prevents 429 floods)
        if self._ws_connecting:
            logger.debug("WS connect already in progress — skipping")
            return False
        self._ws_connecting = True

        if not self._api_client or not self.token:
            logger.warning("Cannot connect WS — no API client or token")
            self._ws_connecting = False
            return False

        try:
            from upstox_client.feeder import MarketDataStreamerV3
        except ImportError:
            logger.error("Cannot import MarketDataStreamerV3 from SDK")
            self._ws_connecting = False
            return False

        # Store the main event loop for use in WS callbacks
        if main_loop is not None:
            self._ws_loop = main_loop
        else:
            try:
                self._ws_loop = asyncio.get_running_loop()
            except RuntimeError:
                if self._ws_loop is None:
                    logger.warning("No event loop available for WS bridge")
                self._ws_connecting = False
                return False

        if self._ws_msg_queue is None:
            self._ws_msg_queue = asyncio.Queue()

        # Thread-safe bridge queue
        import queue as std_queue
        if not hasattr(self, '_ws_thread_queue') or self._ws_thread_queue is None:
            self._ws_thread_queue = std_queue.Queue()

        # Track reconnection attempts for backoff
        self._ws_reconnect_count = 0
        self._ws_max_reconnect_delay = 60  # cap backoff at 60 s

        streamer = MarketDataStreamerV3(
            api_client=self._api_client,
            instrumentKeys=[],
            mode="ltpc",
        )

        def _enqueue(item):
            try:
                # Thread-safe: push to stdlib Queue, then schedule a pump to asyncio.Queue
                self._ws_thread_queue.put_nowait(item)
                if self._ws_loop is not None and self._ws_loop.is_running():
                    self._ws_loop.call_soon_threadsafe(self._pump_thread_queue)
            except Exception:
                pass

        def on_open():
            self._ws_connected = True
            self._ws_authorized = True
            self._ws_reconnect_count = 0
            self._ws_connecting = False
            logger.info("✅ V3 WebSocket connected (streamer)")
            _enqueue({"type": "ws_open", "instrument_key": ""})

        def on_message(message_dict):
            self._last_data_update = datetime.now(timezone.utc)
            provider_ts = time.time()
            # Parse the SDK message — extract LTP from common fields
            parsed = {"type": "ws_message"}
            ltp_val = None
            ik_val = ""
            if hasattr(message_dict, "feeds"):
                for feed_key, feed in message_dict.feeds.items():
                    if hasattr(feed, "ltpc"):
                        ltp_val = float(feed.ltpc.ltp if hasattr(feed.ltpc, "ltp") else 0)
                        ik_val = str(feed_key) if feed_key else ""
                        parsed["ltp"] = ltp_val
                        parsed["instrument_key"] = ik_val
            elif isinstance(message_dict, dict):
                parsed = {**message_dict, "type": "ws_message"}
                ltp_val = parsed.get("ltp") or parsed.get("last_price")
                ik_val = parsed.get("instrument_key", "")
            _enqueue(parsed)

            # Fan-out into shared nse_stream (non-blocking)
            if ltp_val and ik_val:
                sym = INSTRUMENT_KEY_TO_SYMBOL.get(ik_val)
                if sym is None:
                    for _ik, _s in INSTRUMENT_KEY_TO_SYMBOL.items():
                        if _ik in str(ik_val):
                            sym = _s
                            break
                if sym:
                    loop_ = self._ws_loop
                    if loop_ is not None and loop_.is_running():
                        from app.data.market_stream import nse_stream as _ns
                        import time as _tm
                        try:
                            from app import main as _m
                            _m._nse_last_price[sym + "#ws"] = _tm.time()
                        except Exception as exc:
                            logger.debug("ws freshness mark skipped: %s", exc)
                        asyncio.run_coroutine_threadsafe(
                            _ns.ingest(sym, float(ltp_val), source="upstox_ws",
                                       provider_ts=_tm.monotonic()), loop_)

        def on_error(error):
            err_str = str(error)
            # Don't reconnect on rate-limit (429)
            if "429" in err_str:
                logger.warning("V3 WebSocket rate-limited (429) — skipping reconnect")
                self._ws_connected = False
                self._ws_connecting = False
                return
            logger.error("V3 WebSocket error: %s", error)
            self._ws_connected = False

        def on_close(code, msg):
            logger.warning("V3 WebSocket closed (code=%s msg=%s)", code, msg)
            self._ws_connected = False
            self._ws_connecting = False
            _enqueue({"type": "ws_close", "code": code})
            # Do NOT auto-reconnect — REST polling via SSE price-stream handles NSE prices.
            # The scheduler will retry WS on the next pre-open warmup or scan start.

        streamer.on("open", on_open)
        streamer.on("message", on_message)
        streamer.on("error", on_error)
        streamer.on("close", on_close)

        try:
            streamer.connect()
            self._streamer = streamer
            logger.info("Upstox V3 streamer connect() called")
            return True
        except Exception as e:
            logger.error("Failed to connect V3 streamer: %s", e)
            return False

    async def ensure_websocket(self, symbols: Optional[List[str]] = None) -> bool:
        """Idempotent connect-and-subscribe — safe to call repeatedly.

        Called by the scheduler at pre-open warmup and at the start of
        every live-market scan cycle.  No manual API call needed.
        """
        if not self._api_client or not self.token:
            await self.initialize()
            if not self._api_client:
                return False

        # Connect if not already (connect_websocket is thread-safe via SDK)
        if not self._ws_connected:
            # Offload to thread — connect_websocket is synchronous
            loop = asyncio.get_running_loop()
            ok = await loop.run_in_executor(None, self.connect_websocket)
            if not ok:
                return False
            # Give the WS thread a moment
            await asyncio.sleep(0.5)

        # Subscribe to the requested symbols (renews stale subscriptions)
        if symbols:
            keys = [nse_symbol_to_instrument_key(s) for s in symbols]
            self._subscribed.update(keys)
            if self._streamer and self._ws_connected:
                try:
                    loop = asyncio.get_running_loop()
                    _keys = list(keys)
                    await loop.run_in_executor(None, self._streamer.subscribe, _keys, "ltpc")
                    logger.info("📡 WS subscribed to %d instruments", len(keys))
                except Exception as e:
                    logger.warning("WS subscribe error: %s", e)

        return self._ws_connected

    async def disconnect_websocket(self) -> None:
        """Disconnect the WebSocket streamer."""
        self._ws_connected = False
        self._ws_reconnect_count = 99  # suppress reconnection in on_close
        if self._streamer:
            try:
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, self._streamer.disconnect)
            except Exception:
                pass
            self._streamer = None
        logger.info("V3 WebSocket disconnected")

    def subscribe(self, symbols: List[str]) -> None:
        """Subscribe to real-time updates via the SDK streamer."""
        keys = [nse_symbol_to_instrument_key(s) for s in symbols]
        self._subscribed.update(keys)

        if not self._streamer or not self._ws_connected:
            if not self.connect_websocket():
                return
            # Give the WS a moment to connect before subscribing
            time.sleep(0.5)

        if self._streamer and self._ws_connected:
            try:
                self._streamer.subscribe(keys, "ltpc")
                logger.info("Subscribed to %d instruments via V3 streamer", len(keys))
            except Exception as e:
                logger.error("V3 subscribe error: %s", e)

    def unsubscribe(self, symbols: List[str]) -> None:
        keys = [nse_symbol_to_instrument_key(s) for s in symbols]
        self._subscribed.difference_update(keys)
        if self._streamer and self._ws_connected:
            try:
                self._streamer.unsubscribe(keys)
            except Exception as e:
                logger.error("V3 unsubscribe error: %s", e)

    # ---- async message pump ------------------------------------------------

    def _pump_thread_queue(self):
        """Drain the thread-safe queue into the asyncio queue (runs on event-loop thread)."""
        if self._ws_msg_queue is None:
            return
        import queue as std_queue
        try:
            while True:
                item = self._ws_thread_queue.get_nowait()
                try:
                    self._ws_msg_queue.put_nowait(item)
                except asyncio.QueueFull:
                    pass
        except std_queue.Empty:
            pass

    async def receive_ws_messages(self):
        """Yield parsed messages from the WebSocket bridge queue."""
        while True:
            try:
                msg = await asyncio.wait_for(self._ws_msg_queue.get(), timeout=1.0)
                yield msg
            except asyncio.TimeoutError:
                yield None

    def on_price_update(self, callback: Callable) -> None:
        self._price_callbacks.append(callback)


# Global singleton
upstox_client = UpstoxClient()
