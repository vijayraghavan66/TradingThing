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
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from math import isfinite
from typing import Any, Dict, List, Optional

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
    "ICICIBANK.NS":   "NSE_EQ|INE090A01021",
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

        self._ws_connected = False
        self._ws_connecting = False
        self._subscribed: set[str] = set()
        self._ws_desired: set[str] = set()
        self._ws_lock = asyncio.Lock()
        self._ws_inbox: asyncio.Queue | None = None
        self._ws_worker: asyncio.Task | None = None
        self._ws_pending = threading.BoundedSemaphore(512)
        self._ws_retry_at = 0.0
        self._ws_deadline = 0.0
        self._ws_failures = 0
        self._ws_opened_at = 0.0
        self._ws_auth_blocked = False
        self._ws_last_error: str | None = None
        self._ws_attempts = 0
        self._ws_messages = 0
        self._ws_dropped = 0
        self._ws_symbols: dict[str, dict] = {}

        # Auth state
        self.auth_valid: bool = False
        self.last_auth_check: Optional[datetime] = None

        # Data source tracking
        self._data_mode: str = "live"
        self._last_data_update: Optional[datetime] = None

    # ---- lifecycle ---------------------------------------------------------

    async def initialize(self) -> bool:
        """Load token from Keychain, configure SDK ApiClient."""
        token = get_analytics_token()
        if not token:
            logger.warning("No Analytics Token in Keychain — run: python -m app.cli set")
            return False

        if self.token != token:
            self._ws_auth_blocked = False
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

    @property
    def has_websocket_resources(self) -> bool:
        return self._streamer is not None or self._ws_worker is not None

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
            response = await asyncio.to_thread(mq.get_full_market_quote_v3, instrument_key=test_key, _request_timeout=10)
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
            logger.warning('Upstox authentication verification failed (%s, HTTP %s)', type(e).__name__, getattr(e, 'status', None))
            return {"success": False, "message": "Upstox authentication request failed"}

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
        result = {}
        for offset in range(0, len(symbols), 50):
            batch = symbols[offset:offset + 50]
            result.update(await self.get_quotes_by_key(
                {s: nse_symbol_to_instrument_key(s) for s in batch}, operational=True))
        return result

    async def get_quotes_by_key(self, instruments: Dict[str, str], *, operational=False) -> Dict[str, Any]:
        """Read-only quotes; operational batches stay small, research uses bulk quotes."""
        # Upstox documents 500 keys per full quote. Keep research below that ceiling.
        if not instruments or len(instruments) > (50 if operational else 250):
            return {}
        if not self._api_client and not await self.initialize():
            return {}
        symbols, keys = zip(*instruments.items())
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
            response = await asyncio.to_thread(mq.get_full_market_quote_v3, instrument_key=key_str, _request_timeout=10)
            data = response.to_dict() if hasattr(response, "to_dict") else response

            if data.get("status") == "success":
                quotes = data.get("data", {})
                result: Dict[str, Any] = {}
                for api_key, q in quotes.items():
                    token = q.get('instrument_token')
                    mapped = _api_key_to_symbol.get(token) or _api_key_to_symbol.get(api_key)
                    if mapped is None:
                        continue
                    ohlc = q.get('ohlc') or {}
                    depth = q.get('depth') or {}
                    bid = (depth.get('buy') or [{}])[0]
                    ask = (depth.get('sell') or [{}])[0]
                    exch_ts = q.get('last_trade_time') or q.get('timestamp')
                    result[mapped] = {
                        "last_price": q.get("last_price"),
                        "change": q.get("net_change"),
                        "change_percent": (
                            round(q['net_change'] / ohlc['close'] * 100, 2)
                            if q.get("net_change") and ohlc.get("close") else None
                        ),
                        "exchange_timestamp": exch_ts,
                        "volume": q.get("volume"),
                        "quote_timestamp": q.get("timestamp"),
                        "bid": bid.get('price'), "ask": ask.get('price'),
                        "bid_qty": bid.get('quantity'), "ask_qty": ask.get('quantity'),
                        "open": ohlc.get("open") if ohlc else None,
                        "high": ohlc.get("high") if ohlc else None,
                        "low": ohlc.get("low") if ohlc else None,
                        "close": ohlc.get("close") if ohlc else None,
                    }
                if result and operational:
                    self._last_data_update = datetime.now(timezone.utc)
                return result
            else:
                logger.warning("V3 quote API error: %s", data.get("errors"))
        except Exception as e:
            status = getattr(e, 'status', None)
            if operational and status in (401, 403, '401', '403'):
                self.auth_valid = False
            logger.warning('Upstox quote request failed (%s, HTTP %s)', type(e).__name__, status)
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

    # ---- WebSocket V3 (official SDK) ---------------------------------------

    async def ensure_websocket(self, symbols: Optional[List[str]] = None) -> bool:
        """Advance the single feed connection without waiting for a handshake."""
        async with self._ws_lock:
            for symbol in symbols or []:
                if symbol.upper() in NSE_SYMBOL_MAP:
                    self._ws_desired.add(NSE_SYMBOL_MAP[symbol.upper()])
            now = time.monotonic()
            if self._ws_connecting and now >= self._ws_deadline:
                self._ws_failed('handshake_timeout', now)
            if self._streamer and not (self._ws_connected or self._ws_connecting):
                await self._close_streamer()
            if self._ws_connected:
                extra = self._ws_desired - self._subscribed
                if extra:
                    try:
                        await asyncio.to_thread(self._streamer.subscribe, sorted(extra), 'ltpc')
                    except Exception as exc:
                        self._ws_failed(type(exc).__name__, now)
                    else:
                        if self._ws_connected:
                            self._subscribed.update(extra)
                return self._ws_connected
            if (self._ws_connecting or now < self._ws_retry_at or self._ws_auth_blocked
                    or not self._ws_desired):
                return False
            if not self._api_client and not await self.initialize():
                self._ws_failed('credentials_unavailable', now)
                return False

            from upstox_client.feeder import MarketDataStreamerV3
            if self._ws_worker is None or self._ws_worker.done():
                self._ws_inbox = asyncio.Queue(maxsize=512)
                self._ws_worker = asyncio.create_task(self._read_ws(), name='upstox-v3-feed')
            loop = asyncio.get_running_loop()
            keys = set(self._ws_desired)
            streamer = MarketDataStreamerV3(self._api_client, sorted(keys), 'ltpc')
            # The SDK otherwise starts its own retries (including on close after 429).
            streamer.auto_reconnect(False)

            def dispatch(callback, *args):
                if not loop.is_closed():
                    try:
                        loop.call_soon_threadsafe(callback, streamer, *args)
                    except RuntimeError:
                        if not loop.is_closed():
                            raise

            def message(payload):
                received_mono, received_wall = time.monotonic(), time.time()
                if self._ws_pending.acquire(blocking=False):
                    dispatch(self._queue_ws, payload, received_mono, received_wall)
                else:
                    self._ws_dropped += 1

            streamer.on('open', lambda: dispatch(self._ws_open, keys))
            streamer.on('message', message)
            streamer.on('error', lambda error: dispatch(self._ws_error, error))
            streamer.on('close', lambda code, _reason: dispatch(self._ws_closed, code))
            self._streamer = streamer  # register before callbacks can run
            self._ws_connecting = True
            self._ws_deadline = now + 20
            self._ws_attempts += 1
            try:
                await asyncio.to_thread(streamer.connect)
            except Exception as exc:
                self._ws_error(streamer, exc)
            return self._ws_connected

    def _ws_open(self, streamer, keys):
        if streamer is not self._streamer or not self._ws_connecting:
            return
        self._ws_connected = True
        self._ws_connecting = False
        self._ws_opened_at = time.monotonic()
        self._subscribed = keys  # SDK sends initial subscriptions before emitting open
        logger.info('Upstox V3 socket opened; requested %d LTPC instruments', len(keys))

    def _ws_failed(self, reason, now, retry_after=0):
        self._ws_connected = self._ws_connecting = False
        self._subscribed.clear()
        self._ws_last_error = reason
        self._ws_failures += 1
        base = 120 if reason == 'HTTP 429' else 15
        delay = max(retry_after, min(600, base * 2 ** min(self._ws_failures - 1, 6)))
        self._ws_retry_at = max(self._ws_retry_at, now + delay)
        logger.warning('Upstox V3 feed unavailable (%s); retry deferred at least %.0fs', reason, delay)

    def _ws_error(self, streamer, error):
        if streamer is not self._streamer or not (self._ws_connected or self._ws_connecting):
            return
        status = getattr(error, 'status_code', None)
        retry_after = 0
        for key, value in (getattr(error, 'resp_headers', None) or {}).items():
            if key.lower() == 'retry-after':
                try:
                    retry_after = float(value)
                except (TypeError, ValueError):
                    try:
                        retry_after = parsedate_to_datetime(value).timestamp() - time.time()
                    except (TypeError, ValueError, OverflowError):
                        pass
        if status == 401:
            self._ws_auth_blocked = True  # cleared on credential change, not by REST success
        # SDK exceptions can contain headers or signed redirect URLs; don't log raw values.
        self._ws_failed(f'HTTP {status}' if status else type(error).__name__, time.monotonic(), retry_after)

    def _ws_closed(self, streamer, code):
        if streamer is self._streamer and (self._ws_connected or self._ws_connecting):
            self._ws_failed(f'closed ({code})', time.monotonic())

    async def _close_streamer(self):
        streamer, self._streamer = self._streamer, None
        if streamer and streamer.feeder:
            try:
                await asyncio.to_thread(streamer.disconnect)
            except Exception as exc:
                logger.warning('Upstox V3 disconnect failed (%s)', type(exc).__name__)

    async def disconnect_websocket(self) -> None:
        async with self._ws_lock:
            self._ws_connected = self._ws_connecting = False
            self._subscribed.clear()
            await self._close_streamer()
            if self._ws_worker:
                self._ws_worker.cancel()
                await asyncio.gather(self._ws_worker, return_exceptions=True)
                self._ws_worker = None
            self._ws_inbox = None

    def _queue_ws(self, streamer, payload, received_mono, received_wall):
        self._ws_pending.release()
        if streamer is not self._streamer or not self._ws_connected or self._ws_inbox is None:
            return
        try:
            self._ws_inbox.put_nowait((streamer, payload, received_mono, received_wall))
        except asyncio.QueueFull:
            self._ws_dropped += 1

    async def _read_ws(self):
        while True:
            streamer, payload, received_mono, received_wall = await self._ws_inbox.get()
            if streamer is self._streamer and self._ws_connected:
                try:
                    await self._ingest_ws(payload, received_mono, received_wall)
                except Exception as exc:
                    logger.warning('Upstox V3 market event processing failed (%s)', type(exc).__name__)

    async def _ingest_ws(self, payload, received_mono, received_wall):
        from app.data.market_stream import nse_stream
        from app.engine.quote_safety import exchange_epoch, fresh
        self._ws_messages += 1
        if not isinstance(payload, dict) or not isinstance(payload.get('feeds'), dict):
            return  # market status messages aren't market ticks
        for key, feed in payload['feeds'].items():
            symbol = INSTRUMENT_KEY_TO_SYMBOL.get(key)
            if key not in self._subscribed or not symbol or not isinstance(feed, dict):
                continue
            ltpc = feed.get('ltpc')
            if not isinstance(ltpc, dict):
                continue
            stamp = exchange_epoch(ltpc.get('ltt'))
            try:
                price = float(ltpc['ltp'])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if not isfinite(price) or price <= 0 or not fresh(stamp, STALE_PRICE_SECONDS, received_wall):
                continue
            previous = self._ws_symbols.get(symbol, {})
            if stamp < previous.get('exchange_epoch', 0) or (stamp, price) == (previous.get('exchange_epoch'), previous.get('price')):
                continue
            exchange_iso = datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat()
            await nse_stream.ingest(symbol, price, source='upstox_ws',
                                    exchange_ts=exchange_iso, provider_ts=received_mono)
            self._ws_symbols[symbol] = dict(
                count=previous.get('count', 0) + 1, price=price, exchange_epoch=stamp,
                received_mono=received_mono, exchange_timestamp=exchange_iso,
                ltt_to_receipt_ms=round((received_wall - stamp) * 1000, 3),
            )
            self._last_data_update = datetime.fromtimestamp(received_wall, tz=timezone.utc)
            if received_mono - self._ws_opened_at >= 60:
                self._ws_failures = 0  # don't reset backoff for a socket that immediately flaps

    def ws_symbol_fresh(self, symbol, max_age):
        from app.engine.quote_safety import fresh
        item = self._ws_symbols.get(symbol)
        return bool(self._ws_connected and item and item['received_mono'] >= self._ws_opened_at
                    and time.monotonic() - item['received_mono'] <= max_age
                    and fresh(item['exchange_epoch'], max_age))

    def websocket_status(self):
        return dict(connecting=self._ws_connecting, attempts=self._ws_attempts,
                    last_error=self._ws_last_error, auth_blocked=self._ws_auth_blocked,
                    retry_after_s=round(max(0, self._ws_retry_at - time.monotonic()), 1),
                    messages=self._ws_messages, dropped=self._ws_dropped,
                    symbols={symbol: dict(count=item.get('count', 0),
                                           exchange_timestamp=item.get('exchange_timestamp'),
                                           age_s=round(time.time() - item['exchange_epoch'], 3) if item else None,
                                           fresh=self.ws_symbol_fresh(symbol, STALE_PRICE_SECONDS),
                                           ltt_to_receipt_ms=item.get('ltt_to_receipt_ms'))
                             for key in sorted(self._ws_desired)
                             for symbol in [INSTRUMENT_KEY_TO_SYMBOL[key]]
                             for item in [self._ws_symbols.get(symbol, {})]})


# Global singleton
upstox_client = UpstoxClient()
