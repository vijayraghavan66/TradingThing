"""RSI (Relative Strength Index) Strategy"""

import pandas as pd
from typing import Dict, Any
from .base import StrategyBase, SignalType
from app.core.logging import get_logger

logger = get_logger(__name__)


class RSIStrategy(StrategyBase):
    """RSI-based mean reversion strategy"""
    
    def __init__(self, period: int = 14, oversold: float = 30, overbought: float = 70):
        super().__init__(
            name="RSI Strategy",
            parameters={"period": period, "oversold": oversold, "overbought": overbought}
        )
        self.period = period
        self.oversold = oversold
        self.overbought = overbought
    
    def calculate_indicators(self, data: pd.DataFrame) -> pd.DataFrame:
        """Calculate RSI indicator"""
        df = data.copy()
        
        # Calculate price changes
        delta = df["close"].diff()
        
        # Separate gains and losses
        gains = delta.where(delta > 0, 0.0)
        losses = -delta.where(delta < 0, 0.0)
        
        # Calculate average gains and losses
        avg_gain = gains.rolling(window=self.period).mean()
        avg_loss = losses.rolling(window=self.period).mean()
        
        # Calculate RS and RSI
        rs = avg_gain / avg_loss
        df["rsi"] = 100 - (100 / (1 + rs))
        
        return df
    
    def check_signal(self, row: pd.Series) -> str:
        """Check for RSI signals"""
        if "rsi" not in row or pd.isna(row["rsi"]):
            return SignalType.HOLD
        
        rsi = row["rsi"]
        
        if rsi < self.oversold:
            return SignalType.BUY  # Oversold - potential bounce
        elif rsi > self.overbought:
            return SignalType.SELL  # Overbought - potential reversal
        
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
        
        # Calculate RSI
        data = self.calculate_indicators(data)
        
        latest = data.iloc[-1]
        rsi = latest.get("rsi", 50)
        
        if pd.isna(rsi):
            return {
                "signal_type": SignalType.HOLD,
                "confidence": 0.0,
                "reasoning": "Insufficient data for RSI calculation",
            }
        
        # Determine signal — normalize confidence to 0–100 same as AI
        if rsi < self.oversold:
            signal_type = SignalType.BUY
            # Closer to 0 = more oversold = higher confidence on 50–100 scale
            pct_oversold = min((self.oversold - rsi) / self.oversold, 1.0)
            confidence = 50.0 + pct_oversold * 50.0
            reasoning = f"RSI ({rsi:.1f}) below oversold level ({self.oversold}) — Potential bounce"
        elif rsi > self.overbought:
            signal_type = SignalType.SELL
            # Closer to 100 = more overbought = higher confidence on 50–100 scale
            pct_overbought = min((rsi - self.overbought) / (100 - self.overbought), 1.0)
            confidence = 50.0 + pct_overbought * 50.0
            reasoning = f"RSI ({rsi:.1f}) above overbought level ({self.overbought}) — Potential reversal"
        else:
            signal_type = SignalType.HOLD
            confidence = 50.0
            reasoning = f"RSI ({rsi:.1f}) in neutral zone — No clear signal"
        
        return {
            "signal_type": signal_type,
            "confidence": round(confidence, 1),
            "suggested_action": "open_position" if signal_type == SignalType.BUY else "close_position" if signal_type == SignalType.SELL else "hold",
            "reasoning": reasoning,
            "indicators": {
                "rsi": round(rsi, 2),
            },
        }
