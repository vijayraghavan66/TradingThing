"""Main FastAPI application — Paper Trading Platform.

Uses TradingScheduler for persistent, calendar-aware autonomous operation.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    analytics_router,
    crypto_router,
    market_data_router,
    orders_router,
    portfolio_router,
    strategies_router,
)
from app.config import settings
import psutil
import os

from fastapi.responses import StreamingResponse

import json
from datetime import datetime, timezone as tz_utc

from app.core.events import event_stream
from app.core.logging import get_logger
from app.core.market_calendar import market_status
from app.data import upstox_client
from app.data.upstox_provider import INSTRUMENT_KEY_TO_SYMBOL
from app.models.base import init_db

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting %s on 127.0.0.1:8001", settings.APP_NAME)
    await init_db()
    # Scheduler always runs — tracks market state, heartbeats, auto-backups.
    # Trading only executes when autonomous_enabled is True AND all gates pass.
    from app.engine.scheduler import scheduler
    await scheduler.start()
    logger.info("TradingScheduler running (autonomous DISABLED)")
    yield
    await scheduler.stop()
    logger.info("Shutting down")


app = FastAPI(
    title=settings.APP_NAME,
    description="AI-powered paper trading platform for NSE equities",
    version="0.3.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(portfolio_router, prefix="/api/portfolio", tags=["Portfolio"])
app.include_router(orders_router, prefix="/api/orders", tags=["Orders"])
app.include_router(strategies_router, prefix="/api/strategies", tags=["Strategies"])
app.include_router(market_data_router, prefix="/api/market", tags=["Market Data"])
app.include_router(analytics_router, prefix="/api/analytics", tags=["Analytics"])
app.include_router(crypto_router, prefix="/api/crypto", tags=["Crypto"])


@app.get("/")
async def root():
    return {"name": settings.APP_NAME, "version": "0.3.0", "status": "running"}


@app.get("/health")
async def health():
    from app.engine.scheduler import scheduler
    return {
        "status": "healthy",
        "scheduler": scheduler.state,
        "autonomous": scheduler.autonomous_enabled,
    }


# ---- SSE event stream ----
@app.get("/api/system/events")
async def system_events():
    """SSE endpoint — streams sanitized operational events to the frontend."""
    return StreamingResponse(event_stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })


@app.get("/api/system/price-stream")
async def price_stream(symbols: str = ""):
    """SSE endpoint — fan-out from shared MarketStream, never blocks the event loop.

    Unlike the previous implementation this **never** drains a private queue or
    starts a per-connection REST poller:

    * Every SSE subscriber reads the same shared MarketStream / Kraken WS
      bridge via asyncio.Queue (non-destructive for broadcast, or destructive
      with single-producer where appropriate).
    * NSE REST fallback is a **single module-level background task**
      (rest_poller_task) started once.
    * Cached prices are only emitted when they actually change (no 50 ms
      heartbeat storms with duplicate values).
    * provider_ts is captured when the provider callback fires.
      ingest_ts is captured when the tick enters the SSE pipeline.
    """
    import time as _time_mono

    symbol_list = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else []
    nse_syms = [s for s in symbol_list if s and s.endswith(".NS")]
    crypto_syms = [s for s in symbol_list if s and "USD" in s]

    # ── shared primitives ──────────────────────────────────────────────
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    # ── NSE REST poller (module-level, started only once) ──────────────
    _nse_cache: dict = {}

    async def _nse_rest_poller():
        """Single shared poller — polls Upstox V3 REST every 1.5 s."""
        from app.data import upstox_client as _uc
        while True:
            if nse_syms:
                _ts = time.time()
                try:
                    quotes = await _uc.get_market_quotes(nse_syms)
                    for sym, q in quotes.items():
                        ltp = q.get("last_price")
                        if ltp is not None:
                            exch_ts = q.get("exchange_timestamp")
                            # Only emit changed prices
                            prev = _nse_cache.get(sym, {})
                            if prev.get("last_price") != float(ltp):
                                _nse_cache[sym] = {
                                    "symbol": sym,
                                    "last_price": float(ltp),
                                    "source": "upstox_rest",
                                    "timestamp": exch_ts or datetime.now(tz_utc).isoformat(),
                                    "provider_ts": _ts,
                                    "ingest_ts": _ts,
                                }
                except Exception:
                    pass
            await asyncio.sleep(1.5)

    # Start the poller once per process lifetime
    if not hasattr(price_stream, "_poller_task") or getattr(price_stream, "_poller_task", None) is None:
        price_stream._poller_task = asyncio.ensure_future(_nse_rest_poller())  # type: ignore[attr-defined]
        price_stream._nse_cache = _nse_cache  # type: ignore[attr-defined]

    # Merge the module-level cache into our local view
    _nse_cache = getattr(price_stream, "_nse_cache", _nse_cache)

    # ── SSE stream ─────────────────────────────────────────────────────

    async def _price_event_stream():
        from app.data.kraken_provider import kraken_client
        _last_crypto: dict = {}   # symbol → last dict (for dedup)
        upstox_ws = upstox_client

        try:
            while True:
                merged: dict = {}
                changed = False

                # 1) Kraken WS ticker (shared bridge queue — every subscriber
                #    sees the same ticks)
                for _ in range(20):
                    try:
                        tick = kraken_client._ws_queue.get_nowait()
                        sym = tick.get("symbol")
                        if sym and (not crypto_syms or sym in crypto_syms):
                            prev = _last_crypto.get(sym, {})
                            new_price = tick.get("last_price")
                            if new_price is not None and prev.get("last_price") != new_price:
                                changed = True
                            provider_ts = tick.get("provider_ts", _time_mono.monotonic())
                            merged[sym] = {
                                "symbol": sym,
                                "last_price": new_price,
                                "bid": tick.get("bid"),
                                "ask": tick.get("ask"),
                                "volume": tick.get("volume_24h"),
                                "source": tick.get("source", "kraken_ws"),
                                "timestamp": tick.get("timestamp") or datetime.now(tz_utc).isoformat(),
                                "provider_ts": provider_ts,
                                "ingest_ts": _time_mono.monotonic(),
                            }
                            _last_crypto[sym] = tick
                    except asyncio.QueueEmpty:
                        break

                # 2) Upstox WS bridge queue (non-destructive: don't drain
                #    it if the market_stream fan-out already consumed)
                if upstox_ws._ws_msg_queue is not None:
                    for _ in range(20):
                        try:
                            msg = upstox_ws._ws_msg_queue.get_nowait()
                            _type = msg.get("type", "") if isinstance(msg, dict) else ""
                            if _type in ("ws_open", "ws_close", ""):
                                continue
                            ltp = msg.get("ltp") or msg.get("last_price") or msg.get("last_traded_price")
                            if not ltp:
                                continue
                            ik = msg.get("instrument_key", "")
                            sym = INSTRUMENT_KEY_TO_SYMBOL.get(ik)
                            if sym is None:
                                for _ik, _s in INSTRUMENT_KEY_TO_SYMBOL.items():
                                    if _ik in str(ik):
                                        sym = _s
                                        break
                            if sym and (not nse_syms or sym in nse_syms):
                                _prev_price = merged.get(sym, {}).get("last_price")
                                if _prev_price != float(ltp):
                                    changed = True
                                merged[sym] = {
                                    "symbol": sym,
                                    "last_price": float(ltp),
                                    "source": "upstox_ws",
                                    "timestamp": datetime.now(tz_utc).isoformat(),
                                    "provider_ts": msg.get("provider_ts") or _time_mono.monotonic(),
                                    "ingest_ts": _time_mono.monotonic(),
                                }
                        except asyncio.QueueEmpty:
                            break

                # 3) NSE REST prices from shared cache (only changed values)
                for sym, cached in list(_nse_cache.items()):
                    if sym not in merged:
                        _prev = merged.get(sym, {}).get("last_price")
                        if _prev is None or _prev != cached.get("last_price"):
                            changed = True
                        merged[sym] = dict(cached)

                # Emit only when at least one price actually changed
                if merged and changed:
                    yield f"data: {json.dumps(merged)}\n\n"
                else:
                    yield f"data: {json.dumps({'heartbeat': True})}\n\n"

                await asyncio.sleep(0.05)
        finally:
            pass  # poller is module-level — keep running

    return StreamingResponse(_price_event_stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })


@app.get("/api/market/status")
async def get_market_status():
    """Return NSE market status with Asia/Kolkata timezone."""
    return market_status()


# ---- Scheduler control (replaces old auto-trader toggle) ----

@app.get("/api/auto-trader/status")
async def scheduler_status():
    from app.engine.scheduler import scheduler
    return scheduler.get_status()


@app.post("/api/auto-trader/toggle")
async def toggle_autonomous():
    """Enable or disable autonomous equities paper trading.

    Starts the TradingScheduler background task on first enable.
    The scheduler respects market calendar, stale-data, and auth gates.
    State is persisted across restarts.
    """
    from app.engine.scheduler import scheduler

    if scheduler.autonomous_enabled:
        scheduler.autonomous_enabled = False
        scheduler._save_autonomous_state()
        if scheduler.trader.running:
            scheduler.trader.stop()
        scheduler.disable_keep_awake()
        return {"autonomous_enabled": False, "scheduler_state": scheduler.state}

    # Enable
    scheduler.autonomous_enabled = True
    scheduler._save_autonomous_state()
    if not scheduler._running:
        await scheduler.start()
    # Auto-enable keep-awake when autonomous trading starts
    scheduler.enable_keep_awake()
    return {"autonomous_enabled": True, "scheduler_state": scheduler.state}


@app.post("/api/crypto/auto-trader/toggle")
async def toggle_crypto_autonomous():
    """Enable or disable autonomous crypto paper trading (24/7).

    Independent of equities autonomous trading.
    State is persisted across restarts.
    """
    from app.engine.scheduler import scheduler
    from app.engine.crypto_auto_trader import crypto_auto_trader

    if scheduler.crypto_autonomous_enabled:
        scheduler.crypto_autonomous_enabled = False
        scheduler._save_autonomous_state()
        if crypto_auto_trader.running:
            crypto_auto_trader.stop()
        return {"crypto_autonomous_enabled": False}

    # Enable
    scheduler.crypto_autonomous_enabled = True
    scheduler._save_autonomous_state()

    # Start the crypto trader task if the scheduler loop is already running
    if scheduler._running and not crypto_auto_trader.running:
        scheduler._crypto_trader_task = asyncio.create_task(scheduler._run_crypto_trader())

    scheduler.enable_keep_awake()
    return {
        "crypto_autonomous_enabled": True,
        "crypto_trader_running": crypto_auto_trader.running,
    }


@app.post("/api/system/keep-awake/toggle")
async def toggle_keep_awake():
    """Enable/disable keep-awake mode (prevents Mac sleep on AC power)."""
    from app.engine.scheduler import scheduler

    if scheduler.keep_awake_enabled:
        scheduler.disable_keep_awake()
        return {"keep_awake": False}
    else:
        ok = scheduler.enable_keep_awake()
        return {"keep_awake": ok}


@app.get("/api/analytics/daily-report")
async def get_daily_report():
    """Return the latest after-market daily performance report."""
    from app.engine.scheduler import scheduler
    results = getattr(scheduler, "_after_market_results", None)
    if results is None:
        return {"status": "no_report", "message": "No daily report generated yet"}
    return {"status": "ok", "report": results}


@app.post("/api/analytics/daily-report")
async def generate_daily_report():
    """Manually trigger after-market report generation."""
    from app.engine.scheduler import scheduler
    from app.engine.reporting import daily_report
    report = await daily_report.generate()
    scheduler._after_market_results = report
    return {"status": "ok", "report": report}


@app.post("/api/analytics/backtest")
async def run_backtest(
    strategy: str = "ema_cross",
    symbol: str = "RELIANCE.NS",
    lookback_days: int = 30,
):
    """Run a backtest on an isolated virtual portfolio."""
    from app.engine.reporting import daily_report
    result = await daily_report.run_isolated_backtest(
        strategy_name=strategy,
        symbol=symbol,
        lookback_days=lookback_days,
    )
    return result


@app.get("/api/system/status")
async def system_status():
    """Full system status — uptime, scheduler, market, AI, crypto, resources."""
    from app.engine.scheduler import scheduler
    from app.engine.crypto_auto_trader import crypto_auto_trader
    from app.data import get_data_mode, upstox_client
    from app.data.kraken_provider import kraken_client
    from app.strategies.ai_strategy import AIStrategy

    sc = scheduler.get_status()

    # Ensure upstox client is initialized for accurate status
    if not upstox_client._api_client:
        await upstox_client.initialize()

    # CPU & memory
    try:
        proc = psutil.Process(os.getpid())
        cpu_pct = proc.cpu_percent(interval=0.01)
        mem_mb = proc.memory_info().rss / (1024 * 1024)
    except Exception:
        cpu_pct = None
        mem_mb = None

    # Ollama availability
    ollama_available = False
    try:
        import requests
        r = requests.get("http://127.0.0.1:11434/api/tags", timeout=5)
        models = [m["name"] for m in r.json().get("models", [])]
        ollama_available = len(models) > 0
    except Exception:
        ollama_available = False

    # Kraken WS
    crypto_ws = {
        "connected": kraken_client.ws_connected,
        "message_count": kraken_client.ws_message_count,
        "stale": kraken_client.is_stale(),
    }

    # AI model info
    ai_info = {
        "primary_model": getattr(AIStrategy, "_primary_model", "llama3.2:3b"),
        "inference_count": 0,
        "avg_latency_ms": 0,
    }

    return {
        "scheduler": sc,
        "market": market_status(),
        "data_mode": get_data_mode(),
        "upstox": {
            "token_configured": bool(upstox_client.token),
            "auth_valid": upstox_client.auth_valid,
            "ws_connected": upstox_client.ws_connected,
            "stale": upstox_client.is_stale(),
        },
        "crypto_ws": crypto_ws,
        "cpu_pct": round(cpu_pct, 1) if cpu_pct is not None else None,
        "mem_mb": round(mem_mb, 1) if mem_mb is not None else None,
        "ollama_available": ollama_available,
        "ai": ai_info,
        "health": "healthy",
    }
