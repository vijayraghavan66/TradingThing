import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.engine import continuous_risk as risk
from app.engine.quote_safety import exchange_epoch, fresh
from app.models.base import AsyncSessionLocal
from app.models.position import Position


def test_exchange_time_rejects_missing_naive_expired_future():
    now = 1796317655.5
    assert exchange_epoch('1796317655500') == now
    assert exchange_epoch('2026-12-03T17:07:35.500Z') == now
    for stamp in (None, '2026-12-03T17:07:35.500', now - 121, now + 3, 'NaN'):
        assert not fresh(stamp, 120, now)


@pytest.mark.asyncio
async def test_continuous_stop_revalidates_and_ignores_stale_or_outage(client, monkeypatch):
    from app.engine.scheduler import scheduler
    monkeypatch.setattr(scheduler, 'autonomous_enabled', True)
    import importlib
    tx_module = importlib.import_module('app.engine.transaction_executor')
    monkeypatch.setattr(tx_module, 'get_current_price_auto', AsyncMock(return_value=100))
    r = await client.post('/api/orders', json=dict(symbol='RELIANCE.NS', side='buy', quantity=4))
    assert r.status_code == 200, r.text
    monkeypatch.setattr(tx_module, 'get_data_mode', lambda: 'live')
    monkeypatch.setattr(tx_module, 'market_status', lambda: {'is_open': True})
    monkeypatch.setattr(risk, 'get_data_mode', lambda: 'live')
    monkeypatch.setattr(risk, 'is_market_open', lambda: True)
    monkeypatch.setattr(risk.settings, 'NSE_STOP_LOSS_PERCENT', 2)
    monkeypatch.setattr(tx_module.upstox_client, 'auth_valid', True)
    quote = {'last_price': 100, 'exchange_timestamp': time.time()}
    monkeypatch.setattr(tx_module.upstox_client, 'get_quote', AsyncMock(side_effect=lambda _: quote.copy()))
    scheduler = SimpleNamespace(autonomous_enabled=True, crypto_autonomous_enabled=False)
    event = dict(symbol='RELIANCE.NS', last_price=90, timestamp=time.time()-61, exchange_timestamp_provided=True)
    await risk.evaluate(scheduler, 'nse', event)
    tx_module.upstox_client.get_quote.assert_not_called()
    event['timestamp'] = time.time()
    with pytest.raises(tx_module.TransactionExecutionError, match='no longer applicable'):
        await risk.evaluate(scheduler, 'nse', event)
    async with AsyncSessionLocal() as db:
        assert (await db.scalars(select(Position))).one().quantity == 4
    quote.update(last_price=90, exchange_timestamp=time.time()-121)
    with pytest.raises(tx_module.TransactionExecutionError, match='stale'):
        await risk.evaluate(scheduler, 'nse', event)
    quote.update(exchange_timestamp=time.time())
    await risk.evaluate(scheduler, 'nse', event)
    async with AsyncSessionLocal() as db:
        assert (await db.scalars(select(Position))).first() is None


@pytest.mark.asyncio
async def test_manual_concurrent_nse_buys_no_duplicate(client, monkeypatch):
    import asyncio
    import importlib
    tx_module = importlib.import_module('app.engine.transaction_executor')
    monkeypatch.setattr(tx_module, 'get_current_price_auto', AsyncMock(return_value=100))
    order = dict(symbol='RELIANCE.NS', side='buy', quantity=4)
    responses = await asyncio.gather(*(client.post('/api/orders', json=order) for _ in range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    async with AsyncSessionLocal() as db:
        assert (await db.scalars(select(Position))).one().quantity == 4
