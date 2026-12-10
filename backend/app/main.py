"""Main FastAPI application — Paper Trading Platform.

Uses TradingScheduler for persistent, calendar-aware autonomous operation.
"""

from __future__ import annotations

import asyncio
import time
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
from app.api import performance, terminal_status

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting %s on 127.0.0.1:8011", settings.APP_NAME)
    await init_db()
    # Scheduler always runs — tracks market state, heartbeats, auto-backups.
    # Trading only executes when autonomous_enabled is True AND all gates pass.
    from app.engine.scheduler import scheduler
    import os
    if os.environ.get("PYTEST_RUNNING") == "1":
        yield
        return
    await scheduler.start()
    from app.api.intel import start_shadow, stop_shadow
    from app.engine.continuous_risk import start_risk
    from app.intel import learning
    risk_tasks = start_risk(scheduler)
    try:
        await start_shadow()
        risk_tasks.extend((asyncio.create_task(performance.sample_valuations(), name='portfolio-valuations'),
                           asyncio.create_task(terminal_status.sample_resources(), name='resource-sampler'),
                           asyncio.create_task(learning.collect(), name='learning-collector'),
                           asyncio.create_task(learning.schedule(), name='learning-scheduler')))
        yield
    finally:
        for task in risk_tasks:
            task.cancel()
        await asyncio.gather(*risk_tasks, return_exceptions=True)
        await stop_shadow()
        if _nse_poller_task:
            _nse_poller_task.cancel()
            await asyncio.gather(_nse_poller_task, return_exceptions=True)
        from app.data.kraken_provider import kraken_client
        await scheduler.stop()
        await upstox_client.disconnect_websocket()
        await kraken_client.disconnect_websocket()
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
from app.api.intel import router as intel_router
app.include_router(intel_router, prefix="/api/intel", tags=["Intelligence"])
app.include_router(performance.router, prefix='/api/performance', tags=['Performance'])
app.include_router(terminal_status.router, prefix='/api/system', tags=['System'])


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


_nse_wanted: dict = {}          # symbol -> refcount of active SSE subscribers
_nse_poller_task = None
_nse_last_price: dict = {}


async def _nse_rest_poller() -> None:
    """ONE shared Upstox REST fallback for all browsers. Rate-limited (>=2s),
    only while NSE is open, only for symbols someone watches, and only when the
    symbol has no fresh Upstox WS data. Emits an event only on a real price change."""
    import time as _t
    from app.data.market_stream import nse_stream
    while True:
        try:
            syms = [s for s, n in _nse_wanted.items() if n > 0]
            if syms and market_status().get("is_open"):
                syms_to_poll = [s for s in syms if not upstox_client.ws_symbol_fresh(s, 10)]
                if syms_to_poll:
                    t0 = _t.monotonic()
                    quotes = await upstox_client.get_market_quotes(syms_to_poll)
                    for sym, q in quotes.items():
                        # A fresh WS tick may have arrived while REST was in flight.
                        if upstox_client.ws_symbol_fresh(sym, 10):
                            continue
                        ltp = q.get("last_price")
                        if ltp is None:
                            continue
                        ltp = float(ltp)
                        identity = (ltp, q.get("exchange_timestamp"))
                        if _nse_last_price.get(sym) == identity:
                            continue
                        _nse_last_price[sym] = identity
                        await nse_stream.ingest(sym, ltp, source="upstox_rest_quote",
                                                provider_ts=t0, exchange_ts=_exch_iso(q.get("exchange_timestamp")))
        except Exception as exc:  # logged, never swallowed
            logger.warning("NSE REST poller error: %s", exc)
        await asyncio.sleep(2.0)


def ensure_nse_poller(symbols):
    global _nse_poller_task
    for symbol in symbols:
        _nse_wanted[symbol] = _nse_wanted.get(symbol, 0) + 1
    if _nse_poller_task is None or _nse_poller_task.done():
        _nse_poller_task = asyncio.create_task(_nse_rest_poller())


def _exch_iso(v):
    if v is None:
        return None
    try:
        n = float(v)
        if n > 1e12:
            n /= 1000.0
        return datetime.fromtimestamp(n, tz_utc.utc).isoformat()
    except (TypeError, ValueError):
        return str(v)


@app.get("/api/system/price-stream")
async def price_stream(symbols: str = ""):
    """SSE: each connection attaches its own bounded queue to the shared
    MarketStreams (non-destructive fan-out). Event-driven: no polling sleep.
    Heartbeats are separate events sent only after 15s of silence."""
    global _nse_poller_task
    from app.data.market_stream import nse_stream, crypto_stream
    symbol_list = [s.strip() for s in symbols.split(",") if s.strip()]
    nse_syms = [s for s in symbol_list if s.endswith(".NS")]
    crypto_syms = [s for s in symbol_list if not s.endswith(".NS")]

    if nse_syms and (_nse_poller_task is None or _nse_poller_task.done()):
        _nse_poller_task = asyncio.create_task(_nse_rest_poller())

    async def gen():
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        ids = []
        if nse_syms or not symbol_list:
            ids.append((nse_stream, nse_stream.attach(q, nse_syms or None)))
        if crypto_syms or not symbol_list:
            ids.append((crypto_stream, crypto_stream.attach(q, crypto_syms or None)))
        for s in nse_syms:
            _nse_wanted[s] = _nse_wanted.get(s, 0) + 1
        try:
            while True:
                try:
                    tick = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield f"event: heartbeat\ndata: {json.dumps({'heartbeat': True, 'wall_ms': time.time()*1000})}\n\n"
                    continue
                tick = dict(tick)
                tick["send_wall_ms"] = time.time() * 1000.0
                yield f"data: {json.dumps({tick['symbol']: tick})}\n\n"
        finally:
            for stream, sid in ids:
                stream.detach(sid)
            for s in nse_syms:
                _nse_wanted[s] = max(0, _nse_wanted.get(s, 1) - 1)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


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
        scheduler.set_autonomous(equities=False)
        if scheduler.trader.running:
            scheduler.trader.stop()
        scheduler.disable_keep_awake()
        return {"autonomous_enabled": False, "scheduler_state": scheduler.state}

    # Enable
    scheduler.set_autonomous(equities=True)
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
        scheduler.set_autonomous(crypto=False)
        if crypto_auto_trader.running:
            crypto_auto_trader.stop()
        return {"crypto_autonomous_enabled": False}

    # Enable
    scheduler.set_autonomous(crypto=True)

    # Start the crypto trader task if the scheduler loop is already running
    if scheduler._running and (scheduler._crypto_trader_task is None or scheduler._crypto_trader_task.done()):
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

    # Shared off-loop sample; dashboard subscribers do not run probes themselves.
    resources = terminal_status.readings[-1]['processes'] if terminal_status.readings else {}
    cpu_pct = resources.get('Backend', {}).get('cpu_pct')
    mem_mb = resources.get('Backend', {}).get('rss_mib')
    ollama_available = resources.get('Ollama', {}).get('http_ok')

    # Kraken WS
    crypto_ws = {
        "connected": kraken_client.ws_connected,
        "message_count": kraken_client.ws_message_count,
        "stale": kraken_client.ws_stale,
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

from app.api import mission_control
app.include_router(mission_control.router, prefix='/api/system', tags=['Mission Control'])
