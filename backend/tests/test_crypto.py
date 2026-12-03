"""Crypto paper-trading regression tests — isolated databases only.

Covers:
  - Fresh portfolio state ($1,000 initial capital)
  - Full buy-sell cycle with fee reconciliation
  - Partial sell accounting
  - Duplicate-buy prevention
  - Crypto-specific strategies (EMA, RSI, MACD, Volume)
  - WebSocket status reporting
  - Auto-trader status endpoint
"""

import pytest
from httpx import AsyncClient


async def _crypto_buy(client: AsyncClient, symbol: str, qty: float, side: str = "buy"):
    r = await client.post("/api/crypto/orders", json={
        "symbol": symbol, "side": side, "quantity": qty,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True, body
    return body


async def _crypto_portfolio(client: AsyncClient):
    r = await client.get("/api/crypto/portfolio")
    assert r.status_code == 200, r.text
    return r.json()


INITIAL_USD = 1000.0


class TestCryptoPortfolio:
    async def test_fresh_portfolio(self, client: AsyncClient):
        data = await _crypto_portfolio(client)
        p = data["portfolio"]
        assert p["initial_capital"] == INITIAL_USD
        assert p["cash_balance"] == INITIAL_USD
        assert p["realized_pnl"] == 0.0
        assert p["unrealized_pnl"] == 0.0
        assert data["positions"] == []

    async def test_buy_creates_position(self, client: AsyncClient):
        """Buy 0.01 BTC — position must appear with cost basis."""
        r = await _crypto_buy(client, "BTC/USD", 0.01)
        assert r["symbol"] == "BTC/USD"
        assert r["fee"] > 0, "Taker fee must be non-zero"

        data = await _crypto_portfolio(client)
        pos = data["positions"]
        assert len(pos) == 1
        assert pos[0]["symbol"] == "BTC/USD"
        assert pos[0]["cost_basis"] > 0
        assert pos[0]["entry_transaction_cost"] > 0
        # Cash decreased by fill_value + fee
        assert data["portfolio"]["cash_balance"] < INITIAL_USD

    async def test_full_cycle_reconciliation(self, client: AsyncClient):
        """Buy → sell the same amount → verify accounting invariants."""
        await _crypto_buy(client, "ETH/USD", 0.05)

        data1 = await _crypto_portfolio(client)
        pos1 = data1["positions"]
        assert len(pos1) == 1
        cb = pos1[0]["cost_basis"]
        mv = pos1[0]["market_value"]
        unreal_before = pos1[0]["unrealized_pnl"]
        assert pytest.approx(unreal_before, rel=0.01) == mv - cb

        await _crypto_buy(client, "ETH/USD", 0.05, side="sell")

        data2 = await _crypto_portfolio(client)
        assert data2["positions"] == []
        assert data2["portfolio"]["unrealized_pnl"] == 0.0
        # equity = cash
        assert pytest.approx(data2["portfolio"]["total_equity"], rel=0.01) == data2["portfolio"]["cash_balance"]
        # net P&L = realized
        assert pytest.approx(data2["portfolio"]["net_pnl"], rel=0.01) == data2["portfolio"]["realized_pnl"]

    async def test_duplicate_buy_rejected(self, client: AsyncClient):
        await _crypto_buy(client, "SOL/USD", 0.5)
        r = await client.post("/api/crypto/orders", json={
            "symbol": "SOL/USD", "side": "buy", "quantity": 0.2,
        })
        assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"

    async def test_partial_sell(self, client: AsyncClient):
        """Buy 0.5 SOL, sell 0.2 — verify remaining position and P&L."""
        await _crypto_buy(client, "SOL/USD", 0.5)
        await _crypto_buy(client, "SOL/USD", 0.2, side="sell")

        data = await _crypto_portfolio(client)
        pos = data["positions"]
        if pos:
            assert pos[0]["quantity"] == pytest.approx(0.3, rel=0.01)
            assert pos[0]["cost_basis"] > 0
        p = data["portfolio"]
        assert p["realized_pnl"] != 0, "Should have realized P&L from partial sell"


class TestCryptoStrategies:
    async def test_prices_endpoint(self, client: AsyncClient):
        r = await client.get("/api/crypto/prices")
        assert r.status_code == 200
        data = r.json()
        assert "quotes" in data
        assert "source" in data

    async def test_historical_endpoint(self, client: AsyncClient):
        r = await client.get("/api/crypto/historical?symbol=BTC/USD&days=3&interval=60")
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "ok"
        assert len(data["candles"]) > 0

    async def test_ws_status(self, client: AsyncClient):
        r = await client.get("/api/crypto/ws/status")
        assert r.status_code == 200
        data = r.json()
        assert "ws_connected" in data
        assert "message_count" in data

    async def test_auto_trader_status(self, client: AsyncClient):
        r = await client.get("/api/crypto/auto-trader/status")
        assert r.status_code == 200
        data = r.json()
        assert "running" in data
        assert data["running"] is False  # disabled by default


class TestCryptoNetPNLInvariants:
    async def test_net_pnl_identity_after_cycle(self, client: AsyncClient):
        """net_pnl = realized + unrealized; equity = initial + net_pnl."""
        await _crypto_buy(client, "DOGE/USD", 100)
        data1 = await _crypto_portfolio(client)
        p1 = data1["portfolio"]
        # with one open position: net_pnl = realized + unrealized
        assert pytest.approx(p1["net_pnl"], rel=0.01) == p1["realized_pnl"] + p1["unrealized_pnl"]
        # equity = cash + market_value
        mv = data1["positions"][0]["market_value"]
        assert pytest.approx(p1["total_equity"], rel=0.01) == p1["cash_balance"] + mv

        await _crypto_buy(client, "DOGE/USD", 100, side="sell")
        data2 = await _crypto_portfolio(client)
        p2 = data2["portfolio"]
        assert data2["positions"] == []
        assert p2["unrealized_pnl"] == 0.0
        assert pytest.approx(p2["cash_balance"], rel=0.01) == p2["total_equity"]
        assert pytest.approx(p2["net_pnl"], rel=0.01) == p2["realized_pnl"]
        # equity = initial + net_pnl
        assert pytest.approx(p2["total_equity"], rel=0.01) == INITIAL_USD + p2["net_pnl"]


class TestCryptoDatabaseIsolation:
    async def test_clean_slate(self, client: AsyncClient):
        """Every test starts with a fresh $1,000 portfolio."""
        data = await _crypto_portfolio(client)
        p = data["portfolio"]
        assert p["cash_balance"] == INITIAL_USD
        assert data["positions"] == []
        assert p["unrealized_pnl"] == 0.0


@pytest.fixture
def crypto_quote(monkeypatch):
    from datetime import datetime, timezone
    from app.data.kraken_provider import kraken_client
    prices = dict(bid=99, ask=100)
    async def quote(symbol):
        return dict(prices, timestamp=datetime.now(timezone.utc).isoformat(), source='kraken_rest')
    monkeypatch.setattr(kraken_client, 'get_quote', quote)
    async def quotes(symbols):
        return {symbol: await quote(symbol) for symbol in symbols}
    monkeypatch.setattr(kraken_client, 'get_quotes', quotes)
    return prices


async def test_crypto_ledger_atomic_and_exact(client, crypto_quote):
    import asyncio
    order = dict(symbol='BTC/USD', side='buy', quantity='1.00000000')
    a, b = await asyncio.gather(*(client.post('/api/crypto/orders', json=dict(order, request_id=key)) for key in ('a', 'b')))
    assert sorted((a.status_code, b.status_code)) == [200, 409]
    fill = next(r.json() for r in (a, b) if r.status_code == 200)
    assert fill['fee'] == 0.40
    repeat = await client.post('/api/crypto/orders', json=dict(order, request_id='a' if a.status_code == 200 else 'b'))
    assert repeat.json()['id'] == fill['id']
    mark = (await _crypto_portfolio(client))['portfolio']
    assert (mark['cash_balance'], mark['total_equity'], mark['unrealized_pnl']) == (899.6, 998.6, -1.4)
    for qty in ('0.30', '0.70'):
        r = await client.post('/api/crypto/orders', json=dict(order, side='sell', quantity=qty))
        assert r.status_code == 200, r.text
    mark = (await _crypto_portfolio(client))['portfolio']
    assert mark['cash_balance'] == mark['total_equity'] == 998.2
    assert mark['net_pnl'] == mark['realized_pnl'] == -1.8
    assert mark['unrealized_pnl'] == mark['reconciliation_difference'] == 0
    trades = (await client.get('/api/crypto/trades')).json()
    assert [t['side'] for t in trades['trades']] == ['sell', 'sell', 'buy']


async def test_unvalidated_autonomous_entry_is_rejected(crypto_quote, monkeypatch):
    from app.engine.scheduler import scheduler
    monkeypatch.setattr(scheduler, 'crypto_autonomous_enabled', True)
    from app.engine.crypto_executor import crypto_executor, CryptoTransactionError
    from app.models.base import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        for edge in (None, 0.005):
            with pytest.raises(CryptoTransactionError, match='round-trip fees'):
                await crypto_executor.execute(db, symbol='BTC/USD', side='buy', quantity=1,
                                              is_autonomous=True, expected_return=edge)
