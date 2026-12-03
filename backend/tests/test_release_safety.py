"""Release safeguards tested with the isolated SQLite test database."""
import asyncio
import importlib
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.market_calendar import market_status, next_session_start
from app.engine.entry_protection import OperationalRisk, observe
from app.models.base import AsyncSessionLocal
from app.models.nse_request import NSEOrderRequest
from app.models.order import Order
from app.models.portfolio import Portfolio


async def test_nse_idempotency_parallel_restart_outage_and_mismatch(client, monkeypatch):
    body = dict(symbol='RELIANCE.NS', side='buy', quantity=4)
    header = {'Idempotency-Key': 'parallel-request-1'}
    replies = await asyncio.gather(*(client.post('/api/orders', json=body, headers=header) for _ in range(12)))
    assert all(reply.status_code == 200 and reply.json() == replies[0].json() for reply in replies)
    assert replies[0].json()['success']
    async with AsyncSessionLocal() as db:
        assert len((await db.scalars(select(Order))).all()) == 1
        assert len((await db.scalars(select(NSEOrderRequest))).all()) == 1
    tx = importlib.import_module('app.engine.transaction_executor')
    monkeypatch.setattr(tx, 'get_data_mode', lambda: 'live')
    monkeypatch.setattr(tx, 'market_status', lambda: {'is_open': False})
    async with AsyncSessionLocal() as db:
        assert await tx.TransactionExecutor().execute(db, **body, request_id=header['Idempotency-Key']) == replies[0].json()
    assert (await client.post('/api/orders', json=dict(body, quantity=3), headers=header)).status_code == 409
    assert (await client.post('/api/orders', json=body, headers={'Idempotency-Key': 'invalid key'})).status_code == 400


async def test_receipt_and_fill_rollback_together(client, monkeypatch):
    tx = importlib.import_module('app.engine.transaction_executor')
    body = dict(symbol='RELIANCE.NS', side='buy', quantity=4, request_id='retry-safe')
    with monkeypatch.context() as fault:
        fault.setattr(AsyncSession, 'commit', AsyncMock(side_effect=RuntimeError('injected')))
        async with AsyncSessionLocal() as db:
            with pytest.raises(RuntimeError, match='injected'):
                await tx.transaction_executor.execute(db, **body)
    async with AsyncSessionLocal() as db:
        assert await db.scalar(select(Portfolio)) is None
        assert await db.scalar(select(NSEOrderRequest)) is None
        assert (await tx.transaction_executor.execute(db, **body))['success']


async def test_loss_rollover_drawdown_latch_and_stale_marks():
    opening = datetime(2026, 12, 4, 3, 45, tzinfo=timezone.utc)
    async with AsyncSessionLocal() as db:
        pf = Portfolio(initial_capital=100000, cash_balance=100000, current_capital=100000)
        db.add(pf)
        await db.flush()
        pid = pf.id
        assert await observe(db, 'nse', pf, [], now=opening) is None
        await db.commit()
    async with AsyncSessionLocal() as db:
        pf = await db.get(Portfolio, pid)
        pf.cash_balance = 95000
        assert 'daily loss' in await observe(db, 'nse', pf, [], now=opening + timedelta(hours=1))
        pf.cash_balance = 97000
        assert 'daily loss' in await observe(db, 'nse', pf, [], now=opening + timedelta(hours=2))
        await db.commit()
    async with AsyncSessionLocal() as db:
        pf = await db.get(Portfolio, pid)
        assert (await db.get(OperationalRisk, ('nse', pid))).day_locked == 1
        assert await observe(db, 'nse', pf, [], now=opening + timedelta(days=1)) is None
        pf.cash_balance = 90000
        assert 'drawdown' in await observe(db, 'nse', pf, [], now=opening + timedelta(days=1, hours=1))
        await db.commit()
    async with AsyncSessionLocal() as db:
        pf = await db.get(Portfolio, pid)
        pf.cash_balance = 100000
        assert 'drawdown' in await observe(db, 'nse', pf, [], now=opening + timedelta(days=2))
        assert 'fresh marks' in await observe(db, 'nse', pf, [SimpleNamespace(symbol='NOT-IN-FEED', quantity=1)], now=opening)
        assert await observe(db, 'crypto', pf, [], now=opening) is None


async def test_latched_book_can_exit_and_dp_is_charged_once(client, monkeypatch):
    assert (await client.post('/api/orders', json=dict(symbol='RELIANCE.NS', side='buy', quantity=4))).json()['success']
    tx = importlib.import_module('app.engine.transaction_executor')
    monkeypatch.setattr(tx, 'get_data_mode', lambda: 'live')
    monkeypatch.setattr(tx, 'market_status', lambda: {'is_open': True})
    monkeypatch.setattr(tx.upstox_client, 'auth_valid', True)
    monkeypatch.setattr(tx.upstox_client, 'get_quote', AsyncMock(side_effect=lambda _: dict(last_price=100., exchange_timestamp=time.time())))
    from app.data.market_stream import nse_stream, StreamTick
    stamp = datetime.now(timezone.utc).isoformat()
    monkeypatch.setitem(nse_stream.latest, 'RELIANCE.NS', StreamTick('RELIANCE.NS', 100., exchange_ts=stamp))
    async with AsyncSessionLocal() as db:
        pid = await db.scalar(select(Portfolio.id))
        db.add(OperationalRisk(market='nse', portfolio_id=pid, day=datetime.now(timezone.utc).astimezone(importlib.import_module('app.core.market_calendar').IST).date().isoformat(),
                               day_open_minor=10_000_000, high_minor=10_000_000, day_locked=0, drawdown_locked=1))
        await db.commit()
    rejected = await client.post('/api/orders', json=dict(symbol='ITC.NS', side='buy', quantity=1))
    assert rejected.status_code == 409 and 'drawdown' in rejected.json()['detail']
    sales = await asyncio.gather(*(client.post('/api/orders', json=dict(symbol='RELIANCE.NS', side='sell', quantity=2)) for _ in range(2)))
    assert all(s.status_code == 200 and s.json()['success'] for s in sales)
    fees = sorted(s.json()['order']['transaction_cost'] for s in sales)
    assert fees == [23.81, 47.41]
    p = (await client.get('/api/portfolio')).json()['portfolio']
    assert p['unrealized_pnl'] == 0 and p['cash_balance'] == p['total_equity']
    assert round(p['total_equity'] - p['initial_capital'], 2) == p['realized_pnl']


def test_calendar_ist_holidays_special_windows_and_fail_closed(tmp_path, monkeypatch):
    assert not market_status(datetime(2026, 12, 25, 11))['is_open']
    assert market_status(datetime(2026, 2, 1, 11))['is_open']  # Sunday Budget session
    assert market_status(datetime(2026, 12, 4, 3, 45, tzinfo=timezone.utc))['is_open']
    assert not market_status(datetime(2026, 12, 4, 15, 30))['is_open']
    assert market_status(datetime(2027, 1, 4, 11))['status'] == 'calendar_unavailable'
    assert next_session_start(datetime(2026, 12, 24, 16)).date().isoformat() == '2026-12-28'
    path = tmp_path / 'nse.json'
    path.write_text(json.dumps(dict(years=[2027], source='https://nsearchives.nseindia.com/example',
                                  exceptions={'2027-01-02': [['10:00', '11:00'], ['12:00', '13:00']]})))
    monkeypatch.setattr(settings, 'NSE_CALENDAR_FILE', str(path))
    assert market_status(datetime(2027, 1, 2, 10, 30))['is_open']
    assert not market_status(datetime(2027, 1, 2, 11, 30))['is_open']
    assert next_session_start(datetime(2027, 1, 2, 11, 30)).hour == 12
    path.write_text('{broken')
    assert market_status(datetime(2027, 1, 2, 12, 30))['status'] == 'calendar_unavailable'


async def test_crypto_protective_exit_while_autonomy_is_disabled(client, monkeypatch):
    from app.data.kraken_provider import kraken_client
    from app.data.market_stream import crypto_stream, StreamTick
    from app.engine.continuous_risk import evaluate
    from app.engine.crypto_executor import CryptoTransactionError
    from app.engine.scheduler import scheduler
    monkeypatch.setattr(scheduler, 'crypto_autonomous_enabled', False)
    stamp = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(kraken_client, 'get_quote', AsyncMock(return_value=dict(bid=99., ask=100., timestamp=stamp)))
    buy = await client.post('/api/crypto/orders', json=dict(symbol='BTC/USD', side='buy', quantity='1'))
    assert buy.status_code == 200 and buy.json()['success']
    monkeypatch.setattr(settings, 'CRYPTO_STOP_LOSS_PERCENT', 2)
    monkeypatch.setitem(crypto_stream.latest, 'BTC/USD', StreamTick('BTC/USD', 95., bid=95., ask=96., exchange_ts=stamp))
    event = crypto_stream.latest['BTC/USD'].to_dict()
    monkeypatch.setattr(kraken_client, 'is_symbol_stale', lambda _: True)
    with pytest.raises(CryptoTransactionError, match='stale quote'):
        await evaluate(scheduler, 'crypto', event)
    monkeypatch.setattr(kraken_client, 'is_symbol_stale', lambda _: False)
    await evaluate(scheduler, 'crypto', event)
    fills = (await client.get('/api/crypto/trades')).json()['trades']
    assert {f['side'] for f in fills} == {'buy', 'sell'}
    p = (await client.get('/api/crypto/portfolio')).json()['portfolio']
    assert (p['cash_balance'], p['realized_pnl'], p['unrealized_pnl']) == (994.22, -5.78, 0)


async def test_ollama_discovery_does_not_preload_and_inference_passes_idle_limit(monkeypatch):
    from unittest.mock import Mock
    import ollama
    from app.strategies.ai_strategy import AIStrategy
    ollama_client = Mock()
    ollama_client.list.return_value = SimpleNamespace(models=[SimpleNamespace(model='llama3.2:3b')])
    ollama_client.generate.return_value = SimpleNamespace(response='{"signal":"hold","confidence":50,"reasoning":"No edge"}')
    monkeypatch.setattr(ollama, 'Client', Mock(return_value=ollama_client))
    monkeypatch.setattr(settings, 'AI_IDLE_SECONDS', 37)
    strategy = AIStrategy()
    assert await strategy.initialize_ai()
    ollama_client.generate.assert_not_called()
    await strategy._infer_impl('isolated market summary')
    assert ollama_client.generate.call_args.kwargs['keep_alive'] == 37
    assert ollama_client.generate.call_args.kwargs['model'] == 'llama3.2:3b'
