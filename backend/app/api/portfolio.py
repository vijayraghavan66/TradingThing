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
from datetime import datetime, timezone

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
async def portfolio_endpoint(db: AsyncSession = Depends(get_db)):
    return await get_portfolio(db)


async def get_portfolio(db: AsyncSession, create=True):
    """Value the active book without changing persisted position marks."""
    from app.data import get_data_mode
    result = await db.execute(select(Portfolio).where(Portfolio.is_active == True))
    portfolio = result.scalars().first()

    if not portfolio:
        if not create:
            return None
        portfolio = Portfolio(
            initial_capital=settings.VIRTUAL_CAPITAL,
            current_capital=settings.VIRTUAL_CAPITAL,
            cash_balance=settings.VIRTUAL_CAPITAL,
        )
        db.add(portfolio)
        await db.commit()
        await db.refresh(portfolio)

    # positions
    from math import isfinite
    from app.data.market_stream import nse_stream
    from app.engine.quote_safety import fresh
    result = await db.execute(select(Position).where(Position.portfolio_id == portfolio.id))
    positions = list(result.scalars().all())
    from app.core.market_calendar import market_status
    from app.engine.quote_safety import exchange_epoch

    live = get_data_mode() == 'live'
    is_open = market_status()['is_open'] if live else None
    marks = {}
    position_values = {}
    total_mv = total_unreal = 0.0
    for p in positions:
        price = p.current_price
        tick = nse_stream.latest.get(p.symbol)
        if live and tick and isfinite(tick.price) and tick.price > 0 and fresh(tick.exchange_ts, 120):
            marks[p.id] = tick.exchange_ts
            price = tick.price
        basis = p.cost_basis()
        value = _round_paise(p.quantity * price)
        unrealized = _round_paise(value - basis)
        position_values[p.id] = {
            'current_price': price, 'market_value': value, 'unrealized_pnl': unrealized,
            'unrealized_pnl_percent': _round_paise(unrealized / basis * 100) if basis > 0 else 0.0,
        }
        total_mv = _round_paise(total_mv + value)
        total_unreal = _round_paise(total_unreal + unrealized)
    valuation_at = None
    if not positions:
        status, source = 'cash_only', 'ledger'
    elif len(marks) == len(positions):
        status, source = ('fresh' if is_open else 'market_closed'), 'exchange_quotes'
        valuation_at = int(min(exchange_epoch(stamp) for stamp in marks.values()))
    else:
        status, source = 'stale', 'stored_position_marks'
        snapshot = await _matching_nse_valuation(db, portfolio, positions) if live else None
        if snapshot is not None:
            status, source = ('stale' if is_open else 'market_closed'), 'valuation_journal'
            valuation_at = snapshot.observed_at
            total_mv = (snapshot.equity - snapshot.cash) / 100
            total_unreal = snapshot.unrealized / 100

    equity = _round_paise(portfolio.cash_balance + total_mv)

    return {
        "portfolio": {
            "id": portfolio.id,
            "initial_capital": portfolio.initial_capital,
            "current_capital": portfolio.current_capital,
            "cash_balance": portfolio.cash_balance,
            "unrealized_pnl": total_unreal,
            "realized_pnl": portfolio.realized_pnl,
            "holdings_value": total_mv,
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
                **position_values[p.id],
                "valuation_timestamp": marks.get(p.id),
                "valuation_stale": p.id not in marks,
            }
            for p in positions
        ],
        "total_equity": equity,
        "valuation": {"status": status, "source": source, "as_of": valuation_at,
                      "stale": status in ('stale', 'market_closed'), "market_open": is_open},
    }


async def _matching_nse_valuation(db, portfolio, positions):
    """Use observed totals only if they still describe this book, not an earlier position set."""
    from app.api.performance import Valuation, cents

    row = await db.scalar(select(Valuation).where(
        Valuation.market == 'nse', Valuation.portfolio_id == portfolio.id,
    ).order_by(Valuation.observed_at.desc()).limit(1))
    if row is None:
        return None
    if (row.cash, row.initial, row.realized) != tuple(cents(v) for v in (
        portfolio.cash_balance, portfolio.initial_capital, portfolio.realized_pnl,
    )):
        return None
    # The journal timestamp is bucketed to a whole second. A ledger mutation in
    # that same second is ambiguous, so do not serve the snapshot in that case.
    last_trade = await db.scalar(select(Trade.filled_at).where(
        Trade.portfolio_id == portfolio.id,
    ).order_by(Trade.filled_at.desc()).limit(1))
    changes = [portfolio.created_at, portfolio.updated_at, last_trade]
    changes.extend(stamp for p in positions for stamp in (p.opened_at, p.updated_at))
    if any(stamp is not None and (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()
           >= row.observed_at for stamp in changes):
        return None
    # Check the position cost basis at the same paise precision as the journal.
    basis = sum(cents(p.cost_basis()) for p in positions)
    if (row.equity - row.initial != row.realized + row.unrealized
            or row.equity - row.cash != basis + row.unrealized):
        return None
    return row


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
