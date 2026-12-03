"""Independent operational stop/take monitoring. No entry or inference path."""
import asyncio
from decimal import Decimal
from math import isfinite

from sqlalchemy import select

from app.config import settings
from app.core.logging import get_logger
from app.core.market_calendar import is_market_open
from app.data import get_data_mode
from app.data.market_stream import crypto_stream, nse_stream
from app.engine.crypto_executor import CryptoTransactionError, crypto_executor
from app.engine.quote_safety import fresh
from app.engine.transaction_executor import TransactionExecutionError, transaction_executor
from app.models.base import AsyncSessionLocal
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition
from app.models.portfolio import Portfolio
from app.models.position import Position

logger = get_logger(__name__)


def exit_reason(entry, price, stop, take):
    entry, price, stop, take = map(lambda x: Decimal(str(x)), (entry, price, stop, take))
    if stop > 0 and price <= entry * (1 - stop / 100):
        return 'stop_loss'
    if take > 0 and price >= entry * (1 + take / 100):
        return 'take_profit'
    return None


async def evaluate(scheduler, market, event):
    nse = market == 'nse'
    stop = settings.NSE_STOP_LOSS_PERCENT if nse else settings.CRYPTO_STOP_LOSS_PERCENT
    take = settings.NSE_TAKE_PROFIT_PERCENT if nse else settings.CRYPTO_TAKE_PROFIT_PERCENT
    if nse and (not is_market_open() or get_data_mode() != 'live'):
        return
    if not (stop or take) or not event.get('exchange_timestamp_provided') or not fresh(event.get('timestamp'), 60):
        return
    pos, portfolio = (Position, Portfolio) if nse else (CryptoPosition, CryptoPortfolio)
    price = event.get('last_price' if nse else 'bid')
    if not price or not isfinite(price) or price <= 0:
        return
    async with AsyncSessionLocal() as db:
        p = (await db.scalars(select(pos).join(portfolio, pos.portfolio_id == portfolio.id)
                              .where(portfolio.is_active.is_(True), pos.symbol == event['symbol']))).one_or_none()
        if not p:
            return
        reason = exit_reason(p.average_price, price, stop, take)
        if not reason:
            return
        identity = (p.portfolio_id, p.id, p.quantity, p.average_price, p.opened_at if nse else p.created_at)
        qty, symbol = p.quantity, p.symbol
    # New session: execution reacquires and checks the position under BEGIN IMMEDIATE.
    def guard(current, fill_quote):
        other = (current.portfolio_id, current.id, current.quantity, current.average_price,
                 current.opened_at if nse else current.created_at)
        return other == identity and exit_reason(current.average_price, fill_quote, stop, take) == reason

    async with AsyncSessionLocal() as db:
        if nse:
            await transaction_executor.execute(db, symbol=symbol, side='sell', quantity=int(qty),
                                               strategy_name='ContinuousRisk', reasoning=reason,
                                               is_autonomous=True, exit_guard=guard)
        else:
            await crypto_executor.execute(db, symbol=symbol, side='sell', quantity=qty,
                                          is_autonomous=True, exit_guard=guard)


async def monitor(scheduler, market):
    stream = nse_stream if market == 'nse' else crypto_stream
    async for event in stream.subscribe():
        if event.get('heartbeat'):
            continue
        try:
            await evaluate(scheduler, market, event)
        except (TransactionExecutionError, CryptoTransactionError) as exc:
            logger.info('%s risk exit rejected: %s', market, exc)
        except Exception:
            logger.exception('%s risk evaluation failed; next event will retry', market)


def start_risk(scheduler):
    from app.engine.entry_protection import monitor_entries
    return [asyncio.create_task(monitor(scheduler, market), name=f'{market}-operational-risk')
            for market in ('nse', 'crypto')] + [asyncio.create_task(monitor_entries(), name='operational-entry-protection')]
