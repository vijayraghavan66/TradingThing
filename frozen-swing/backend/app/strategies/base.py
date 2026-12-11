"""Base strategy class"""

from abc import ABC, abstractmethod
from typing import Optional, Dict, Any
import pandas as pd
from datetime import datetime
from app.core.logging import get_logger

logger = get_logger(__name__)


class SignalType:
    """Trading signal types"""
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"


class StrategyBase(ABC):
    """Abstract base class for trading strategies"""
    
    def __init__(self, name: str, parameters: Dict[str, Any] = None):
        self.name = name
        self.parameters = parameters or {}
        self.signals: list = []
        self.is_active = True
    
    @abstractmethod
    async def generate_signals(
        self,
        data: pd.DataFrame,
        current_price: float,
        symbol: str
    ) -> Dict[str, Any]:
        """
        Generate trading signals based on market data.
        Returns dict with: signal_type, confidence, suggested_action, reasoning
        """
        pass
    
    def calculate_indicators(self, data: pd.DataFrame) -> pd.DataFrame:
        """Calculate technical indicators - override in subclasses"""
        return data
    
    def backtest(
        self,
        data: pd.DataFrame,
        initial_capital: float = 100000.0
    ) -> Dict[str, Any]:
        """
        Backtest strategy on historical data.
        Returns performance metrics.
        """
        # Basic backtest implementation
        capital = initial_capital
        position = None
        trades = []
        
        for idx, row in data.iterrows():
            signal = self.check_signal(row)
            
            if signal == SignalType.BUY and position is None and capital > 0:
                # Buy
                quantity = int(capital * 0.9 / row["close"])
                if quantity > 0:
                    position = {
                        "quantity": quantity,
                        "entry_price": row["close"],
                        "entry_time": idx,
                    }
            elif signal == SignalType.SELL and position is not None:
                # Sell
                exit_value = position["quantity"] * row["close"]
                entry_value = position["quantity"] * position["entry_price"]
                pnl = exit_value - entry_value
                
                trades.append({
                    "entry_time": position["entry_time"],
                    "exit_time": idx,
                    "entry_price": position["entry_price"],
                    "exit_price": row["close"],
                    "quantity": position["quantity"],
                    "pnl": pnl,
                })
                
                capital = exit_value
                position = None
        
        # Calculate metrics
        total_pnl = sum(t["pnl"] for t in trades)
        winning_trades = [t for t in trades if t["pnl"] > 0]
        losing_trades = [t for t in trades if t["pnl"] <= 0]
        
        return {
            "total_trades": len(trades),
            "winning_trades": len(winning_trades),
            "losing_trades": len(losing_trades),
            "total_pnl": total_pnl,
            "final_capital": capital,
            "return_percent": ((capital - initial_capital) / initial_capital) * 100,
            "trades": trades,
        }
    
    def check_signal(self, row: pd.Series) -> str:
        """Override in subclasses to check for signals"""
        return SignalType.HOLD
    
    async def update_status(self, status: str):
        """Update strategy status"""
        logger.info(f"{self.name} status updated: {status}")
