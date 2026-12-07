from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from app.api import performance
from app.models.base import AsyncSessionLocal
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.portfolio import Portfolio


@pytest.mark.asyncio
async def test_observed_journal_is_currency_separated_and_bucketed(client):
    async with AsyncSessionLocal() as db:
        db.add(CryptoPortfolio(initial_capital=1000, cash_balance=975.15, realized_pnl=-24.85))
        db.add(Portfolio(initial_capital=100000, current_capital=100000, cash_balance=100000))
        await db.commit()
    now = int(datetime.now(timezone.utc).timestamp())
    bucket = now - now % performance.INTERVAL
    assert await performance.capture('crypto', bucket)
    assert await performance.capture('crypto', bucket + 1)
    response = (await client.get('/api/performance/crypto?range=all')).json()
    assert response['currency'] == 'USD'
    assert len(response['points']) == 1
    assert response['points'][0]['equity'] == 975.15
    assert response['points'][0]['net'] == -24.85
    assert response['daily_pnl'] is None
    assert (await client.get('/api/performance/nse?range=all')).json()['points'] == []


@pytest.mark.asyncio
async def test_stale_or_unreconciled_marks_are_not_recorded(monkeypatch):
    raw = {'positions': [{'valuation_stale': True}], 'portfolio': {'id': 1, 'total_equity': 99, 'initial_capital': 100, 'cash_balance': 1, 'realized_pnl': 0, 'unrealized_pnl': 0}}
    monkeypatch.setattr(performance,'get_portfolio',AsyncMock(return_value=raw))
    assert not await performance.capture('nse')
    raw['positions'][0].update(valuation_stale=False, market_value=98)
    assert not await performance.capture('nse')
    async with AsyncSessionLocal() as db:
        assert await db.scalar(select(func.count()).select_from(performance.Valuation)) == 0


@pytest.mark.asyncio
async def test_nse_snapshot_fallback_requires_unchanged_book(client, monkeypatch):
    import app.data
    from app.core import market_calendar
    from app.data.market_stream import StreamTick, nse_stream
    from app.models.position import Position, PositionSide

    now = int(datetime.now(timezone.utc).timestamp())
    old = datetime.fromtimestamp(now - 600, timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(app.data, 'get_data_mode', lambda: 'live')
    monkeypatch.setattr(market_calendar, 'market_status', lambda: {'is_open': False})
    monkeypatch.setattr(nse_stream, 'latest', {})
    async with AsyncSessionLocal() as db:
        portfolio = Portfolio(initial_capital=1000, current_capital=1000, cash_balance=799,
                              created_at=old, updated_at=old)
        db.add(portfolio)
        await db.flush()
        db.add(Position(portfolio_id=portfolio.id, symbol='TEST.NS', side=PositionSide.LONG,
                        quantity=2, average_price=100, current_price=100, market_value=200,
                        entry_transaction_cost=1, opened_at=old, updated_at=old))
        db.add(performance.Valuation(market='nse', portfolio_id=portfolio.id, bucket=(now-300)//300,
                                    observed_at=now-300, equity=103900, cash=79900, initial=100000,
                                    realized=0, unrealized=3900))
        await db.commit()

    closed = (await client.get('/api/portfolio')).json()
    assert closed['valuation'] == {'status': 'market_closed', 'source': 'valuation_journal',
                                   'as_of': now-300, 'stale': True, 'market_open': False}
    assert closed['total_equity'] == 1039
    assert closed['portfolio']['holdings_value'] == 240
    assert closed['portfolio']['unrealized_pnl'] == 39
    assert closed['positions'][0]['valuation_stale'] is True
    assert not await performance.capture('nse')

    monkeypatch.setattr(market_calendar, 'market_status', lambda: {'is_open': True})
    assert (await client.get('/api/portfolio')).json()['valuation']['status'] == 'stale'
    nse_stream.latest['TEST.NS'] = StreamTick('TEST.NS', 123, exchange_ts=str(now))
    fresh = (await client.get('/api/portfolio')).json()
    assert fresh['valuation']['status'] == 'fresh'
    assert fresh['total_equity'] == 1045

    nse_stream.latest.clear()
    async with AsyncSessionLocal() as db:
        position = await db.scalar(select(Position))
        assert position.current_price == 100
        # Change the book without changing the aggregate cost basis.
        position.symbol = 'OTHER.NS'
        position.updated_at = datetime.fromtimestamp(now - 100, timezone.utc).replace(tzinfo=None)
        await db.commit()
    changed = (await client.get('/api/portfolio')).json()
    assert changed['valuation']['source'] == 'stored_position_marks'
    assert changed['total_equity'] == 999
