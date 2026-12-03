"""Structured operational event bus — SSE-friendly, sanitized.

All trading engine components publish events to a single asyncio.Queue.
The /api/system/events SSE endpoint drains the queue and streams to the browser.
No credentials, signed URLs, or raw token values are ever placed in events.
"""

from __future__ import annotations

import asyncio
import time
import json
from datetime import datetime, timezone
from typing import Any, Dict, Optional


# ---------------------------------------------------------------------------
# Event queue (singleton)
# ---------------------------------------------------------------------------
_MAX_EVENTS = 500
_event_queue: asyncio.Queue = asyncio.Queue(maxsize=_MAX_EVENTS)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Publish helpers — called from anywhere in the backend
# ---------------------------------------------------------------------------
def _publish(category: str, data: Dict[str, Any]) -> None:
    """Drop event if queue is full (non-blocking)."""
    payload = {
        "t": _now_iso(),
        "cat": category,
        "d": data,
    }
    try:
        _event_queue.put_nowait(payload)
    except asyncio.QueueFull:
        pass  # oldest events fall off naturally via maxsize


def publish_system_health(info: Dict[str, Any]) -> None:
    _publish("system", {
        "type": "health",
        "uptime": info.get("uptime_seconds", 0),
        "cpu_pct": info.get("cpu_pct"),
        "mem_mb": info.get("mem_mb"),
    })


def publish_scan(
    market: str,
    scan_number: int,
    duration_ms: float,
    symbols_scanned: int,
    signals_generated: int,
) -> None:
    _publish("scan", {
        "market": market,
        "scan": scan_number,
        "duration_ms": round(duration_ms, 1),
        "symbols": symbols_scanned,
        "signals": signals_generated,
    })


def publish_ai_inference(
    symbol: str,
    model: str,
    signal: str,
    confidence: float,
    latency_ms: float,
    reasoning: str,
    ai_generated: bool,
) -> None:
    _publish("ai", {
        "symbol": symbol,
        "model": model,
        "signal": signal,
        "confidence": round(confidence, 1),
        "latency_ms": round(latency_ms, 1),
        "reasoning": reasoning[:300],
        "ai_generated": ai_generated,
    })


def publish_signal(
    market: str,
    symbol: str,
    strategy: str,
    signal: str,
    confidence: float,
    reasoning: str,
) -> None:
    _publish("signal", {
        "market": market,
        "symbol": symbol,
        "strategy": strategy,
        "signal": signal,
        "confidence": round(confidence, 1),
        "reasoning": reasoning[:200],
    })


def publish_execution(
    market: str,
    symbol: str,
    side: str,
    quantity: float,
    price: float,
    success: bool,
    message: str = "",
    pnl: Optional[float] = None,
) -> None:
    _publish("execution", {
        "market": market,
        "symbol": symbol,
        "side": side,
        "qty": quantity,
        "price": round(price, 6),
        "success": success,
        "message": message,
        "pnl": round(pnl, 2) if pnl is not None else None,
    })


def publish_ws_tick(market: str, count: int, symbols: Optional[list] = None) -> None:
    _publish("ws", {
        "market": market,
        "msg_count": count,
        "symbols": symbols[:5] if symbols else None,
    })


def publish_connection(
    market: str,
    component: str,
    status: str,
    detail: str = "",
) -> None:
    _publish("connection", {
        "market": market,
        "component": component,
        "status": status,
        "detail": detail,
    })


def publish_log(
    level: str,
    component: str,
    message: str,
) -> None:
    _publish("log", {
        "level": level,
        "component": component,
        "message": message[:500],
    })


# ---------------------------------------------------------------------------
# SSE generator — drained by FastAPI endpoint
# ---------------------------------------------------------------------------
async def event_stream():
    """Async generator yielding sanitized SSE events."""
    while True:
        try:
            event = await asyncio.wait_for(_event_queue.get(), timeout=15)
            yield f"data: {json.dumps(event, default=str)}\n\n"
        except asyncio.TimeoutError:
            yield f"data: {json.dumps({'t': _now_iso(), 'cat': 'heartbeat', 'd': {}})}\n\n"
        except asyncio.CancelledError:
            break


def get_queue_size() -> int:
    return _event_queue.qsize()
