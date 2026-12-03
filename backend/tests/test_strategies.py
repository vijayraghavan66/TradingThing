"""Tests for strategies"""

import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

from app.strategies.ema_cross import EMACrossoverStrategy
from app.strategies.rsi_strategy import RSIStrategy
from app.strategies.macd_strategy import MACDStrategy
from app.strategies.base import SignalType


def generate_test_data(days: int = 100, start_price: float = 1000.0) -> pd.DataFrame:
    """Generate synthetic price data for testing"""
    dates = [datetime.utcnow() - timedelta(days=i) for i in range(days, 0, -1)]
    
    # Random walk
    prices = [start_price]
    for _ in range(days - 1):
        change = np.random.normal(0, 10)
        prices.append(prices[-1] + change)
    
    # Create OHLCV data
    data = {
        "timestamp": dates,
        "open": prices,
        "high": [p + np.random.uniform(5, 15) for p in prices],
        "low": [p - np.random.uniform(5, 15) for p in prices],
        "close": prices,
        "volume": [np.random.randint(100000, 1000000) for _ in prices],
    }
    
    return pd.DataFrame(data)


@pytest.mark.asyncio
async def test_ema_crossover_strategy():
    """Test EMA crossover strategy signals"""
    strategy = EMACrossoverStrategy(fast_period=5, slow_period=10)
    
    data = generate_test_data(50)
    current_price = data["close"].iloc[-1]
    
    signals = await strategy.generate_signals(data, current_price, "TEST.NS")
    
    assert "signal_type" in signals
    assert "confidence" in signals
    assert "reasoning" in signals
    assert signals["signal_type"] in [SignalType.BUY, SignalType.SELL, SignalType.HOLD]
    assert 0 <= signals["confidence"] <= 100


@pytest.mark.asyncio
async def test_rsi_strategy():
    """Test RSI strategy signals"""
    strategy = RSIStrategy(period=14, oversold=30, overbought=70)
    
    data = generate_test_data(50)
    current_price = data["close"].iloc[-1]
    
    signals = await strategy.generate_signals(data, current_price, "TEST.NS")
    
    assert "signal_type" in signals
    assert "rsi" in signals["indicators"]
    assert 0 <= signals["indicators"]["rsi"] <= 100


@pytest.mark.asyncio
async def test_macd_strategy():
    """Test MACD strategy signals"""
    strategy = MACDStrategy()
    
    data = generate_test_data(50)
    current_price = data["close"].iloc[-1]
    
    signals = await strategy.generate_signals(data, current_price, "TEST.NS")
    
    assert "signal_type" in signals
    assert "macd" in signals["indicators"]
    assert "signal" in signals["indicators"]
    assert "histogram" in signals["indicators"]


def test_ema_backtest():
    """Test EMA strategy backtest"""
    strategy = EMACrossoverStrategy(fast_period=5, slow_period=10)
    
    data = generate_test_data(100)
    
    result = strategy.backtest(data, initial_capital=100000.0)
    
    assert "total_trades" in result
    assert "total_pnl" in result
    assert "final_capital" in result
    assert "return_percent" in result
    assert result["total_trades"] >= 0
