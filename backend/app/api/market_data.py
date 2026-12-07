"""Market-data API — Upstox V3 with strict mode separation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

from app.core.keychain import get_analytics_token, set_analytics_token, delete_analytics_token
from app.core.logging import get_logger
from app.data import (
    get_current_price_auto,
    get_data_mode,
    get_historical_data_auto,
    set_data_mode,
    upstox_client,
    yfinance_provider,
)

logger = get_logger(__name__)
router = APIRouter()

# ---------------------------------------------------------------------------
# Symbol list
# ---------------------------------------------------------------------------
NSE_SYMBOLS = [
    {"symbol": "RELIANCE.NS", "name": "Reliance Industries", "instrument_key": "NSE_EQ|INE002A01018"},
    {"symbol": "TATASTEEL.NS", "name": "Tata Steel", "instrument_key": "NSE_EQ|INE081A01020"},
    {"symbol": "INFY.NS", "name": "Infosys", "instrument_key": "NSE_EQ|INE009A01021"},
    {"symbol": "HDFCBANK.NS", "name": "HDFC Bank", "instrument_key": "NSE_EQ|INE040A01034"},
    {"symbol": "ICICIBANK.NS", "name": "ICICI Bank", "instrument_key": "NSE_EQ|INE090A01013"},
    {"symbol": "SBIN.NS", "name": "State Bank of India", "instrument_key": "NSE_EQ|INE062A01020"},
    {"symbol": "BHARTIARTL.NS", "name": "Bharti Airtel", "instrument_key": "NSE_EQ|INE397D01024"},
    {"symbol": "ITC.NS", "name": "ITC Limited", "instrument_key": "NSE_EQ|INE154A01025"},
    {"symbol": "HINDUNILVR.NS", "name": "Hindustan Unilever", "instrument_key": "NSE_EQ|INE030A01027"},
    {"symbol": "LT.NS", "name": "Larsen & Toubro", "instrument_key": "NSE_EQ|INE018A01030"},
    {"symbol": "TCS.NS", "name": "Tata Consultancy Services", "instrument_key": "NSE_EQ|INE467B01029"},
    {"symbol": "AXISBANK.NS", "name": "Axis Bank", "instrument_key": "NSE_EQ|INE238A01034"},
    {"symbol": "KOTAKBANK.NS", "name": "Kotak Mahindra Bank", "instrument_key": "NSE_EQ|INE237A01028"},
    {"symbol": "ASIANPAINT.NS", "name": "Asian Paints", "instrument_key": "NSE_EQ|INE021A01026"},
    {"symbol": "MARUTI.NS", "name": "Maruti Suzuki", "instrument_key": "NSE_EQ|INE585B01010"},
    {"symbol": "SUNPHARMA.NS", "name": "Sun Pharma", "instrument_key": "NSE_EQ|INE044A01036"},
    {"symbol": "WIPRO.NS", "name": "Wipro", "instrument_key": "NSE_EQ|INE075A01022"},
    {"symbol": "NTPC.NS", "name": "NTPC", "instrument_key": "NSE_EQ|INE733E01010"},
    {"symbol": "BAJFINANCE.NS", "name": "Bajaj Finance", "instrument_key": "NSE_EQ|INE296A01024"},
    {"symbol": "JSWSTEEL.NS", "name": "JSW Steel", "instrument_key": "NSE_EQ|INE019A01038"},
]


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------
@router.get("/prices")
async def get_current_prices(
    symbols: str = Query("RELIANCE.NS,TATASTEEL.NS,INFY.NS,HDFCBANK.NS"),
):
    """Get current prices.  In live mode ONLY Upstox V3 is used."""
    symbol_list = [s.strip() for s in symbols.split(",")]
    mode = get_data_mode()

    prices: dict[str, Optional[float]] = {}
    source = "yfinance"
    exchange_timestamp: Optional[str] = None

    if mode == "live":
        if not upstox_client._api_client:
            await upstox_client.initialize()
        if upstox_client.token:
            quotes = await upstox_client.get_market_quotes(symbol_list)
            if quotes:
                for sym, q in quotes.items():
                    ltp = q.get("last_price")
                    if ltp is not None:
                        prices[sym] = float(ltp)
                        if exchange_timestamp is None and q.get("exchange_timestamp"):
                            exchange_timestamp = str(q["exchange_timestamp"])
                if prices:
                    source = "upstox_v3"
                else:
                    source = "upstox_v3 (no data)"
            else:
                source = "upstox_v3 (disconnected — stale)"
        else:
            source = "upstox_v3 (no token)"
        # DO NOT fall back to yfinance in live mode
        for sym in symbol_list:
            if sym not in prices:
                prices[sym] = None
    elif mode == "historical":
        # Upstox historical close, yfinance fallback
        for sym in symbol_list:
            prices[sym] = await get_current_price_auto(sym)
        source = "historical"
    else:
        # replay — yfinance only
        for sym in symbol_list:
            prices[sym] = await yfinance_provider.get_current_price(sym)
        source = "yfinance_replay"

    return {
        "prices": prices,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "exchange_timestamp": exchange_timestamp,
        "source": source,
        "mode": mode,
        "stale": upstox_client.is_stale() if mode == "live" else False,
    }


# ---------------------------------------------------------------------------
# Historical
# ---------------------------------------------------------------------------
@router.get("/historical")
async def get_historical_data(
    symbol: str = Query("RELIANCE.NS"),
    period: str = Query("1mo"),
    interval: str = Query("1d"),
):
    """Fetch historical OHLCV candles."""
    period_days = {"1d": 1, "5d": 5, "1mo": 30, "3mo": 90, "6mo": 180, "1y": 365}
    days = period_days.get(period, 30)
    end_date = datetime.now(timezone.utc)
    start_date = end_date - timedelta(days=days)

    if "/" in symbol:  # crypto pair -> Kraken public OHLC
        from app.data.kraken_provider import kraken_client, KRAKEN_SYMBOLS
        kmap = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440, "1wk": 10080}
        if symbol not in KRAKEN_SYMBOLS or interval not in kmap:
            raise HTTPException(status_code=400, detail=f"Unsupported crypto symbol/interval: {symbol} {interval}")
        df = await kraken_client.get_historical(symbol, start_date, end_date, kmap[interval])
        if df.empty:
            raise HTTPException(status_code=404, detail=f"No data for {symbol}")
        df = df.set_index("timestamp")
        df.attrs["source"] = "kraken"
    else:
        imap = {"1m": "1minutes", "5m": "5minutes", "15m": "15minutes", "1h": "1hours",
                "1d": "1days", "1wk": "1weeks", "1mo": "1months"}
        if interval not in imap:
            raise HTTPException(status_code=400, detail=f"Unsupported interval: {interval}")
        df = await get_historical_data_auto(symbol, start_date, end_date, imap[interval])
        if df.empty:
            raise HTTPException(status_code=404, detail=f"No data for {symbol}")

    records = []
    for idx, row in df.iterrows():
        records.append({
            "timestamp": idx.isoformat() if hasattr(idx, "isoformat") else str(idx),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row.get("volume", 0)),
        })

    # Determine source label
    if df.attrs.get("source") == "upstox_v3":
        source = "upstox_v3"
    elif df.attrs.get("source") == "kraken":
        source = "kraken"
    elif get_data_mode() == "live":
        source = "upstox_v3"
    else:
        source = "yfinance"

    return {
        "symbol": symbol,
        "period": period,
        "interval": interval,
        "data": records,
        "count": len(records),
        "source": source,
    }


@router.get("/symbols")
async def get_symbols():
    return {"symbols": NSE_SYMBOLS}


# ---------------------------------------------------------------------------
# Mode management
# ---------------------------------------------------------------------------
@router.get("/mode")
async def get_mode():
    return {"mode": get_data_mode(), "upstox_connected": bool(upstox_client.token and upstox_client.auth_valid)}


@router.post("/mode")
async def set_mode(mode: str = Query(..., description="live | historical | replay")):
    if mode not in ("live", "historical", "replay"):
        raise HTTPException(400, "mode must be live, historical, or replay")
    set_data_mode(mode)
    return {"mode": mode}


# ---------------------------------------------------------------------------
# Upstox Auth (Analytics Token only)
# ---------------------------------------------------------------------------
@router.post("/upstox/verify")
async def verify_upstox_auth():
    """Verify the Analytics Token against Upstox V3."""
    if not upstox_client._api_client:
        await upstox_client.initialize()
    return await upstox_client.verify_authentication()


@router.get("/upstox/status")
async def upstox_status():
    """Get Upstox connection and credential status."""
    token = get_analytics_token()
    return {
        "token_configured": bool(token),
        "api_connected": bool(upstox_client._api_client and upstox_client.token),
        "auth_verified": upstox_client.auth_valid,
        "websocket_connected": upstox_client.ws_connected,
        "websocket": upstox_client.websocket_status(),
        "subscribed_instruments": len(upstox_client._subscribed),
        "data_mode": upstox_client.data_mode,
        "stale": upstox_client.is_stale(),
        "last_update": upstox_client._last_data_update.isoformat() if upstox_client._last_data_update else None,
    }


from pydantic import BaseModel


class SetTokenRequest(BaseModel):
    token_value: str


@router.post("/upstox/set-token")
async def set_analytics_token_endpoint(body: SetTokenRequest):
    """Store the Upstox Analytics Token in macOS Keychain.

    Only the Analytics Token is required. No API key or secret.
    Token is received via POST body (never visible in URLs/logs).
    """
    token_value = body.token_value
    if not token_value or not token_value.strip():
        raise HTTPException(status_code=400, detail="Analytics Token is required")

    ok = set_analytics_token(token_value.strip())
    if not ok:
        raise HTTPException(status_code=500, detail="Failed to store in Keychain")

    # Re-initialize client with new token
    await upstox_client.close()
    await upstox_client.initialize()

    verify = await upstox_client.verify_authentication()
    return {"success": True, "message": "Token stored in Keychain", "verification": verify}


@router.post("/upstox/connect")
async def connect_upstox_websocket():
    """Authorize and connect to Upstox V3 WebSocket feed."""
    if not upstox_client._api_client:
        if not await upstox_client.initialize():
            raise HTTPException(400, "No Analytics Token — POST /market/upstox/set-token first")

    from app.core.market_calendar import market_status
    from app.engine.auto_trader import SCAN_SYMBOLS
    if market_status()['status'] not in ('open', 'pre_open') or upstox_client.data_mode != 'live':
        raise HTTPException(409, 'Live NSE feed is outside its scheduled session')
    ok = await upstox_client.ensure_websocket(SCAN_SYMBOLS)
    return {"success": ok, "websocket": upstox_client.websocket_status()}


class SubscribeRequest(BaseModel):
    symbols: list[str]

@router.post("/upstox/subscribe")
async def subscribe_instruments(body: SubscribeRequest):
    """Subscribe to V3 WebSocket for given NSE symbols."""
    from app.core.market_calendar import market_status
    from app.data.upstox_provider import NSE_SYMBOL_MAP
    if market_status()['status'] not in ('open', 'pre_open') or upstox_client.data_mode != 'live':
        raise HTTPException(409, 'Live NSE feed is outside its scheduled session')
    symbols = {symbol.upper() for symbol in body.symbols}
    if not symbols or not symbols.issubset(NSE_SYMBOL_MAP):
        raise HTTPException(400, 'Provide supported NSE symbols')
    await upstox_client.ensure_websocket(sorted(symbols))
    count = sum(NSE_SYMBOL_MAP[s] in upstox_client._subscribed for s in symbols)
    return {"success": count == len(symbols), "subscribed": count,
            "websocket": upstox_client.websocket_status()}
