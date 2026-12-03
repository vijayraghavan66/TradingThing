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
