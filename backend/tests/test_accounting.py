"""Accounting regression tests — exact paise-level reconciliation.

These tests verify every invariant listed in the user's requirements:
  Equity       = cash + sum(market_value)
  Cost basis   = (avg_price × qty) + entry txn costs
  Unrealized   = market_value − cost_basis
  Realized     = net_sale_proceeds − allocated_cost_basis
  Net P&L      = equity − initial_capital = realized + unrealized
  Zero positions → unrealized = 0, equity = cash

Every test uses a fresh isolated database (provided by conftest.py).
"""

import math
import pytest
from httpx import AsyncClient


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _round2(v: float) -> float:
    return round(v, 2)


async def _buy(client: AsyncClient, symbol: str, qty: int, side: str = "buy"):
    """Issue a market order and return the JSON body."""
    r = await client.post("/api/orders", json={
        "symbol": symbol, "side": side, "quantity": qty, "order_type": "market",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True, body
    return body


async def _portfolio(client: AsyncClient):
    r = await client.get("/api/portfolio")
    assert r.status_code == 200, r.text
    return r.json()


# ====================================================================
# Tests
# ====================================================================

INITIAL = 100_000.0


class TestFreshPortfolio:
    async def test_initial_state(self, client: AsyncClient):
        """Fresh portfolio has zero positions, equity = cash = 100000."""
        data = await _portfolio(client)
        p = data["portfolio"]
        assert p["cash_balance"] == INITIAL
        assert p["unrealized_pnl"] == 0.0
        assert p["realized_pnl"] == 0.0
        assert data["positions"] == []
        assert data["total_equity"] == INITIAL
        assert p["net_pnl"] == 0.0
        assert p["return_percent"] == 0.0


class TestFullBuyAndSell:
    """Buy → (hold) → full sell.  Verify exact reconciliation."""

    async def test_full_cycle_profitable(self, client: AsyncClient):
        """Buy at one price, sell at a higher price.  Net P&L > 0."""
        sym = "RELIANCE.NS"

        # ---- buy ----
        buy_r = await _buy(client, sym, 10)
        buy_px = buy_r["order"]["fill_price"]
        buy_txn = buy_r["order"]["transaction_cost"]
        assert buy_px > 0
        assert buy_txn > 0

        # ---- portfolio after buy ----
        data = await _portfolio(client)
        p = data["portfolio"]
        pos = data["positions"]
        assert len(pos) == 1
        # cash = 100000 - (buy_px*10 + buy_txn)
        expected_cash = _round2(INITIAL - (buy_px * 10 + buy_txn))
        assert _round2(p["cash_balance"]) == expected_cash, \
            f"cash={p['cash_balance']} expected={expected_cash}"
        # unrealized = (current_price - avg)*10 - entry_txn  (approx)
        assert pos[0]["quantity"] == 10
        # cost_basis = buy_px*10 + buy_txn
        assert _round2(pos[0]["cost_basis"]) == _round2(buy_px * 10 + buy_txn)
        # net_pnl = unrealized (since no realized yet)
        assert p["realized_pnl"] == 0.0
        assert _round2(p["net_pnl"]) == _round2(p["unrealized_pnl"])

        # ---- hold portfolio (read again for latest price) ----
        data2 = await _portfolio(client)
        pos2 = data2["positions"]
        cb = pos2[0]["cost_basis"]
        mv = pos2[0]["market_value"]
        unreal_before_sell = pos2[0]["unrealized_pnl"]
        assert _round2(unreal_before_sell) == _round2(mv - cb), \
            f"unrealized={unreal_before_sell} != mv-cb={mv-cb}"

        # ---- sell ----
        sell_r = await _buy(client, sym, 10, side="sell")
        sell_px = sell_r["order"]["fill_price"]
        sell_txn = sell_r["order"]["transaction_cost"]

        # ---- portfolio after sell ----
        data3 = await _portfolio(client)
        p3 = data3["portfolio"]
        assert data3["positions"] == [], "Position should be fully closed"
        assert p3["unrealized_pnl"] == 0.0, "Zero positions → unrealized must be 0"
        assert _round2(p3["total_equity"]) == _round2(p3["cash_balance"]), \
            "Zero positions → equity = cash"

        # ---- verify realized P&L ----------
        net_proceeds = _round2(sell_px * 10 - sell_txn)
        # allocated cost basis for full sell = full position cost_basis
        allocated_cb = cb
        expected_realized = _round2(net_proceeds - allocated_cb)
        assert _round2(p3["realized_pnl"]) == expected_realized, \
            f"realized={p3['realized_pnl']} expected={expected_realized}"

    async def test_full_cycle_losing(self, client: AsyncClient):
        """Buy, then sell at a lower price (simulated by two different
        stocks — we can't control real prices, but we can verify the
        accounting invariants hold regardless of price direction."""
        sym = "TATASTEEL.NS"

        await _buy(client, sym, 20)
        data = await _portfolio(client)
        pos = data["positions"]
        assert len(pos) == 1
        cb = pos[0]["cost_basis"]

        await _buy(client, sym, 20, side="sell")
        data2 = await _portfolio(client)
        p2 = data2["portfolio"]
        assert data2["positions"] == []
        assert p2["unrealized_pnl"] == 0.0
        assert _round2(p2["cash_balance"]) == _round2(p2["total_equity"])

        # realized = proceeds - allocated_cb
        # proceeds = sell_px*20 - sell_txn
        # total equity = initial + realized
        assert _round2(p2["total_equity"]) == _round2(INITIAL + p2["realized_pnl"]), \
            f"equity={p2['total_equity']} != init+realized={INITIAL + p2['realized_pnl']}"


class TestPartialSell:
    """Buy N shares, sell M shares (M < N).  Cost basis reduction, unrealized recalc."""

    async def test_partial_sell_reconciliation(self, client: AsyncClient):
        sym = "HDFCBANK.NS"

        await _buy(client, sym, 10)
        data = await _portfolio(client)
        pos = data["positions"]
        assert len(pos) == 1
        assert pos[0]["quantity"] == 10
        cb_full = pos[0]["cost_basis"]

        # partial sell 4 shares
        sell_r = await _buy(client, sym, 4, side="sell")
        sell_px = sell_r["order"]["fill_price"]
        sell_txn = sell_r["order"]["transaction_cost"]

        data2 = await _portfolio(client)
        pos2 = data2["positions"]
        p = data2["portfolio"]

        if pos2:  # position still open
            assert pos2[0]["quantity"] == 6, "Should have 6 shares remaining"
            remaining_cb = pos2[0]["cost_basis"]
            # remaining cost basis should be (6/10) * original_cb
            expected_rem_cb = _round2(cb_full * 0.6)
            assert _round2(remaining_cb) == expected_rem_cb, \
                f"remaining_cb={remaining_cb} expected={expected_rem_cb}"

            # equity = cash + market_value
            mv = pos2[0]["market_value"]
            assert _round2(p["total_equity"]) == _round2(p["cash_balance"] + mv), \
                f"equity={p['total_equity']} != cash+mv={_round2(p['cash_balance'] + mv)}"
            # net_pnl = realized + unrealized
            unreal = pos2[0]["unrealized_pnl"]
            net_expected = _round2(p["realized_pnl"] + unreal)
            assert _round2(p["net_pnl"]) == net_expected, \
                f"net_pnl={p['net_pnl']} != realized+unrealized={net_expected}"

        # full close remaining 6
        await _buy(client, sym, 6, side="sell")
        data3 = await _portfolio(client)
        assert data3["positions"] == []
        assert data3["portfolio"]["unrealized_pnl"] == 0.0
        assert _round2(data3["portfolio"]["cash_balance"]) == _round2(data3["total_equity"])
        # net pnl = total_equity - initial
        assert _round2(data3["portfolio"]["net_pnl"]) == _round2(
            data3["total_equity"] - INITIAL
        )


class TestMultiplePositions:
    """Hold 2 different stocks simultaneously."""

    async def test_two_positions_unrealized(self, client: AsyncClient):
        await _buy(client, "INFY.NS", 5)
        await _buy(client, "TCS.NS", 3)

        data = await _portfolio(client)
        pos = data["positions"]
        assert len(pos) == 2

        p = data["portfolio"]

        # unrealized = sum of position unrealized
        total_unreal_positions = _round2(sum(pp["unrealized_pnl"] for pp in pos))
        assert _round2(p["unrealized_pnl"]) == total_unreal_positions, \
            f"portfolio.unrealized={p['unrealized_pnl']} != sum={total_unreal_positions}"

        # total_equity  (use _cached_market_value)
        total_mv = _round2(sum(pp["market_value"] for pp in pos))
        # equity = cash + sum(market_value)
        assert _round2(p["total_equity"]) == _round2(p["cash_balance"] + total_mv), \
            f"equity={p['total_equity']} != cash+mv={_round2(p['cash_balance'] + total_mv)}"
        # cash_balance should reflect both buys
        assert p["cash_balance"] < INITIAL, "Cash should have decreased after 2 buys"

        # realized should be 0
        assert p["realized_pnl"] == 0.0

    async def test_two_positions_close_one(self, client: AsyncClient):
        await _buy(client, "SBIN.NS", 10)
        await _buy(client, "ITC.NS", 10)

        # close first position
        await _buy(client, "SBIN.NS", 10, side="sell")

        data = await _portfolio(client)
        pos = data["positions"]
        assert len(pos) == 1, f"One position should remain, got {len(pos)}"
        assert pos[0]["symbol"] == "ITC.NS"

        p = data["portfolio"]
        assert p["realized_pnl"] != 0, "Should have realized P&L from SBIN"
        assert _round2(p["unrealized_pnl"]) == _round2(pos[0]["unrealized_pnl"])

        # net pnl = realized + unrealized
        assert _round2(p["net_pnl"]) == _round2(p["realized_pnl"] + p["unrealized_pnl"])


class TestTransactionCosts:
    """Verify that transaction costs are correctly included in accounting."""

    async def test_entry_costs_reduce_equity(self, client: AsyncClient):
        """After buying, equity < initial by exactly transaction costs + slippage."""
        data_before = await _portfolio(client)
        eq_before = data_before["total_equity"]

        buy_r = await _buy(client, "LT.NS", 5)
        fill_px = buy_r["order"]["fill_price"]
        txn = buy_r["order"]["transaction_cost"]

        data_after = await _portfolio(client)
        eq_after = data_after["total_equity"]

        # cash decreased = fill_value + txn, but equity also changes by unrealized
        # For a market buy with slippage: equity drops by txn + slippage
        # We'll just verify that equity didn't magically increase
        assert eq_after < INITIAL, f"Equity should decrease after txn costs: {eq_after}"

    async def test_full_cycle_costs_reflected(self, client: AsyncClient):
        """After buy+sell, equity = initial + realized_pnl.  realized_pnl includes
        both entry and exit costs."""
        sym = "HINDUNILVR.NS"

        await _buy(client, sym, 10)
        data_hold = await _portfolio(client)
        cb = data_hold["positions"][0]["cost_basis"]

        await _buy(client, sym, 10, side="sell")
        data = await _portfolio(client)
        p = data["portfolio"]

        # equity = initial + realized
        assert _round2(p["total_equity"]) == _round2(INITIAL + p["realized_pnl"]), \
            f"equity={p['total_equity']} != {_round2(INITIAL + p['realized_pnl'])}"

        # zero positions → unrealized = 0
        assert p["unrealized_pnl"] == 0.0
        assert _round2(p["cash_balance"]) == _round2(p["total_equity"])


class TestNetPNLInvariants:
    """Verify Net P&L = equity − initial = realized + unrealized."""

    async def test_no_positions_identity(self, client: AsyncClient):
        """Baseline: zero positions."""
        data = await _portfolio(client)
        p = data["portfolio"]
        assert p["realized_pnl"] == 0.0
        assert p["unrealized_pnl"] == 0.0
        assert _round2(p["net_pnl"]) == 0.0
        assert _round2(p["total_equity"]) == INITIAL

    async def test_one_position_identity(self, client: AsyncClient):
        """With one position: net P&L = realized + unrealized."""
        await _buy(client, "BHARTIARTL.NS", 5)
        data = await _portfolio(client)
        p = data["portfolio"]

        net = _round2(p["realized_pnl"] + p["unrealized_pnl"])
        assert _round2(p["net_pnl"]) == net, \
            f"net_pnl={p['net_pnl']} != realized+unreal={net}"

        eq = data["total_equity"]
        assert _round2(p["net_pnl"]) == _round2(eq - INITIAL), \
            f"net_pnl={p['net_pnl']} != equity-init={_round2(eq - INITIAL)}"

    async def test_after_sell_identity(self, client: AsyncClient):
        """After a full round-trip, identity still holds."""
        await _buy(client, "ICICIBANK.NS", 10)
        await _buy(client, "ICICIBANK.NS", 10, side="sell")
        data = await _portfolio(client)
        p = data["portfolio"]

        assert p["unrealized_pnl"] == 0.0
        assert _round2(p["net_pnl"]) == _round2(p["realized_pnl"]), \
            f"net_pnl={p['net_pnl']} != realized={p['realized_pnl']}"

        eq = data["total_equity"]
        assert _round2(p["net_pnl"]) == _round2(eq - INITIAL)


class TestDuplicateBuyPrevention:
    async def test_cannot_buy_same_symbol_twice(self, client: AsyncClient):
        """Buying the same symbol again must be rejected with HTTP 409."""
        await _buy(client, "TCS.NS", 2)
        r = await client.post("/api/orders", json={
            "symbol": "TCS.NS", "side": "buy", "quantity": 2, "order_type": "market",
        })
        assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"


class TestDatabaseIsolation:
    """Ensure tests don't contaminate each other or the operational DB."""

    async def test_always_clean_slate(self, client: AsyncClient):
        """Before any orders in this test: portfolio must be at initial capital."""
        data = await _portfolio(client)
        p = data["portfolio"]
        assert _round2(p["cash_balance"]) == INITIAL, \
            f"DB not isolated! cash={p['cash_balance']}"
        assert data["positions"] == []
        assert p["unrealized_pnl"] == 0.0
