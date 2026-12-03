"""Analytics API endpoints"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import List, Optional
from datetime import datetime, timedelta

from app.models.base import get_db
from app.models.trade import Trade
from app.models.order import Order
from app.models.position import Position
from app.models.portfolio import Portfolio
from app.models.strategy import Strategy

router = APIRouter()


@router.get("/pnl")
async def get_pnl_chart(
    days: int = 30,
    db: AsyncSession = Depends(get_db)
):
    """Get P&L chart data"""
    cutoff_date = datetime.utcnow() - timedelta(days=days)
    
    # Get trades since cutoff
    result = await db.execute(
        select(Trade)
        .where(Trade.filled_at >= cutoff_date)
        .order_by(Trade.filled_at)
    )
    trades = result.scalars().all()
    
    # Build equity curve
    equity_curve = []
    cumulative_pnl = 0.0
    
    for trade in trades:
        if trade.pnl:
            cumulative_pnl += trade.pnl
        
        equity_curve.append({
            "timestamp": trade.filled_at.isoformat(),
            "cumulative_pnl": round(cumulative_pnl, 2),
        })
    
    return {
        "period_days": days,
        "total_pnl": round(cumulative_pnl, 2),
        "equity_curve": equity_curve,
    }


@router.get("/trades")
async def get_trade_history(
    db: AsyncSession = Depends(get_db)
):
    """Get complete trade history"""
    result = await db.execute(select(Trade).order_by(Trade.filled_at.desc()))
    trades = result.scalars().all()
    
    return {
        "trades": [
            {
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "quantity": t.quantity,
                "fill_price": t.fill_price,
                "fill_value": t.fill_value,
                "transaction_cost": t.transaction_cost,
                "pnl": t.pnl,
                "trade_type": t.trade_type,
                "strategy_name": t.strategy_name,
                "filled_at": t.filled_at.isoformat(),
            }
            for t in trades
        ]
    }


@router.get("/leaderboard")
async def get_strategy_leaderboard(
    db: AsyncSession = Depends(get_db)
):
    """Get strategy performance leaderboard"""
    result = await db.execute(select(Strategy).where(Strategy.is_active == True))
    strategies = result.scalars().all()
    
    # Sort by total P&L
    sorted_strategies = sorted(strategies, key=lambda s: s.total_pnl, reverse=True)
    
    return {
        "leaderboard": [
            {
                "rank": i + 1,
                "name": s.name,
                "strategy_type": s.strategy_type,
                "total_trades": s.total_trades,
                "win_rate": s.win_rate,
                "total_pnl": s.total_pnl,
                "profit_factor": s.profit_factor,
                "sharpe_ratio": s.sharpe_ratio,
                "max_drawdown": s.max_drawdown,
            }
            for i, s in enumerate(sorted_strategies)
        ]
    }


@router.get("/risk")
async def get_risk_metrics(
    db: AsyncSession = Depends(get_db)
):
    """Get portfolio risk metrics"""
    result = await db.execute(select(Portfolio).where(Portfolio.is_active == True))
    portfolio = result.scalars().first()
    
    if not portfolio:
        raise HTTPException(status_code=404, detail="Portfolio not found")
    
    result = await db.execute(select(Position))
    positions = result.scalars().all()
    
    # Calculate exposure
    total_exposure = sum(p.market_value for p in positions)
    exposure_percent = (total_exposure / portfolio.current_capital * 100) if portfolio.current_capital > 0 else 0
    
    # Count positions by side
    long_positions = [p for p in positions if p.side.value == "long"]
    short_positions = [p for p in positions if p.side.value == "short"]
    
    return {
        "cash_balance": portfolio.cash_balance,
        "total_exposure": round(total_exposure, 2),
        "exposure_percent": round(exposure_percent, 2),
        "long_exposure": sum(p.market_value for p in long_positions),
        "short_exposure": sum(p.market_value for p in short_positions),
        "position_count": len(positions),
        "long_count": len(long_positions),
        "short_count": len(short_positions),
        "max_drawdown": portfolio.max_drawdown,
    }
