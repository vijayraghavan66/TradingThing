"""Strategies API endpoints"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import List, Optional
import pandas as pd
from pydantic import BaseModel

from app.models.base import get_db
from app.models.strategy import Strategy
from app.strategies import (
    EMACrossoverStrategy,
    RSIStrategy,
    MACDStrategy,
    AIStrategy,
)
from app.data import yfinance_provider

router = APIRouter()

class StrategyAnalyzeRequest(BaseModel):
    strategy_type: str
    symbol: str = "RELIANCE.NS"
    period: str = "1mo"

# Strategy registry
STRATEGY_CLASSES = {
    "ema_cross": EMACrossoverStrategy,
    "rsi": RSIStrategy,
    "macd": MACDStrategy,
    "ai": AIStrategy,
}


@router.get("")
async def get_strategies(db: AsyncSession = Depends(get_db)):
    """Get all strategies"""
    result = await db.execute(select(Strategy))
    strategies = result.scalars().all()
    
    return {
        "strategies": [
            {
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "strategy_type": s.strategy_type,
                "is_active": s.is_active,
                "total_trades": s.total_trades,
                "win_rate": s.win_rate,
                "total_pnl": s.total_pnl,
                "sharpe_ratio": s.sharpe_ratio,
                "max_drawdown": s.max_drawdown,
            }
            for s in strategies
        ]
    }


@router.post("/analyze")
async def analyze_strategy(
    request: StrategyAnalyzeRequest,
    db: AsyncSession = Depends(get_db)
):
    """Run strategy analysis on market data"""
    if request.strategy_type not in STRATEGY_CLASSES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown strategy type: {request.strategy_type}. Available: {list(STRATEGY_CLASSES.keys())}"
        )
    
    # Fetch market data
    from datetime import datetime, timezone, timedelta
    from datetime import timezone as tz
    end_date = datetime.now(tz.utc)
    period_days = {"1d": 1, "5d": 5, "1mo": 30, "3mo": 90, "6mo": 180, "1y": 365}
    start_date = end_date - timedelta(days=period_days.get(request.period, 30))
    
    data = await yfinance_provider.get_historical_data(request.symbol, start_date, end_date)
    
    if data.empty:
        raise HTTPException(status_code=400, detail=f"No data available for {request.symbol}")
    
    # Get current price
    current_price = data["close"].iloc[-1]
    
    # Run strategy
    StrategyClass = STRATEGY_CLASSES[request.strategy_type]
    
    if request.strategy_type == "ema_cross":
        strategy = EMACrossoverStrategy()
    elif request.strategy_type == "rsi":
        strategy = RSIStrategy()
    elif request.strategy_type == "macd":
        strategy = MACDStrategy()
    elif request.strategy_type == "ai":
        strategy = AIStrategy()
        await strategy.initialize_ai()
    else:
        raise HTTPException(status_code=400, detail="Strategy not found")
    
    # Generate signals
    result = await strategy.generate_signals(data, current_price, request.symbol)
    
    # Run backtest
    backtest_result = strategy.backtest(data)
    
    return {
        "strategy": request.strategy_type,
        "symbol": request.symbol,
        "current_price": current_price,
        "signal": result,
        "backtest": backtest_result,
    }


@router.get("/{strategy_id}/run")
async def run_strategy(strategy_id: int, db: AsyncSession = Depends(get_db)):
    """Run a specific strategy"""
    result = await db.execute(select(Strategy).where(Strategy.id == strategy_id))
    strategy = result.scalars().first()
    
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found")
    
    return {"message": f"Strategy {strategy.name} executed", "strategy_id": strategy_id}
