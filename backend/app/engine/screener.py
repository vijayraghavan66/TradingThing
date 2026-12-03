"""Deterministic stock screener — fast Python indicators filter stocks BEFORE AI.

Runs on every scan cycle using only pandas moves (no LLM calls).
Shortlisted opportunities are passed to the AI strategy for deep analysis.

Keeps AI inference count low → lower latency, less memory pressure.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set

import pandas as pd

from app.core.logging import get_logger
from app.data import get_current_price_auto, get_historical_data_auto, get_data_mode

logger = get_logger(__name__)


class DeterministicScreener:
    """Fast pre-filter using EMA, RSI, volume, and momentum indicators.

    Only stocks that cross a threshold in ANY direction are shortlisted.
    Neutral / sideways stocks are skipped — no AI call needed.
    """

    def __init__(self) -> None:
        # Screener thresholds (conservative — avoid false positives)
        self.min_ema_separation_pct: float = 0.5   # EMA fast vs slow must differ ≥ 0.5 %
        self.rsi_oversold: float = 35.0
        self.rsi_overbought: float = 65.0
        self.min_volume_ratio: float = 0.7         # today's volume vs 20-d avg
        self.min_momentum_pct: float = 0.5          # minimum price change to flag

        # Performance
        self.last_scan: Optional[datetime] = None
        self.scan_count: int = 0
        self.total_screened: int = 0
        self.total_shortlisted: int = 0

    # ------------------------------------------------------------------
    async def screen(
        self,
        symbols: List[str],
        lookback_days: int = 90,
    ) -> Dict[str, List[Dict[str, any]]]:
        """Screen multiple symbols; return only shortlisted ones with signals.

        Returns: {symbol: [{indicator, signal, strength, value}]}
        """
        start = datetime.now(timezone.utc)
        shortlisted: Dict[str, List[Dict]] = {}
        mode = get_data_mode()

        # Fetch prices in parallel where possible
        prices: Dict[str, Optional[float]] = {}
        dfs: Dict[str, pd.DataFrame] = {}

        for sym in symbols:
            prices[sym] = await get_current_price_auto(sym)

        end_date = datetime.now(timezone.utc)
        import datetime as _dt
        start_date = end_date - _dt.timedelta(days=lookback_days)

        for sym in symbols:
            if prices[sym] is None:
                continue
            dfs[sym] = await get_historical_data_auto(sym, start_date, end_date)

        # Analyse each symbol
        for sym in symbols:
            cur = prices.get(sym)
            df = dfs.get(sym)
            if cur is None or df is None or df.empty or len(df) < 25:
                continue

            signals = self._analyse_one(df, cur, sym)
            if signals:
                shortlisted[sym] = signals
                self.total_shortlisted += len(signals)

        self.scan_count += 1
        self.total_screened += len(symbols)
        self.last_scan = datetime.now(timezone.utc)

        elapsed = (datetime.now(timezone.utc) - start).total_seconds()
        logger.info(
            "Screener: %d/%d shortlisted in %.1f s (%d signals)",
            len(shortlisted), len(symbols), elapsed,
            sum(len(v) for v in shortlisted.values()),
        )
        return shortlisted

    # ------------------------------------------------------------------
    def _analyse_one(
        self, df: pd.DataFrame, price: float, symbol: str,
    ) -> List[Dict[str, any]]:
        """Run all screening indicators on a single stock.  Returns only actionable signals."""
        signals: List[Dict] = []

        close = df["close"]
        if len(close) < 20:
            return signals

        # --- EMA crossover (9/21) ---
        ema9 = close.ewm(span=9, adjust=False).mean().iloc[-1]
        ema21 = close.ewm(span=21, adjust=False).mean().iloc[-1]
        if ema21 > 0:
            sep_pct = abs(ema9 - ema21) / ema21 * 100
            if sep_pct >= self.min_ema_separation_pct:
                if ema9 > ema21:
                    signals.append({
                        "indicator": "ema_cross",
                        "signal": "BUY",
                        "strength": round(min(sep_pct / 5.0, 1.0), 3),
                        "value": round(sep_pct, 2),
                        "detail": f"9EMA({ema9:.0f}) > 21EMA({ema21:.0f}) by {sep_pct:.1f}%",
                    })
                else:
                    signals.append({
                        "indicator": "ema_cross",
                        "signal": "SELL",
                        "strength": round(min(sep_pct / 5.0, 1.0), 3),
                        "value": round(sep_pct, 2),
                        "detail": f"9EMA({ema9:.0f}) < 21EMA({ema21:.0f}) by {sep_pct:.1f}%",
                    })

        # --- RSI-14 ---
        deltas = close.diff()
        gains = deltas.clip(lower=0).tail(14).mean()
        losses = (-deltas).clip(lower=0).tail(14).mean()
        if losses is not None and losses > 0:
            rsi = 100.0 - (100.0 / (1.0 + gains / losses))
        else:
            rsi = 100.0
        if rsi <= self.rsi_oversold:
            signals.append({
                "indicator": "rsi",
                "signal": "BUY",
                "strength": round((self.rsi_oversold - rsi) / self.rsi_oversold, 3),
                "value": round(rsi, 1),
                "detail": f"RSI={rsi:.1f} (oversold < {self.rsi_oversold})",
            })
        elif rsi >= self.rsi_overbought:
            signals.append({
                "indicator": "rsi",
                "signal": "SELL",
                "strength": round((rsi - self.rsi_overbought) / (100 - self.rsi_overbought), 3),
                "value": round(rsi, 1),
                "detail": f"RSI={rsi:.1f} (overbought > {self.rsi_overbought})",
            })

        # --- Volume surge ---
        vol = df["volume"]
        avg_vol_20 = vol.tail(20).mean()
        latest_vol = vol.iloc[-1]
        if avg_vol_20 > 0:
            vol_ratio = latest_vol / avg_vol_20
            if vol_ratio >= self.min_volume_ratio:
                # Volume alone doesn't give direction; pair with price
                if len(close) >= 2:
                    price_chg = (close.iloc[-1] - close.iloc[-2]) / close.iloc[-2] * 100
                    if abs(price_chg) >= self.min_momentum_pct:
                        direction = "BUY" if price_chg > 0 else "SELL"
                        signals.append({
                            "indicator": "volume_surge",
                            "signal": direction,
                            "strength": round(min(vol_ratio / 3.0, 1.0), 3),
                            "value": round(vol_ratio, 2),
                            "detail": f"Vol {vol_ratio:.1f}x avg, chg {price_chg:+.1f}%",
                        })

        # --- Momentum (5-day vs 20-day) ---
        if len(close) >= 20:
            mom_5d = (close.iloc[-1] - close.iloc[-5]) / close.iloc[-5] * 100
            mom_20d = (close.iloc[-1] - close.iloc[-20]) / close.iloc[-20] * 100
            if abs(mom_5d) >= self.min_momentum_pct:
                direction = "BUY" if mom_5d > 0 else "SELL"
                signals.append({
                    "indicator": "momentum",
                    "signal": direction,
                    "strength": round(min(abs(mom_5d) / 5.0, 1.0), 3),
                    "value": round(mom_5d, 2),
                    "detail": f"5d mom {mom_5d:+.1f}%, 20d mom {mom_20d:+.1f}%",
                })

        return signals
