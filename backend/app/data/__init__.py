"""Data providers — Upstox V3 primary (via official SDK), yfinance fallback (historical only).

Live paper-trading mode:       Upstox V3 only via MarketQuoteV3Api; stale data → pause.
Historical replay mode:        yfinance or Upstox Historical V3 candles.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import pandas as pd
import yfinance as yf

from app.core.logging import get_logger
from app.core.market_calendar import ist_now
from app.data.upstox_provider import upstox_client, nse_symbol_to_instrument_key, UpstoxClient

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Abstract provider
# ---------------------------------------------------------------------------
class MarketDataProvider(ABC):
    @abstractmethod
    async def get_historical_data(
        self, symbol: str, start_date: datetime, end_date: datetime, interval: str = "1d"
    ) -> pd.DataFrame: ...

    @abstractmethod
    async def get_current_price(self, symbol: str) -> Optional[float]: ...

    @abstractmethod
    async def get_intraday_data(
        self, symbol: str, interval: str = "5m", period: str = "1d"
    ) -> pd.DataFrame: ...


# ---------------------------------------------------------------------------
# YFinance (historical / delayed only — NEVER for live paper trading)
# ---------------------------------------------------------------------------
class YFinanceProvider(MarketDataProvider):
    def __init__(self) -> None:
        self.cache: Dict[str, pd.DataFrame] = {}

    async def get_historical_data(
        self, symbol: str, start_date: datetime, end_date: datetime, interval: str = "1d",
    ) -> pd.DataFrame:
        try:
            ticker = yf.Ticker(symbol)
            interval_map = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m",
                            "1h": "1h", "1d": "1d", "1wk": "1wk", "1mo": "1mo",
                            "day": "1d", "days": "1d", "week": "1wk", "weeks": "1wk",
                            "month": "1mo", "months": "1mo",
                            "60minute": "1h", "5minute": "5m",
                            "minutes": "5m", "minute": "5m"}
            yi = interval_map.get(interval, "1d")
            df = ticker.history(start=start_date, end=end_date, interval=yi)
            if df.empty:
                return pd.DataFrame()
            df.columns = [c.lower() for c in df.columns]
            for col in ("open", "high", "low", "close", "volume"):
                if col not in df.columns:
                    df[col] = 0.0
            df["symbol"] = symbol
            df["timestamp"] = df.index
            logger.info("YFinance: %d bars for %s", len(df), symbol)
            return df
        except Exception as e:
            logger.error("YFinance %s: %s", symbol, e)
            return pd.DataFrame()

    async def get_current_price(self, symbol: str) -> Optional[float]:
        try:
            ticker = yf.Ticker(symbol)
            info = ticker.info
            price = info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose")
            if price:
                return float(price)
            df = await self.get_historical_data(symbol, datetime.now(timezone.utc) - timedelta(days=2), datetime.now(timezone.utc))
            if not df.empty:
                return float(df["close"].iloc[-1])
        except Exception:
            pass
        return None

    async def get_intraday_data(self, symbol: str, interval: str = "5m", period: str = "1d") -> pd.DataFrame:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=7)
        return await self.get_historical_data(symbol, start, end, interval)


# ---------------------------------------------------------------------------
# Globals
# ---------------------------------------------------------------------------
yfinance_provider = YFinanceProvider()

# ---------------------------------------------------------------------------
# Auto-select helper — NEVER silently falls back during live mode.
# ---------------------------------------------------------------------------
_data_mode: str = "live"   # "live" | "historical" | "replay"


def set_data_mode(mode: str) -> None:
    global _data_mode
    if mode not in ("live", "historical", "replay"):
        raise ValueError(f"Unknown data mode: {mode}")
    _data_mode = mode
    upstox_client.data_mode = mode
    logger.info("Global data mode → %s", mode)


def get_data_mode() -> str:
    return _data_mode


async def get_current_price_auto(symbol: str) -> Optional[float]:
    """Get current price.

    - "live" mode:       Upstox V3 only.  Returns None if disconnected / no token.
                         NEVER silently falls back to yfinance.
    - "historical" mode: Upstox V3 historical close, fallback yfinance.
    - "replay" mode:     yfinance only.
    """
    if _data_mode == "live":
        if not upstox_client._api_client:
            await upstox_client.initialize()
        if not upstox_client.token:
            logger.warning("live mode — no Upstox token; price unavailable")
            return None
        quote = await upstox_client.get_quote(symbol)
        if quote:
            ltp = quote.get("last_price")
            if ltp is not None:
                return float(ltp)
        logger.debug("Upstox live quote unavailable for %s", symbol)
        return None  # ← DO NOT fall back

    # historical / replay: try Upstox historical, fall back to yfinance
    if _data_mode == "historical" and upstox_client.token:
        df = await upstox_client.get_historical_candles(
            symbol, datetime.utcnow() - timedelta(days=2), datetime.utcnow(), "days"
        )
        if not df.empty:
            return float(df["close"].iloc[-1])
    return await yfinance_provider.get_current_price(symbol)


async def get_historical_data_auto(
    symbol: str,
    start_date: datetime,
    end_date: datetime,
    interval: str = "days",
) -> pd.DataFrame:
    """Get historical data — Upstox V3 first, yfinance fallback."""
    if upstox_client.token:
        df = await upstox_client.get_historical_candles(symbol, start_date, end_date, interval)
        if not df.empty:
            return df
    return await yfinance_provider.get_historical_data(symbol, start_date, end_date, interval)


__all__ = [
    "MarketDataProvider",
    "YFinanceProvider",
    "yfinance_provider",
    "upstox_client",
    "get_current_price_auto",
    "get_historical_data_auto",
    "set_data_mode",
    "get_data_mode",
    "nse_symbol_to_instrument_key",
]
