"""MACD (Moving Average Convergence Divergence) Strategy"""

import pandas as pd
from typing import Dict, Any
from .base import StrategyBase, SignalType
from app.core.logging import get_logger

logger = get_logger(__name__)


class MACDStrategy(StrategyBase):
    """MACD momentum strategy"""
    
    def __init__(
        self,
        fast_period: int = 12,
        slow_period: int = 26,
        signal_period: int = 9
    ):
        super().__init__(
            name="MACD Strategy",
            parameters={
                "fast_period": fast_period,
                "slow_period": slow_period,
                "signal_period": signal_period,
            }
        )
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.signal_period = signal_period
    
    def calculate_indicators(self, data: pd.DataFrame) -> pd.DataFrame:
        """Calculate MACD indicators"""
        df = data.copy()
        
        # Calculate EMAs
        ema_fast = df["close"].ewm(span=self.fast_period, adjust=False).mean()
        ema_slow = df["close"].ewm(span=self.slow_period, adjust=False).mean()
        
        # Calculate MACD line
        df["macd"] = ema_fast - ema_slow
        
        # Calculate signal line
        df["signal"] = df["macd"].ewm(span=self.signal_period, adjust=False).mean()
        
        # Calculate histogram
        df["histogram"] = df["macd"] - df["signal"]
        
        return df
    
    def check_signal(self, row: pd.Series) -> str:
        """Check for MACD crossover signals"""
        if "macd" not in row or "signal" not in row:
            return SignalType.HOLD
        
        macd = row["macd"]
        signal = row["signal"]
        
        if macd > signal:
            return SignalType.BUY
        elif macd < signal:
            return SignalType.SELL
        
        return SignalType.HOLD
    
    async def generate_signals(
        self,
        data: pd.DataFrame,
        current_price: float,
        symbol: str
    ) -> Dict[str, Any]:
        """Generate trading signals"""
        if data.empty:
            return {
                "signal_type": SignalType.HOLD,
                "confidence": 0.0,
                "reasoning": "No data available",
            }
        
        # Calculate MACD
        data = self.calculate_indicators(data)
        
        latest = data.iloc[-1]
        macd = latest.get("macd", 0)
        signal = latest.get("signal", 0)
        histogram = latest.get("histogram", 0)
        
        # Determine signal — normalize confidence to 0–100 same as AI
        if current_price > 0 and signal != 0:
            raw_confidence = min(abs(histogram) / current_price * 1000, 100)
        else:
            raw_confidence = 50.0

        if macd > signal:
            signal_type = SignalType.BUY
            confidence = 50.0 + raw_confidence * 0.5  # 50–100
            reasoning = f"MACD ({macd:.4f}) above Signal ({signal:.4f}) — Bullish momentum"
        elif macd < signal:
            signal_type = SignalType.SELL
            confidence = 50.0 + raw_confidence * 0.5  # 50–100
            reasoning = f"MACD ({macd:.4f}) below Signal ({signal:.4f}) — Bearish momentum"
        else:
            signal_type = SignalType.HOLD
            confidence = 50.0
            reasoning = "MACD and Signal aligned — No clear signal"
        
        return {
            "signal_type": signal_type,
            "confidence": round(confidence, 1),
            "suggested_action": "open_position" if signal_type == SignalType.BUY else "close_position" if signal_type == SignalType.SELL else "hold",
            "reasoning": reasoning,
            "indicators": {
                "macd": round(macd, 4),
                "signal": round(signal, 4),
                "histogram": round(histogram, 4),
            },
        }
