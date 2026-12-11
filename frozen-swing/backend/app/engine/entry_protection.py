"""Persisted entry-only circuit breakers for the two operational books.

All writes and entry checks run under SQLite BEGIN IMMEDIATE. Marks come
from the shared feed, never stamped with a new time by this module.
"""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite

from sqlalchemy import Column, Integer, String, select, text

from app.config import settings
from app.core.logging import get_logger
from app.core.market_calendar import IST, is_market_open
from app.data import get_data_mode
from app.data.market_stream import crypto_stream, nse_stream
from app.engine.quote_safety import fresh
from app.models.base import Base, AsyncSessionLocal
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition
from app.models.portfolio import Portfolio
from app.models.position import Position

logger = get_logger(__name__)


class OperationalRisk(Base):
    __tablename__ = 'operational_risk'
    market = Column(String, primary_key=True)
    portfolio_id = Column(Integer, primary_key=True)
    day = Column(String, nullable=False)
    day_open_minor = Column(Integer, nullable=False)
    high_minor = Column(Integer, nullable=False)
    day_locked = Column(Integer, nullable=False, default=0)
    drawdown_locked = Column(Integer, nullable=False, default=0)


async def persisted_rejection(db, market, portfolio_id):
    state = await db.get(OperationalRisk, (market, portfolio_id))
    if state is None:
        return None
    if state.drawdown_locked:
        return 'Entry blocked: persistent portfolio drawdown limit'
    if state.day_locked:
        return 'Entry blocked: persistent daily loss limit'
    return None


def minor(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def equity_minor(market, portfolio, positions, now, quote_symbol=None, quote_price=None, quote_stamp=None):
    nse = market == 'nse'
    stream = nse_stream if nse else crypto_stream
    max_age = settings.STALE_DATA_SECONDS if nse else 60
    equity = minor(portfolio.cash_balance)
    for position in positions:
        tick = stream.latest.get(position.symbol)
        if quote_symbol == position.symbol and fresh(quote_stamp, max_age, now.timestamp()):
            price = quote_price
        elif tick and fresh(tick.exchange_ts, max_age, now.timestamp()):
            price = tick.price if nse else tick.bid
        else:
            return None
        if price is None or not isfinite(price) or price <= 0:
            return None
        equity += minor(Decimal(str(position.quantity)) * Decimal(str(price)))
    return equity


async def observe(db, market, portfolio, positions, *, now=None, **quote):
    """Return entry-blocking reason. Caller commits observations even on rejection."""
    now = now or datetime.now(timezone.utc)
    day = now.astimezone(IST if market == 'nse' else timezone.utc).date().isoformat()
    state = await db.get(OperationalRisk, (market, portfolio.id))
    equity = equity_minor(market, portfolio, positions, now, **quote)
    if equity is None:
        return 'Entry blocked: fresh marks unavailable for all holdings'
    if state is None:
        # No invented prior peak: initial capital is the only known historical reference.
        state = OperationalRisk(market=market, portfolio_id=portfolio.id, day=day,
                                day_open_minor=equity, high_minor=max(minor(portfolio.initial_capital), equity),
                                day_locked=0, drawdown_locked=0)
        db.add(state)
    elif day > state.day:
        state.day, state.day_open_minor, state.day_locked = day, equity, 0
    elif day < state.day:
        return 'Entry blocked: valuation clock predates persisted risk state'
    state.high_minor = max(state.high_minor, equity)
    if (state.day_open_minor - equity) * 100 >= state.day_open_minor * Decimal(str(settings.MAX_DAILY_LOSS_PERCENT)):
        state.day_locked = 1
    if (state.high_minor - equity) * 100 >= state.high_minor * Decimal(str(settings.MAX_DRAWDOWN_PERCENT)):
        state.drawdown_locked = 1
    if state.drawdown_locked:
        return 'Entry blocked: persistent portfolio drawdown limit'
    if state.day_locked:
        return 'Entry blocked: persistent daily loss limit'
    return None


async def sample_once(market):
    nse = market == 'nse'
    if nse and (get_data_mode() != 'live' or not is_market_open()):
        return
    pf, pos = (Portfolio, Position) if nse else (CryptoPortfolio, CryptoPosition)
    async with AsyncSessionLocal() as db:
        await db.execute(text('BEGIN IMMEDIATE'))
        portfolio = await db.scalar(select(pf).where(pf.is_active.is_(True)))
        if portfolio:
            positions = list(await db.scalars(select(pos).where(pos.portfolio_id == portfolio.id)))
            await observe(db, market, portfolio, positions)
        await db.commit()


async def monitor_entries():
    while True:
        for market in ('nse', 'crypto'):
            try:
                await sample_once(market)
            except Exception:
                logger.exception('%s entry-protection observation failed', market)
        await asyncio.sleep(5)
