"""A rejected paper order must not abort the rest of a crypto scan."""

import importlib
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pandas as pd
import pytest
from sqlalchemy import func, select

from app.models.base import AsyncSessionLocal
from app.models.crypto_fill import CryptoFill
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition
from app.strategies.base import SignalType


@pytest.mark.asyncio
async def test_scan_continues_after_buy_and_sell_rollbacks(monkeypatch):
    trader_module = importlib.import_module('app.engine.crypto_auto_trader')
    scheduler = importlib.import_module('app.engine.scheduler').scheduler
    symbols = ['ETH/USD', 'BTC/USD', 'SOL/USD']
    monkeypatch.setattr(trader_module, 'CRYPTO_SCAN_SYMBOLS', symbols)
    monkeypatch.setattr(scheduler, 'crypto_autonomous_enabled', True)

    async with AsyncSessionLocal() as db:
        portfolio = CryptoPortfolio(initial_capital=1000, cash_balance=900)
        db.add(portfolio)
        await db.flush()
        db.add(CryptoPosition(portfolio_id=portfolio.id, symbol='SOL/USD',
                              quantity=1, average_price=100))
        await db.commit()

    quote = dict(bid=100, ask=101, last_price=100)

    async def execution_quote(symbol):
        if symbol == 'SOL/USD':
            # The quote went stale between screening and the sell attempt.
            return None
        return dict(quote, timestamp=datetime.now(timezone.utc).isoformat())

    async def signal(_df, _price, symbol):
        return dict(signal_type=SignalType.SELL if symbol == 'SOL/USD' else SignalType.BUY,
                    confidence=75, strategy_name='EMA')

    kraken = trader_module.kraken_client
    monkeypatch.setattr(kraken, 'get_quotes', AsyncMock(return_value={s: quote for s in symbols}))
    monkeypatch.setattr(kraken, 'get_quote', execution_quote)
    monkeypatch.setattr(kraken, 'get_historical', AsyncMock(return_value=pd.DataFrame({'close': [100] * 30})))
    monkeypatch.setattr(kraken, 'is_stale', lambda *_: False)
    monkeypatch.setattr(kraken, 'is_symbol_stale', lambda *_: False)
    monkeypatch.setattr(trader_module, 'crypto_ema_signal', signal)
    for name in ('crypto_rsi_signal', 'crypto_macd_signal', 'crypto_volume_signal'):
        monkeypatch.setattr(trader_module, name, AsyncMock(return_value={'confidence': 0}))
    for name in ('publish_scan', 'publish_signal', 'publish_execution'):
        monkeypatch.setattr(trader_module, name, Mock())

    trader = trader_module.CryptoAutoTrader()
    await trader._scan_cycle()

    calls = [call.args for call in trader_module.publish_execution.call_args_list]
    assert [(call[1], call[2], call[5]) for call in calls] == [
        ('ETH/USD', 'buy', False), ('BTC/USD', 'buy', False), ('SOL/USD', 'sell', False),
    ]
    assert all('expected edge' in call[6] for call in calls[:2])
    assert 'stale quote' in calls[2][6]
    assert trader.trades_placed == 0
    async with AsyncSessionLocal() as db:
        assert await db.scalar(select(CryptoPortfolio.cash_balance)) == 900
        assert list(await db.scalars(select(CryptoPosition.symbol))) == ['SOL/USD']
        assert await db.scalar(select(func.count()).select_from(CryptoFill)) == 0
