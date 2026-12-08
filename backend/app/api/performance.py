"""Bounded, observed operational portfolio marks. No historical reconstruction."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy import String, Integer, select, delete, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.logging import get_logger
from app.models.base import Base, AsyncSessionLocal, get_db
from app.api.portfolio import get_portfolio
from app.api.crypto import read_crypto_portfolio

router = APIRouter()
logger = get_logger(__name__)
INTERVAL = 300
valuation_status = {}
RETENTION = 90 * 86400


class Valuation(Base):
    __tablename__ = 'portfolio_valuations'
    market: Mapped[str] = mapped_column(String(6), primary_key=True)
    bucket: Mapped[int] = mapped_column(Integer, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    observed_at: Mapped[int] = mapped_column(Integer)
    equity: Mapped[int] = mapped_column(Integer)
    cash: Mapped[int] = mapped_column(Integer)
    realized: Mapped[int] = mapped_column(Integer)
    unrealized: Mapped[int] = mapped_column(Integer)
    initial: Mapped[int] = mapped_column(Integer)


def cents(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


async def capture(market, now=None):
    now = int(datetime.now(timezone.utc).timestamp()) if now is None else now
    async with AsyncSessionLocal() as db:
        data = await (get_portfolio(db, create=False) if market == 'nse' else read_crypto_portfolio(db, create=False))
    stale = [p.get('symbol', 'unknown') for p in data['positions'] if p.get('valuation_stale', True)] if data else []
    source = data.get('valuation', {}).get('source') if data else None
    if not data or stale or source == 'valuation_journal':
        valuation_status[market] = dict(at=now, result='no_portfolio' if not data else 'stale_marks', stale_symbols=stale, source=source)
        return False
    p = data['portfolio']
    equity, cash, initial, realized, unrealized = [cents(p[k]) for k in ('total_equity', 'cash_balance', 'initial_capital', 'realized_pnl', 'unrealized_pnl')]
    holdings = sum(cents(row['market_value']) for row in data['positions'])
    if equity != cash + holdings or equity - initial != realized + unrealized:
        valuation_status[market] = dict(at=now, result='accounting_mismatch')
        logger.warning('%s valuation skipped: accounting did not reconcile', market)
        return False
    async with AsyncSessionLocal() as db:
        await db.execute(text('INSERT OR IGNORE INTO portfolio_valuations VALUES (:m,:b,:p,:t,:e,:c,:r,:u,:i)'),
                         dict(m=market, b=now // INTERVAL, p=p['id'], t=now, e=equity, c=cash, r=realized, u=unrealized, i=initial))
        await db.execute(delete(Valuation).where(Valuation.market == market, Valuation.observed_at < now - RETENTION))
        await db.commit()
    valuation_status[market] = dict(at=now, result='reconciled', source=source)
    return True


async def _sample_market(market):
    while True:
        try:
            async with asyncio.timeout(25):
                await capture(market)
        except Exception:
            valuation_status[market] = dict(at=int(datetime.now(timezone.utc).timestamp()), result='capture_failed')
            logger.exception('%s portfolio snapshot failed', market)
        await asyncio.sleep(INTERVAL)


async def sample_valuations():
    async with asyncio.TaskGroup() as workers:
        for market in ('nse', 'crypto'):
            workers.create_task(_sample_market(market))


@router.get('/journal/status')
async def journal_status():
    return dict(valuation_status)


@router.get('/{market}')
async def performance(market: Literal['nse', 'crypto'], range: Literal['today', '24h', '7d', '30d', '90d', 'all'] = '7d', db=Depends(get_db)):
    from zoneinfo import ZoneInfo
    from app.models.portfolio import Portfolio
    from app.models.crypto_portfolio import CryptoPortfolio
    model = Portfolio if market == 'nse' else CryptoPortfolio
    portfolio_id = await db.scalar(select(model.id).where(model.is_active.is_(True)).order_by(model.id.desc()).limit(1))
    now = datetime.now(ZoneInfo('Asia/Kolkata') if market == 'nse' else timezone.utc)
    day = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    cutoff = {'today': day, '24h': now.timestamp()-86400, '7d': now.timestamp()-7*86400,
              '30d': now.timestamp()-30*86400, '90d': now.timestamp()-RETENTION, 'all': 0}[range]
    query = select(Valuation).where(Valuation.market == market, Valuation.portfolio_id == portfolio_id)
    rows = (await db.scalars(query.where(Valuation.observed_at >= cutoff).order_by(Valuation.bucket))).all()
    # For long ranges keep the last observation in each display bucket; retain extrema for drawdown calculation.
    stride = max(1, (len(rows) + 719) // 720)
    peak = None
    points = []
    for i, row in enumerate(rows):
        peak = max(peak if peak is not None else row.equity, row.equity)
        if (i+1) % stride and i != len(rows)-1:
            continue
        points.append(dict(time=row.observed_at, equity=row.equity/100, realized=row.realized/100,
                           unrealized=row.unrealized/100, net=(row.equity-row.initial)/100,
                           return_pct=100*(row.equity-row.initial)/row.initial if row.initial else None,
                           drawdown=100*(row.equity-peak)/peak if peak else None))
    before = await db.scalar(query.where(Valuation.observed_at < day).order_by(Valuation.bucket.desc()).limit(1))
    latest = await db.scalar(query.order_by(Valuation.bucket.desc()).limit(1))
    # An old observation is not a day-open baseline. Do not estimate missing days.
    daily = (latest.equity-before.equity)/100 if before and latest and latest.observed_at >= day and day-before.observed_at <= 2*INTERVAL else None
    target = None
    if market == 'nse':
        from app.api.profit_objective import objective, START
        from app.config import settings
        days_back = max(START, now.date() - timedelta(days=89)) - timedelta(days=14)
        boundary = datetime.combine(days_back, datetime.min.time(), now.tzinfo).timestamp()
        # This only reads the retained journal. The target never reaches order execution.
        target_rows = rows if cutoff <= boundary else (await db.scalars(
            query.where(Valuation.observed_at >= boundary).order_by(Valuation.bucket))).all()
        target = objective(target_rows, now, cents(settings.NSE_DAILY_RESEARCH_TARGET_INR),
                           latest.initial if latest else cents(settings.VIRTUAL_CAPITAL))
        daily = target['today_net']
    return dict(market=market, currency='INR' if market == 'nse' else 'USD', points=points, daily_pnl=daily,
                latest_at=latest.observed_at if latest else None, initial_capital=latest.initial/100 if latest else None,
                retention_days=90, sample_seconds=INTERVAL, research_target=target)
