"""Crypto transaction executor — isolated from equities.

Uses Kraken free public data (no API key needed).
All values in USD; fractional quantities supported.
Single serialised execution pipeline per portfolio.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.data.kraken_provider import KRAKEN_SYMBOLS, kraken_client, MAKER_FEE, TAKER_FEE
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition

logger = get_logger(__name__)

_ROUND = lambda v: round(v, 8)
_ROUND2 = lambda v: round(v, 2)

MAX_POSITIONS = 5
DEFAULT_POSITION_PCT = 10.0
STALE_THRESHOLD_S = 60


class CryptoTransactionError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class CryptoExecutor:
    """Atomic execution pipeline for crypto paper trading."""

    _locks: Dict[int, asyncio.Lock] = {}

    # ---- fee calculation ---------------------------------------------------
    @staticmethod
    def taker_fee(fill_value: float) -> float:
        """Kraken spot taker fee: 0.26 %.
        
        The bid/ask spread is implicit in the fill price —
        no separate spread cost is added to avoid double-counting.
        """
        return _ROUND2(fill_value * TAKER_FEE)

    # ---- execute -----------------------------------------------------------
    async def execute(
        self,
        db: AsyncSession,
        *,
        symbol: str,
        side: str,
        quantity: float,
        is_autonomous: bool = False,
    ) -> Dict[str, Any]:
        """Execute a crypto paper trade atomically."""
        if symbol not in KRAKEN_SYMBOLS:
            raise CryptoTransactionError(f"Unknown crypto symbol: {symbol}")

        pid = await self._resolve_portfolio_id(db)
        lock = self._get_lock(pid)
        async with lock:
            return await self._execute_locked(db, pid, symbol, side, quantity, is_autonomous)

    async def _execute_locked(
        self, db, pid: int, symbol: str, side: str, quantity: float, is_autonomous: bool,
    ) -> Dict[str, Any]:
        # ---- price (fetch fresh if stale) ----
        if kraken_client.is_stale(STALE_THRESHOLD_S):
            await kraken_client.get_quotes([symbol])
        q = await kraken_client.get_quote(symbol)
        if not q:
            raise CryptoTransactionError(f"No price for {symbol}")

        # ---- portfolio ----
        result = await db.execute(select(CryptoPortfolio).where(CryptoPortfolio.id == pid))
        pf = result.scalars().one_or_none()
        if not pf:
            raise CryptoTransactionError("Crypto portfolio not found", 500)

        # ---- existing positions ----
        result = await db.execute(select(CryptoPosition).where(CryptoPosition.portfolio_id == pid))
        all_positions: list = list(result.scalars().all())
        existing = next((p for p in all_positions if p.symbol == symbol), None)

        # ---- price ----
        q = await kraken_client.get_quote(symbol)
        if not q:
            raise CryptoTransactionError(f"No price for {symbol}")

        bid = q["bid"]
        ask = q["ask"]

        # ---- side-specific invariants ----
        if side == "buy":
            if existing is not None and existing.quantity > 0:
                raise CryptoTransactionError(f"Already holding {symbol}", status_code=409)
            if len([p for p in all_positions if p.quantity > 0]) >= MAX_POSITIONS:
                raise CryptoTransactionError(f"Max {MAX_POSITIONS} positions")
            fill_price = ask  # buy at ask (bid/ask spread implicit here)
        elif side == "sell":
            if not existing or existing.quantity <= 0:
                raise CryptoTransactionError(f"No {symbol} position to sell")
            sell_qty = min(quantity, existing.quantity)
            fill_price = bid  # sell at bid (bid/ask spread implicit here)
            quantity = sell_qty
        else:
            raise CryptoTransactionError(f"Unknown side: {side}")

        fill_value = _ROUND2(quantity * fill_price)
        txn_cost = _ROUND2(self.taker_fee(fill_value))

        # ---- cash check ----
        if side == "buy":
            total = _ROUND2(fill_value + txn_cost)
            if total > pf.cash_balance:
                raise CryptoTransactionError(
                    f"Insufficient USD: need ${total:.2f}, have ${pf.cash_balance:.2f}"
                )

        # ---- mutate ----
        if side == "buy":
            pf.cash_balance = _ROUND2(pf.cash_balance - fill_value - txn_cost)
            pf.total_entry_costs = _ROUND2(pf.total_entry_costs + txn_cost)

            if existing:
                old_qty = existing.quantity
                old_avg = existing.average_price
                existing.quantity = _ROUND(old_qty + quantity)
                existing.average_price = _ROUND((old_avg * old_qty + fill_price * quantity) / existing.quantity) if existing.quantity > 0 else fill_price
                existing.entry_transaction_cost = _ROUND2(existing.entry_transaction_cost + txn_cost)
            else:
                existing = CryptoPosition(
                    portfolio_id=pid,
                    symbol=symbol,
                    quantity=_ROUND(quantity),
                    average_price=fill_price,
                    entry_transaction_cost=txn_cost,
                    current_price=fill_price,
                    market_value=_ROUND2(quantity * fill_price),
                    unrealized_pnl=-txn_cost,
                    unrealized_pnl_percent=_ROUND2(-txn_cost / (quantity * fill_price) * 100) if quantity > 0 else 0.0,
                )
                db.add(existing)
                await db.flush()

        else:  # sell
            pf.cash_balance = _ROUND2(pf.cash_balance + fill_value - txn_cost)
            pf.total_exit_costs = _ROUND2(pf.total_exit_costs + txn_cost)
            pf.total_trades += 1

            # P&L
            cb = existing.cost_basis()
            remaining_ratio = quantity / existing.quantity if existing.quantity > 0 else 0
            allocated_cb = _ROUND2(cb * remaining_ratio)
            pnl = _ROUND2(fill_value - txn_cost - allocated_cb)
            pf.realized_pnl = _ROUND2(pf.realized_pnl + pnl)

            existing.quantity = _ROUND(existing.quantity - quantity)
            if existing.quantity <= 1e-8:
                await db.delete(existing)
            else:
                existing.entry_transaction_cost = _ROUND2(existing.entry_transaction_cost * (1 - remaining_ratio))
                existing.current_price = fill_price
                existing.market_value = _ROUND2(existing.quantity * fill_price)
                rc = existing.cost_basis()
                existing.unrealized_pnl = _ROUND2(existing.market_value - rc)
                existing.unrealized_pnl_percent = _ROUND2(existing.unrealized_pnl / rc * 100) if rc > 0 else 0.0

        pf.updated_at = datetime.now(timezone.utc)

        # Recompute aggregate unrealized
        result = await db.execute(select(CryptoPosition).where(CryptoPosition.portfolio_id == pid))
        remaining = list(result.scalars().all())
        total_unreal = _ROUND2(sum(
            _ROUND2(p.quantity * p.current_price) - p.cost_basis()
            for p in remaining
        ))
        pf.unrealized_pnl = total_unreal

        await db.commit()
        logger.info("CryptoTx: %s %s %.6f @ $%.2f fee=$%.2f", side, symbol, quantity, fill_price, txn_cost)
        return {"success": True, "message": "Trade executed", "symbol": symbol, "side": side, "quantity": quantity, "price": fill_price, "fee": txn_cost}

    # ---- helpers -----------------------------------------------------------
    @staticmethod
    def _get_lock(pid: int) -> asyncio.Lock:
        if pid not in CryptoExecutor._locks:
            CryptoExecutor._locks[pid] = asyncio.Lock()
        return CryptoExecutor._locks[pid]

    @staticmethod
    async def _resolve_portfolio_id(db: AsyncSession) -> int:
        result = await db.execute(select(CryptoPortfolio.id).where(CryptoPortfolio.is_active == True))
        pid = result.scalars().first()
        if pid is not None:
            return pid
        pf = CryptoPortfolio(initial_capital=1000.0, cash_balance=1000.0)
        db.add(pf)
        await db.flush()
        return pf.id


crypto_executor = CryptoExecutor()
