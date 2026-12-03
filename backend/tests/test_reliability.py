"""Isolated failure injection and regression tests for execution and recovery."""
import asyncio
import importlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.data.kraken_provider import KrakenProvider
from app.engine.scheduler import TradingScheduler
from app.engine.execution import OrderExecutor
from app.models.base import AsyncSessionLocal
from app.models.order import Order, OrderSide
from app.models.portfolio import Portfolio
from app.models.position import Position
from app.models.trade import Trade


async def test_stress_position_limit_and_concurrent_exits(client):
    # Independent HTTP requests obtain distinct sessions from the SQLite pool.
    requests = [dict(symbol=f'STOCK{i}.NS', side='buy', quantity=1) for i in range(12)]
    results = await asyncio.gather(*(client.post('/api/orders', json=p) for p in requests for _ in range(2)))
    assert all(r.status_code in (200, 400, 409) for r in results)
    assert sum(r.status_code == 200 and r.json()['success'] for r in results) == 5
    async with AsyncSessionLocal() as db:
        held = list(await db.scalars(select(Position)))
        assert len({p.symbol for p in held}) == len(held) == 5
        symbol = held[0].symbol
    exits = await asyncio.gather(*(client.post('/api/orders', json=dict(symbol=symbol, side='sell', quantity=1)) for _ in range(8)))
    assert sum(r.status_code == 200 and r.json()['success'] for r in exits) == 1
    assert sum(r.status_code == 400 for r in exits) == 7
    p = (await client.get('/api/portfolio')).json()['portfolio']
    assert round(p['total_equity'] - p['initial_capital'], 2) == round(p['realized_pnl'] + p['unrealized_pnl'], 2)


async def test_failure_before_commit_rolls_back_every_mutation(monkeypatch, client):
    tx = importlib.import_module('app.engine.transaction_executor')
    from sqlalchemy.ext.asyncio import AsyncSession
    with monkeypatch.context() as fault:
        fault.setattr(AsyncSession, 'commit', AsyncMock(side_effect=RuntimeError('injected commit failure')))
        async with AsyncSessionLocal() as db:
            with pytest.raises(RuntimeError, match='injected commit failure'):
                await tx.transaction_executor.execute(db, symbol='RELIANCE.NS', side='buy', quantity=4)
    async with AsyncSessionLocal() as db:
        for model in (Order, Trade, Position, Portfolio):
            assert (await db.scalars(select(model))).first() is None
    assert (await client.post('/api/orders', json=dict(symbol='RELIANCE.NS', side='buy', quantity=4))).json()['success']


async def test_actual_notional_cash_fees_and_replay_gate(client, monkeypatch):
    tx = importlib.import_module('app.engine.transaction_executor')
    executor = tx.transaction_executor
    assert executor._order_executor.calculate_transaction_costs(10000, OrderSide.BUY) == 35.46
    assert executor._order_executor.calculate_transaction_costs(10000, OrderSide.SELL, charge_dp=False) == 33.96
    async with AsyncSessionLocal() as db:
        db.add(Portfolio(initial_capital=100_000, current_capital=100_000, cash_balance=110))
        await db.commit()
    rejected = await client.post('/api/orders', json=dict(symbol='RELIANCE.NS', side='buy', quantity=1))
    assert not rejected.json()['success'] and 'cash' in rejected.json()['message']
    assert rejected.json()['order']['id'] is None
    monkeypatch.setattr(tx, 'get_current_price_auto', AsyncMock(return_value=1500))
    high_value = await client.post('/api/orders', json=dict(symbol='RELIANCE.NS', side='buy', quantity=10))
    assert not high_value.json()['success'] and 'position size' in high_value.json()['message']
    monkeypatch.setattr(tx, 'get_data_mode', lambda: 'replay')
    assert (await client.post('/api/orders', json=dict(symbol='RELIANCE.NS', side='buy', quantity=1))).status_code == 400
    assert not (await client.get('/api/orders')).json()['orders']


def test_scheduler_state_failure_leaves_previous_state_and_can_restart(tmp_path, monkeypatch):
    mod = importlib.import_module('app.engine.scheduler')
    monkeypatch.setattr(TradingScheduler, '_STATE_FILE', str(tmp_path / 'settings.json'))
    scheduler = TradingScheduler()
    scheduler.set_autonomous(equities=True, crypto=False)
    assert TradingScheduler().autonomous_enabled is True
    assert TradingScheduler().crypto_autonomous_enabled is False
    with monkeypatch.context() as fault:
        fault.setattr(mod.os, 'replace', lambda *_: (_ for _ in ()).throw(OSError('disk failure')))
        with pytest.raises(OSError):
            scheduler.set_autonomous(equities=False, crypto=True)
    assert (scheduler.autonomous_enabled, scheduler.crypto_autonomous_enabled) == (True, False)
    assert TradingScheduler().autonomous_enabled is True
    assert len(list(tmp_path.iterdir())) == 1


def test_recover_committed_wal_data_without_uncommitted_rows(tmp_path, monkeypatch):
    scheduler = TradingScheduler()
    monkeypatch.setattr(scheduler, 'BACKUP_DIR', str(tmp_path / 'backups'))
    source = tmp_path / 'source.db'
    with sqlite3.connect(source) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA wal_autocheckpoint=0')
        db.execute('CREATE TABLE fills (price INTEGER)')
        db.execute('INSERT INTO fills VALUES (125)')
        db.commit()
        db.execute('INSERT INTO fills VALUES (999)')
        scheduler._backup_sqlite(source, datetime.now(timezone.utc))
        db.rollback()
    with sqlite3.connect(next((tmp_path / 'backups').glob('*.bak'))) as restored:
        assert restored.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert restored.execute('SELECT price FROM fills').fetchall() == [(125,)]


async def test_kraken_ignores_malformed_ticker_and_cancels_without_reconnect(monkeypatch):
    mod = importlib.import_module('app.data.kraken_provider')
    stream_mod = importlib.import_module('app.data.market_stream')
    provider = KrakenProvider()
    ingest = AsyncMock()
    monkeypatch.setattr(stream_mod.crypto_stream, 'ingest', ingest)
    ready = asyncio.Event()
    class Socket:
        frames = iter([{'channel': 'heartbeat'}, {'channel': 'ticker', 'data': [
            {'symbol': 'BTC/USD', 'bid': 'NaN'},
            {'symbol': 'BTC/USD', 'bid': 99, 'ask': 100, 'last': 99.5},
        ]}])
        async def recv(self):
            frame = next(self.frames, None)
            if frame is not None:
                return json.dumps(frame)
            ready.set()
            await asyncio.Future()
        close = AsyncMock()
    provider._ws = Socket()
    provider._ws_connected = True
    provider._ws_symbols = {'BTC/USD'}
    provider._last_rest_update = time.monotonic()
    reconnect = AsyncMock()
    monkeypatch.setattr(mod.websockets, 'connect', reconnect)
    provider._ws_task = asyncio.create_task(provider._ws_reader())
    await asyncio.wait_for(ready.wait(), 2)
    assert ingest.await_count == 1
    assert not provider.is_symbol_stale('BTC/USD')
    assert provider.is_symbol_stale('ETH/USD')
    await asyncio.wait_for(provider.disconnect_websocket(), 2)
    reconnect.assert_not_called()
    assert provider.is_symbol_stale('BTC/USD')


async def test_kraken_reconnect_has_one_owner_and_restores_subscriptions(monkeypatch):
    mod = importlib.import_module('app.data.kraken_provider')
    provider = KrakenProvider()
    entered_backoff, resume = asyncio.Event(), asyncio.Event()

    async def backoff(_):
        entered_backoff.set()
        await resume.wait()

    class OldSocket:
        recv = AsyncMock(side_effect=OSError('temporary network loss'))
        close = AsyncMock()

    class NewSocket:
        send = AsyncMock()
        close = AsyncMock()

        async def recv(self):
            await asyncio.Future()

    socket = NewSocket()
    connect = AsyncMock(return_value=socket)
    monkeypatch.setattr(mod.websockets, 'connect', connect)
    class AsyncioProxy:
        sleep = staticmethod(backoff)

        def __getattr__(self, name):
            return getattr(asyncio, name)

    monkeypatch.setattr(mod, 'asyncio', AsyncioProxy())
    provider._ws = OldSocket()
    provider._ws_connected = True
    provider._ws_symbols = {'BTC/USD'}
    old_reader = provider._ws_task = asyncio.create_task(provider._ws_reader())
    await asyncio.wait_for(entered_backoff.wait(), 2)
    assert not await provider.connect_websocket(['ETH/USD'])
    connect.assert_not_called()
    resume.set()
    await asyncio.wait_for(old_reader, 2)
    connect.assert_awaited_once()
    assert set(json.loads(socket.send.await_args.args[0])['params']['symbol']) == {'BTC/USD', 'ETH/USD'}
    assert provider.ws_connected and provider.is_symbol_stale('BTC/USD')
    await provider.disconnect_websocket()


async def test_crypto_idempotent_retry_during_quote_outage(client, monkeypatch):
    from app.data.kraken_provider import kraken_client
    stamp = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(kraken_client, 'get_quote', AsyncMock(side_effect=[
        dict(bid=99, ask=100, timestamp=stamp), None,
    ]))
    order = dict(symbol='BTC/USD', side='buy', quantity='1', request_id='audit-outage')
    first = await client.post('/api/crypto/orders', json=order)
    retry = await client.post('/api/crypto/orders', json=order)
    assert first.status_code == retry.status_code == 200
    assert first.json()['id'] == retry.json()['id']
    assert len((await client.get('/api/crypto/trades')).json()['trades']) == 1
