"""EMA Crossover Strategy"""

import pandas as pd
from typing import Dict, Any
from .base import StrategyBase, SignalType
from app.core.logging import get_logger

logger = get_logger(__name__)


class EMACrossoverStrategy(StrategyBase):
    """Exponential Moving Average crossover strategy"""
    
    def __init__(self, fast_period: int = 9, slow_period: int = 21):
        super().__init__(
            name="EMA Crossover",
            parameters={"fast_period": fast_period, "slow_period": slow_period}
        )
        self.fast_period = fast_period
        self.slow_period = slow_period
    
    def calculate_indicators(self, data: pd.DataFrame) -> pd.DataFrame:
        """Calculate EMA indicators"""
        df = data.copy()
        
        df["ema_fast"] = df["close"].ewm(span=self.fast_period, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=self.slow_period, adjust=False).mean()
        
        return df
    
    def check_signal(self, row: pd.Series) -> str:
        """Check for EMA crossover signals"""
        if "ema_fast" not in row or "ema_slow" not in row:
            return SignalType.HOLD
        
        # Need previous values to detect crossover
        try:
            # Check for bullish crossover (fast crosses above slow)
            if row["ema_fast"] > row["ema_slow"]:
                return SignalType.BUY
            elif row["ema_fast"] < row["ema_slow"]:
                return SignalType.SELL
        except (KeyError, TypeError):
            pass
        
        return SignalType.HOLD
    
    async def generate_signals(
        self,
        data: pd.DataFrame,
        current_price: float,
        symbol: str
    ) -> Dict[str, Any]:
        """Generate trading signals with normalized 0–100 confidence."""
        if data.empty:
            return {
                "signal_type": SignalType.HOLD,
                "confidence": 0.0,
                "reasoning": "No data available",
            }

        # Calculate indicators
        data = self.calculate_indicators(data)

        latest = data.iloc[-1]

        # Get EMA values
        ema_fast = latest.get("ema_fast", 0)
        ema_slow = latest.get("ema_slow", 0)

        # Determine signal — normalize confidence to 0–100 same as AI
        if ema_slow <= 0:
            signal_type = SignalType.HOLD
            confidence = 0.0
            reasoning = "Invalid EMA values"
        elif ema_fast > ema_slow:
            signal_type = SignalType.BUY
            # Normalized: % separation capped at 5% → 0–100 scale
            pct_sep = min((ema_fast - ema_slow) / ema_slow * 100, 5.0)
            confidence = 50.0 + pct_sep * 10.0  # 50–100
            reasoning = (
                f"Fast EMA ({ema_fast:.2f}) above Slow EMA ({ema_slow:.2f}) "
                f"by {pct_sep:.2f}% — Bullish trend"
            )
        elif ema_fast < ema_slow:
            signal_type = SignalType.SELL
            pct_sep = min((ema_slow - ema_fast) / ema_slow * 100, 5.0)
            confidence = 50.0 + pct_sep * 10.0  # 50–100
            reasoning = (
                f"Fast EMA ({ema_fast:.2f}) below Slow EMA ({ema_slow:.2f}) "
                f"by {pct_sep:.2f}% — Bearish trend"
            )
        else:
            signal_type = SignalType.HOLD
            confidence = 50.0
            reasoning = "EMAs aligned — No clear signal"

        return {
            "signal_type": signal_type,
            "confidence": round(confidence, 1),
            "suggested_action": (
                "open_position"
                if signal_type == SignalType.BUY
                else "close_position"
                if signal_type == SignalType.SELL
                else "hold"
            ),
            "reasoning": reasoning,
            "indicators": {
                "ema_fast": round(ema_fast, 2),
                "ema_slow": round(ema_slow, 2),
            },
        }
