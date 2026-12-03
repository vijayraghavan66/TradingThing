"""Portfolio API endpoints.

Invariants enforced:
  Equity      = cash + sum(market_value of open positions)
  Net P&L     = equity − initial_capital  =  realized_pnl + unrealized_pnl
  Zero positions → unrealized = 0, equity = cash
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from typing import List, Optional
from datetime import datetime

from app.models.base import get_db
from app.models.portfolio import Portfolio
from app.models.position import Position
from app.models.trade import Trade
from app.models.order import Order
from app.engine.pnl import PnLCalculator
from app.engine.execution import _round_paise
from app.config import settings

router = APIRouter()


@router.get("")
async def get_portfolio(db: AsyncSession = Depends(get_db)):
    """Get current portfolio state with accurate accounting."""
    result = await db.execute(select(Portfolio).where(Portfolio.is_active == True))
    portfolio = result.scalars().first()

    if not portfolio:
        portfolio = Portfolio(
            initial_capital=settings.VIRTUAL_CAPITAL,
            current_capital=settings.VIRTUAL_CAPITAL,
            cash_balance=settings.VIRTUAL_CAPITAL,
        )
        db.add(portfolio)
        await db.commit()
        await db.refresh(portfolio)

    # positions
    result = await db.execute(select(Position))
    positions = list(result.scalars().all())

    # recompute market value & unrealized using position.cost_basis()
    total_mv = 0.0
    total_unreal = 0.0
    for p in positions:
        p.market_value = _round_paise(p.quantity * p.current_price)
        cb = p.cost_basis()
        p.unrealized_pnl = _round_paise(p.market_value - cb)
        if cb > 0:
            p.unrealized_pnl_percent = _round_paise((p.unrealized_pnl / cb) * 100.0)
        else:
            p.unrealized_pnl_percent = 0.0
        total_mv = _round_paise(total_mv + p.market_value)
        total_unreal = _round_paise(total_unreal + p.unrealized_pnl)

    portfolio._cached_market_value = total_mv
    portfolio._cached_unrealized = total_unreal
    portfolio.unrealized_pnl = total_unreal

    equity = portfolio.total_equity()

    return {
        "portfolio": {
            "id": portfolio.id,
            "initial_capital": portfolio.initial_capital,
            "current_capital": portfolio.current_capital,
            "cash_balance": portfolio.cash_balance,
            "unrealized_pnl": portfolio.unrealized_pnl,
            "realized_pnl": portfolio.realized_pnl,
            "total_entry_costs": portfolio.total_entry_costs,
            "total_exit_costs": portfolio.total_exit_costs,
            "total_trades": portfolio.total_trades,
            "return_percent": _round_paise(
                ((equity - portfolio.initial_capital) / portfolio.initial_capital) * 100.0
            ) if portfolio.initial_capital > 0 else 0.0,
            "net_pnl": _round_paise(portfolio.realized_pnl + total_unreal),
            "total_equity": equity,
        },
        "positions": [
            {
                "id": p.id,
                "symbol": p.symbol,
                "side": p.side.value,
                "quantity": p.quantity,
                "average_price": p.average_price,
                "entry_transaction_cost": p.entry_transaction_cost,
                "cost_basis": p.cost_basis(),
                "current_price": p.current_price,
                "market_value": p.market_value,
                "unrealized_pnl": p.unrealized_pnl,
                "unrealized_pnl_percent": p.unrealized_pnl_percent,
            }
            for p in positions
        ],
        "total_equity": equity,
    }


@router.get("/reset")
async def reset_portfolio(db: AsyncSession = Depends(get_db)):
    """Reset portfolio to initial state — operational DB only (tests use isolated DB)."""
    await db.execute(delete(Portfolio))
    await db.execute(delete(Position))
    await db.execute(delete(Trade))
    await db.execute(delete(Order))

    portfolio = Portfolio(
        initial_capital=settings.VIRTUAL_CAPITAL,
        current_capital=settings.VIRTUAL_CAPITAL,
        cash_balance=settings.VIRTUAL_CAPITAL,
    )
    db.add(portfolio)
    await db.commit()
    await db.refresh(portfolio)

    return {"message": "Portfolio reset successfully", "initial_capital": settings.VIRTUAL_CAPITAL}


@router.get("/metrics")
async def get_portfolio_metrics(db: AsyncSession = Depends(get_db)):
    """Get detailed portfolio metrics."""
    result = await db.execute(select(Portfolio).where(Portfolio.is_active == True))
    portfolio = result.scalars().first()
    if not portfolio:
        raise HTTPException(status_code=404, detail="Portfolio not found")

    result = await db.execute(select(Trade))
    trades = result.scalars().all()

    result = await db.execute(select(Position))
    positions = list(result.scalars().all())

    # Refresh market values
    total_unreal = 0.0
    for p in positions:
        p.market_value = _round_paise(p.quantity * p.current_price)
        cb = p.cost_basis()
        p.unrealized_pnl = _round_paise(p.market_value - cb)
        total_unreal = _round_paise(total_unreal + p.unrealized_pnl)

    portfolio._cached_unrealized = total_unreal
    portfolio.unrealized_pnl = total_unreal

    metrics = PnLCalculator.calculate_portfolio_metrics(trades, positions)

    return {
        "portfolio_id": portfolio.id,
        "metrics": metrics,
        "total_equity": portfolio.total_equity(),
        "return_percent": portfolio.return_percent(),
        "net_pnl": portfolio.net_pnl(),
        "updated_at": datetime.utcnow().isoformat(),
    }
