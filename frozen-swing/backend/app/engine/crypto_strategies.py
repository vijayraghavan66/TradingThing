"""Crypto-adapted trading strategies — same indicators, different market parameters.

Kraken is a 24/7 market; these strategies use tighter windows and lower
confidence thresholds than equities counterparts.  All strategies return
the same interface as the equities strategies so ensemble voting works
identically.
"""

from __future__ import annotations

import pandas as pd
from typing import Dict, Any

from app.strategies.base import SignalType


# ---------------------------------------------------------------------------
# EMA crossover (crypto-adapted — 10/30 instead of 9/21)
# ---------------------------------------------------------------------------
async def crypto_ema_signal(
    df: pd.DataFrame, current_price: float, symbol: str,
    fast: int = 10, slow: int = 30,
) -> Dict[str, Any]:
    """EMA crossover for 24/7 crypto markets."""
    if df.empty or len(df) < slow + 5:
        return {"signal_type": SignalType.HOLD, "confidence": 0.0, "reasoning": "Insufficient data"}

    close = df["close"]
    ema_fast = close.ewm(span=fast, adjust=False).mean().iloc[-1]
    ema_slow = close.ewm(span=slow, adjust=False).mean().iloc[-1]

    if ema_slow <= 0:
        return {"signal_type": SignalType.HOLD, "confidence": 0.0, "reasoning": "Invalid EMA"}

    pct_sep = abs(ema_fast - ema_slow) / ema_slow * 100
    if ema_fast > ema_slow:
        signal_type = SignalType.BUY
        confidence = 50.0 + min(pct_sep, 5.0) * 10.0
        reasoning = f"Crypto EMA: {fast}EMA({ema_fast:.2f}) > {slow}EMA({ema_slow:.2f}) by {pct_sep:.2f}%"
    elif ema_fast < ema_slow:
        signal_type = SignalType.SELL
        confidence = 50.0 + min(pct_sep, 5.0) * 10.0
        reasoning = f"Crypto EMA: {fast}EMA({ema_fast:.2f}) < {slow}EMA({ema_slow:.2f}) by {pct_sep:.2f}%"
    else:
        signal_type = SignalType.HOLD
        confidence = 50.0
        reasoning = "Crypto EMAs aligned — no signal"

    return {
        "signal_type": signal_type,
        "confidence": round(min(confidence, 100.0), 1),
        "suggested_action": "buy" if signal_type == SignalType.BUY else "sell" if signal_type == SignalType.SELL else "hold",
        "reasoning": reasoning,
        "strategy_name": "Crypto EMA (10/30)",
    }


# ---------------------------------------------------------------------------
# RSI (crypto-adapted — 14-period, 35/65 thresholds)
# ---------------------------------------------------------------------------
async def crypto_rsi_signal(
    df: pd.DataFrame, current_price: float, symbol: str,
    period: int = 14, oversold: float = 35, overbought: float = 65,
) -> Dict[str, Any]:
    """RSI mean reversion for crypto."""
    if df.empty or len(df) < period + 5:
        return {"signal_type": SignalType.HOLD, "confidence": 0.0, "reasoning": "Insufficient data"}

    deltas = df["close"].diff()
    gains = deltas.clip(lower=0).tail(period).mean()
    losses = (-deltas).clip(lower=0).tail(period).mean()
    rsi = 100.0 - (100.0 / (1.0 + gains / losses)) if losses > 0 else 100.0

    if rsi <= oversold:
        return {
            "signal_type": SignalType.BUY,
            "confidence": round(min(50.0 + (oversold - rsi) / oversold * 50.0, 100.0), 1),
            "suggested_action": "buy",
            "reasoning": f"Crypto RSI={rsi:.1f} oversold (< {oversold})",
            "strategy_name": "Crypto RSI (14)",
        }
    elif rsi >= overbought:
        return {
            "signal_type": SignalType.SELL,
            "confidence": round(min(50.0 + (rsi - overbought) / (100 - overbought) * 50.0, 100.0), 1),
            "suggested_action": "sell",
            "reasoning": f"Crypto RSI={rsi:.1f} overbought (> {overbought})",
            "strategy_name": "Crypto RSI (14)",
        }
    return {
        "signal_type": SignalType.HOLD,
        "confidence": 50.0,
        "suggested_action": "hold",
        "reasoning": f"Crypto RSI={rsi:.1f} neutral",
        "strategy_name": "Crypto RSI (14)",
    }


# ---------------------------------------------------------------------------
# MACD (crypto-adapted — 12/26/9, standard)
# ---------------------------------------------------------------------------
async def crypto_macd_signal(
    df: pd.DataFrame, current_price: float, symbol: str,
) -> Dict[str, Any]:
    """MACD for crypto — identical to equities but tighter thresholds."""
    if df.empty or len(df) < 35:
        return {"signal_type": SignalType.HOLD, "confidence": 0.0, "reasoning": "Insufficient data"}

    close = df["close"]
    ema12 = close.ewm(span=12, adjust=False).mean().iloc[-1]
    ema26 = close.ewm(span=26, adjust=False).mean().iloc[-1]
    macd = ema12 - ema26

    # signal line = 9-period EMA of MACD (approximate)
    macds = pd.Series([close.ewm(span=12, adjust=False).mean().iloc[i] - close.ewm(span=26, adjust=False).mean().iloc[i] for i in range(len(close))])
    signal_line = macds.ewm(span=9, adjust=False).mean().iloc[-1] if len(macds) >= 9 else macd
    hist = macd - signal_line

    if current_price > 0:
        raw_conf = min(abs(hist) / current_price * 1000, 100)
    else:
        raw_conf = 50.0

    if macd > signal_line:
        return {
            "signal_type": SignalType.BUY,
            "confidence": round(50.0 + raw_conf * 0.5, 1),
            "suggested_action": "buy",
            "reasoning": f"Crypto MACD({macd:.4f}) > Signal({signal_line:.4f}) — bullish",
            "strategy_name": "Crypto MACD (12/26/9)",
        }
    elif macd < signal_line:
        return {
            "signal_type": SignalType.SELL,
            "confidence": round(50.0 + raw_conf * 0.5, 1),
            "suggested_action": "sell",
            "reasoning": f"Crypto MACD({macd:.4f}) < Signal({signal_line:.4f}) — bearish",
            "strategy_name": "Crypto MACD (12/26/9)",
        }
    return {
        "signal_type": SignalType.HOLD,
        "confidence": 50.0,
        "suggested_action": "hold",
        "reasoning": "Crypto MACD neutral",
        "strategy_name": "Crypto MACD (12/26/9)",
    }


# ---------------------------------------------------------------------------
# Volume breakout (crypto-specific — generous thresholds for 24/7 market)
# ---------------------------------------------------------------------------
async def crypto_volume_signal(
    df: pd.DataFrame, current_price: float, symbol: str,
) -> Dict[str, Any]:
    """Detect volume surges with directional price moves."""
    if df.empty or len(df) < 25:
        return {"signal_type": SignalType.HOLD, "confidence": 0.0, "reasoning": "Insufficient data"}

    vol = df["volume"]
    avg_vol_20 = vol.tail(20).mean()
    latest_vol = vol.iloc[-1]

    if avg_vol_20 <= 0 or latest_vol <= 0:
        return {"signal_type": SignalType.HOLD, "confidence": 0.0, "reasoning": "No volume data"}

    vol_ratio = latest_vol / avg_vol_20
    if vol_ratio < 1.5:
        return {"signal_type": SignalType.HOLD, "confidence": 50.0, "reasoning": f"Normal volume (ratio={vol_ratio:.1f}x)"}

    close = df["close"]
    if len(close) < 2:
        return {"signal_type": SignalType.HOLD, "confidence": 0.0}

    price_chg = (close.iloc[-1] - close.iloc[-2]) / close.iloc[-2] * 100
    direction = SignalType.BUY if price_chg > 0 else SignalType.SELL
    strength = min(vol_ratio / 5.0, 1.0)

    return {
        "signal_type": direction,
        "confidence": round(50.0 + strength * 50.0, 1),
        "suggested_action": "buy" if direction == SignalType.BUY else "sell",
        "reasoning": f"Vol surge {vol_ratio:.1f}x avg, chg {price_chg:+.2f}%",
        "strategy_name": "Crypto Volume Breakout",
    }
