"""Standardized strategy output and deterministic strategies (no network, no DB)."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from decimal import Decimal
import time
from typing import Optional, Sequence

PROFILES = {
    "scalping": {"min_edge_over_cost": 2.0, "ttl_s": 30, "max_hold_s": 900, "stop_pct": 0.004, "take_pct": 0.008, "validated": False},
    "intraday": {"min_edge_over_cost": 1.5, "ttl_s": 300, "max_hold_s": 6 * 3600, "stop_pct": 0.01, "take_pct": 0.02, "validated": False},
    "swing": {"min_edge_over_cost": 1.5, "ttl_s": 3600, "max_hold_s": 7 * 86400, "stop_pct": 0.04, "take_pct": 0.08, "validated": False},
}
# Authoritative-ish cost assumptions (round trip, fraction). Kraken spot taker 0.40% at the
# lowest tier (0.26% is the >=$50k tier); NSE delivery ~0.2-0.25% incl. STT/GST/stamp.
COSTS = {"crypto": {"fee_side": 0.0040, "slip_side": 0.0005}, "nse": {"fee_side": 0.0012, "slip_side": 0.0005}}

def round_trip_cost(market: str) -> float:
    c = COSTS[market]
    return 2 * (c["fee_side"] + c["slip_side"])

@dataclass
class StandardSignal:
    action: str                 # BUY / SELL / HOLD
    symbol: str
    market: str                 # nse / crypto
    strategy: str
    model_version: str
    expected_return: float
    horizon_s: int
    est_cost: float
    probability: Optional[float]   # None unless calibrated
    risk: str
    rationale: str
    rejection: Optional[str]
    created_at: float
    expires_at: float
    experimental: bool = True
    def expired(self, now=None): return (now or time.time()) >= self.expires_at
    def to_dict(self): return asdict(self)

def _ema(xs, n):
    k = 2 / (n + 1); e = xs[0]
    for x in xs[1:]: e = x * k + e * (1 - k)
    return e

def _rsi(xs, n=14):
    g = l = 0.0
    for a, b in zip(xs[-n - 1:-1], xs[-n:]):
        d = b - a; g += max(d, 0); l += max(-d, 0)
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)

def evaluate(strategy: str, closes: Sequence[float], symbol: str, market: str,
             profile: str = "intraday", now: Optional[float] = None) -> StandardSignal:
    """Deterministic strategy -> StandardSignal. Edge must exceed round-trip cost x multiple."""
    now = now or time.time(); p = PROFILES[profile]; cost = round_trip_cost(market)
    def mk(action, exp, rat, rej=None, risk="medium"):
        return StandardSignal(action, symbol, market, strategy, "det-1", exp, p["max_hold_s"], cost, None,
                              risk, rat, rej, now, now + p["ttl_s"], experimental=not p["validated"])
    if len(closes) < 30 or any(c <= 0 for c in closes):
        return mk("HOLD", 0.0, "insufficient or invalid data", "insufficient_data", "unknown")
    last = closes[-1]; exp = 0.0; act = "HOLD"; why = "no setup"
    if strategy == "momentum":
        exp = (last / closes[-20] - 1) * 0.5
        act = "BUY" if exp > 0 else "SELL" if exp < 0 else "HOLD"; why = f"20-bar return {exp*2:.4%} (half extrapolated)"
    elif strategy == "mean_reversion":
        m = sum(closes[-20:]) / 20; sd = (sum((c - m) ** 2 for c in closes[-20:]) / 20) ** .5 or 1e-12
        z = (last - m) / sd; exp = (m / last - 1) if abs(z) > 2 else 0.0
        act = "BUY" if z < -2 else "SELL" if z > 2 else "HOLD"; why = f"z-score {z:.2f}"; exp = abs(exp) if act == "BUY" else -abs(exp)
    elif strategy == "breakout":
        hi, lo = max(closes[-21:-1]), min(closes[-21:-1])
        if last > hi: act, exp, why = "BUY", (hi - lo) / last * 0.5, "close above 20-bar high"
        elif last < lo: act, exp, why = "SELL", -(hi - lo) / last * 0.5, "close below 20-bar low"
    elif strategy == "ema_rsi":
        f, s, r = _ema(closes[-30:], 9), _ema(closes[-30:], 21), _rsi(closes)
        if f > s and r < 70: act, exp, why = "BUY", (f / s - 1), f"EMA9>EMA21, RSI {r:.0f}"
        elif f < s and r > 30: act, exp, why = "SELL", (f / s - 1), f"EMA9<EMA21, RSI {r:.0f}"
    else:
        return mk("HOLD", 0.0, "unknown strategy", "unknown_strategy", "unknown")
    if act == "HOLD": return mk("HOLD", 0.0, why)
    if abs(exp) < cost * p["min_edge_over_cost"]:
        return mk("HOLD", exp, why, f"edge {abs(exp):.4%} < {p['min_edge_over_cost']}x cost {cost:.4%}", "low_edge")
    return mk(act, exp, why)
