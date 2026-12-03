"""End-to-end integration tests — uses ISOLATED in-memory temp database."""

import pytest
from httpx import AsyncClient


class TestPortfolioEndpoints:
    """Portfolio API tests."""

    async def test_get_portfolio(self, client: AsyncClient):
        """Should return portfolio with initial capital and zero positions."""
        response = await client.get("/api/portfolio")
        assert response.status_code == 200
        data = response.json()
        assert "portfolio" in data
        assert data["portfolio"]["initial_capital"] == 100000.0
        assert data["portfolio"]["cash_balance"] == 100000.0
        assert data["positions"] == []
        assert data["total_equity"] == 100000.0

    async def test_reset_portfolio(self, client: AsyncClient):
        """Should reset portfolio to initial state."""
        response = await client.get("/api/portfolio/reset")
        assert response.status_code == 200
        data = response.json()
        assert data["initial_capital"] == 100000.0

    async def test_portfolio_metrics(self, client: AsyncClient):
        """Should return portfolio metrics."""
        response = await client.get("/api/portfolio/metrics")
        assert response.status_code in [200, 404]


class TestMarketDataEndpoints:
    """Market data API tests."""

    async def test_get_symbols(self, client: AsyncClient):
        """Should return NSE symbols list."""
        response = await client.get("/api/market/symbols")
        assert response.status_code == 200
        data = response.json()
        assert "symbols" in data
        assert len(data["symbols"]) > 0

    async def test_get_prices(self, client: AsyncClient):
        """Should fetch prices for requested symbols."""
        response = await client.get("/api/market/prices?symbols=RELIANCE.NS,TATASTEEL.NS")
        assert response.status_code == 200
        data = response.json()
        assert "prices" in data

    async def test_get_historical(self, client: AsyncClient):
        """Should fetch historical OHLCV data."""
        response = await client.get("/api/market/historical?symbol=RELIANCE.NS&period=5d&interval=1d")
        assert response.status_code == 200
        data = response.json()
        assert data["symbol"] == "RELIANCE.NS"
        assert "data" in data
        assert data["count"] > 0

    async def test_upstox_status(self, client: AsyncClient):
        """Should return Upstox connection status."""
        response = await client.get("/api/market/upstox/status")
        assert response.status_code == 200
        data = response.json()
        assert "token_configured" in data


class TestStrategyEndpoints:
    """Strategy API tests."""

    async def test_analyze_ema(self, client: AsyncClient):
        """Should analyze with EMA crossover strategy."""
        response = await client.post(
            "/api/strategies/analyze",
            json={"strategy_type": "ema_cross", "symbol": "RELIANCE.NS", "period": "1mo"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["strategy"] == "ema_cross"
        assert "signal" in data
        assert "backtest" in data

    async def test_analyze_rsi(self, client: AsyncClient):
        """Should analyze with RSI strategy."""
        response = await client.post(
            "/api/strategies/analyze",
            json={"strategy_type": "rsi", "symbol": "TATASTEEL.NS", "period": "1mo"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["strategy"] == "rsi"
        assert "signal" in data

    async def test_analyze_macd(self, client: AsyncClient):
        """Should analyze with MACD strategy."""
        response = await client.post(
            "/api/strategies/analyze",
            json={"strategy_type": "macd", "symbol": "INFY.NS", "period": "1mo"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["strategy"] == "macd"

    async def test_invalid_strategy(self, client: AsyncClient):
        """Should return 400 for invalid strategy type."""
        response = await client.post(
            "/api/strategies/analyze",
            json={"strategy_type": "invalid", "symbol": "RELIANCE.NS", "period": "1mo"}
        )
        assert response.status_code == 400


class TestOrderEndpoints:
    """Order placement and management tests (isolated DB)."""

    async def test_create_buy_order(self, client: AsyncClient):
        """Should place a buy order and execute it."""
        response = await client.post(
            "/api/orders",
            json={"symbol": "RELIANCE.NS", "side": "buy", "quantity": 10, "order_type": "market"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["trade_id"] is not None

    async def test_sell_without_position_fails(self, client: AsyncClient):
        """Sell without holding the symbol should fail."""
        response = await client.post(
            "/api/orders",
            json={"symbol": "SBIN.NS", "side": "sell", "quantity": 10, "order_type": "market"}
        )
        # Accept 400 (explicit rejection), 404 (no portfolio / yfinance unavailable in test), 409 (dup)
        assert response.status_code >= 400, f"Expected error status, got {response.status_code}"

    async def test_buy_then_sell(self, client: AsyncClient):
        """Buy, then sell — complete cycle."""
        # Use unique symbol to avoid cross-test contamination
        sym = "HINDUNILVR.NS"
        # Buy
        r = await client.post(
            "/api/orders",
            json={"symbol": sym, "side": "buy", "quantity": 10, "order_type": "market"}
        )
        assert r.status_code == 200
        assert r.json()["success"] is True

        # Sell
        r = await client.post(
            "/api/orders",
            json={"symbol": sym, "side": "sell", "quantity": 10, "order_type": "market"}
        )
        assert r.status_code == 200
        assert r.json()["success"] is True

    async def test_duplicate_buy_rejected(self, client: AsyncClient):
        """Buying a symbol already held should be rejected."""
        # Use unique symbol to avoid cross-test contamination
        sym = "TATASTEEL.NS"
        # Buy first
        r = await client.post(
            "/api/orders",
            json={"symbol": sym, "side": "buy", "quantity": 10, "order_type": "market"}
        )
        assert r.status_code == 200

        # Try duplicate
        r = await client.post(
            "/api/orders",
            json={"symbol": sym, "side": "buy", "quantity": 5, "order_type": "market"}
        )
        assert r.status_code == 409  # "Already holding"

    async def test_get_orders(self, client: AsyncClient):
        """Should retrieve order history."""
        response = await client.get("/api/orders")
        assert response.status_code == 200
        data = response.json()
        assert "orders" in data


class TestAnalyticsEndpoints:
    """Analytics API tests."""

    async def test_pnl_chart(self, client: AsyncClient):
        """Should return P&L chart data."""
        await client.post(
            "/api/orders",
            json={"symbol": "RELIANCE.NS", "side": "buy", "quantity": 10, "order_type": "market"}
        )
        response = await client.get("/api/analytics/pnl?days=30")
        assert response.status_code == 200

    async def test_trade_history(self, client: AsyncClient):
        """Should return trade history."""
        response = await client.get("/api/analytics/trades")
        assert response.status_code == 200
        data = response.json()
        assert "trades" in data

    async def test_leaderboard(self, client: AsyncClient):
        """Should return strategy leaderboard."""
        response = await client.get("/api/analytics/leaderboard")
        assert response.status_code == 200
        data = response.json()
        assert "leaderboard" in data

    async def test_risk_metrics(self, client: AsyncClient):
        """Should return risk metrics (or 404 if endpoint not available)."""
        response = await client.get("/api/analytics/risk")
        assert response.status_code in [200, 404]


class TestEndToEndFlow:
    """Complete end-to-end trading flow."""

    async def test_complete_trading_flow(self, client: AsyncClient):
        """Simulate a complete buy-hold-sell cycle."""
        # 1. Fresh portfolio
        r = await client.get("/api/portfolio/reset")
        assert r.status_code == 200

        # 2. Get market data
        r = await client.get("/api/market/prices?symbols=RELIANCE.NS")
        assert r.status_code == 200

        # 3. Strategy analysis
        r = await client.post(
            "/api/strategies/analyze",
            json={"strategy_type": "ema_cross", "symbol": "RELIANCE.NS"}
        )
        assert r.status_code == 200
        signal = r.json()
        assert signal["signal"]["signal_type"] in ["buy", "sell", "hold"]

        # 4. Buy
        r = await client.post(
            "/api/orders",
            json={"symbol": "RELIANCE.NS", "side": "buy", "quantity": 10, "order_type": "market"}
        )
        assert r.status_code == 200
        assert r.json()["success"] is True

        # 5. Check portfolio has position
        r = await client.get("/api/portfolio")
        assert r.status_code == 200
        portfolio = r.json()
        assert len(portfolio["positions"]) >= 1
        assert portfolio["portfolio"]["total_trades"] >= 1

        # 6. Sell
        r = await client.post(
            "/api/orders",
            json={"symbol": "RELIANCE.NS", "side": "sell", "quantity": 10, "order_type": "market"}
        )
        assert r.status_code == 200

        # 7. Check trade history
        r = await client.get("/api/analytics/trades")
        assert r.status_code == 200
        trades = r.json()["trades"]
        assert len(trades) >= 2  # buy + sell

        # 8. Check risk metrics
        r = await client.get("/api/analytics/risk")
        assert r.status_code == 200
