"""Transactional order execution — single pipeline for manual & autonomous trading.

Guarantees:
  - SQLite BEGIN IMMEDIATE serializes portfolio reads and writes
  - Database-level UNIQUE(portfolio_id, symbol) on positions as safety net
  - Single database transaction per order (no intermediate commits)
  - Atomic rollback on any failure
  - Market-close and stale-data rejection in live mode
  - Position limits, cash checks, duplicate-prevention enforced within the txn
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import get_logger
from app.core.market_calendar import IST, market_status
from app.data import get_current_price_auto, get_data_mode, upstox_client
from app.engine.quote_safety import fresh
from app.engine.entry_protection import observe, persisted_rejection
from app.engine.execution import OrderExecutor, _round_paise
from app.models.nse_request import NSEOrderRequest
from app.models.order import Order, OrderSide, OrderStatus, OrderType
from app.models.portfolio import Portfolio
from app.models.position import Position, PositionSide
from app.models.trade import Trade

logger = get_logger(__name__)

MAX_POSITIONS = 5


# ---------------------------------------------------------------------------
# Custom error — caught by API layer and auto-trader
# ---------------------------------------------------------------------------
class TransactionExecutionError(Exception):
    """Raised when an order cannot be executed (validation / limits / auth)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


# ---------------------------------------------------------------------------
# Executor
# ---------------------------------------------------------------------------
class TransactionExecutor:
    """Single authoritative execution pipeline.

    Every order — manual via REST or autonomous via AutoTrader — flows
    through this same method.  All validation, accounting and state
    mutation happen inside one database transaction protected by an
    database writer reservation and a unique constraint.
    """

    def __init__(self) -> None:
        self._order_executor = OrderExecutor()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    async def execute(
        self,
        db: AsyncSession,
        *,
        symbol: str,
        side: str,
        quantity: int,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        strategy_name: Optional[str] = None,
        reasoning: Optional[str] = None,
        is_autonomous: bool = False,
        exit_guard=None,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute an order atomically.

        Returns a dict with ``success``, ``message``, ``order``, ``trade_id``.

        Raises ``TransactionExecutionError`` for hard validation failures
        (market closed, duplicate position, insufficient cash, etc.).
        The API layer converts this to ``HTTPException``; the auto-trader
        catches it and logs a warning.
        """
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise TransactionExecutionError('Expected a positive whole-share quantity')
        mode = get_data_mode()
        from math import isfinite
        if side not in ('buy', 'sell') or order_type not in ('market', 'limit'):
            raise TransactionExecutionError('Unsupported order side or type')
        if order_type == 'limit' and (limit_price is None or not isfinite(limit_price) or limit_price <= 0):
            raise TransactionExecutionError('Limit price must be positive and finite')
        if request_id is not None and not (1 <= len(request_id) <= 128 and request_id.isascii()
                                           and all(c.isalnum() or c in '-_.:' for c in request_id)):
            raise TransactionExecutionError('Invalid idempotency key')
        fingerprint = json.dumps([symbol, side, quantity, order_type,
                                  float(limit_price) if order_type == 'limit' else None, is_autonomous])
        if request_id is not None:
            # Fast replay does not depend on the calendar, price or provider being available.
            try:
                pid = await db.scalar(select(Portfolio.id).where(Portfolio.is_active.is_(True)))
                previous = await self._replay(db, pid, request_id, fingerprint)
            finally:
                await db.rollback()
            if previous is not None:
                return previous
        if mode == 'replay':
            raise TransactionExecutionError('Replay cannot execute orders in the operational portfolio')
        if is_autonomous and mode != 'live':
            raise TransactionExecutionError('Autonomous execution requires live mode')
        if mode == 'live':
            if not market_status().get('is_open'):
                raise TransactionExecutionError('Market is closed')
            quote = await upstox_client.get_quote(symbol) if upstox_client.auth_valid else None
            quote = quote or {}
            current_price = quote.get('last_price')
        else:
            quote = {}
            current_price = await get_current_price_auto(symbol)
        if current_price is None or not isfinite(float(current_price)) or float(current_price) <= 0:
            raise TransactionExecutionError('No valid price available')
        current_price = float(current_price)
        try:
            await db.execute(text('BEGIN IMMEDIATE'))
            portfolio_id = await self._resolve_portfolio_id(db)
            previous = await self._replay(db, portfolio_id, request_id, fingerprint)
            if previous is not None:
                await db.rollback()
                return previous
            if get_data_mode() != mode or (mode == 'live' and (
                not market_status().get('is_open') or not upstox_client.auth_valid or
                not fresh(quote.get('exchange_timestamp'), settings.STALE_DATA_SECONDS) or
                (is_autonomous and exit_guard is None and not self._autonomy_enabled())
            )):
                raise TransactionExecutionError('Market unavailable or symbol quote is stale')
            return await self._execute_locked(
                db, portfolio_id, symbol, side, quantity, order_type, limit_price,
                strategy_name, reasoning, is_autonomous, current_price, exit_guard, request_id, fingerprint, mode, quote,
            )
        except BaseException:
            await db.rollback()
            raise

    # ------------------------------------------------------------------
    # Locked execution (the "serialisable" region)
    # ------------------------------------------------------------------
    async def _execute_locked(
        self,
        db: AsyncSession,
        portfolio_id: int,
        symbol: str,
        side: str,
        quantity: int,
        order_type: str,
        limit_price: Optional[float],
        strategy_name: Optional[str],
        reasoning: Optional[str],
        is_autonomous: bool,
        current_price: float,
        exit_guard,
        request_id, fingerprint, mode, quote,
    ) -> Dict[str, Any]:

        # ---- 1. Read portfolio + positions (within lock) ----
        result = await db.execute(
            select(Portfolio).where(Portfolio.id == portfolio_id)
        )
        portfolio = result.scalars().one_or_none()
        if portfolio is None:
            raise TransactionExecutionError("Portfolio not found", 500)

        result = await db.execute(
            select(Position).where(Position.portfolio_id == portfolio_id)
        )
        all_positions: list[Position] = list(result.scalars().all())

        existing = next((p for p in all_positions if p.symbol == symbol), None)
        position_count = len(all_positions)

        # ---- 3. Side-specific invariants ----
        if side == "buy":
            if mode == 'live':
                reason = await observe(db, 'nse', portfolio, all_positions, quote_symbol=symbol,
                                       quote_price=current_price, quote_stamp=quote.get('exchange_timestamp'))
                if reason:
                    await db.commit()  # Only the observation, never a rejected order.
                    raise TransactionExecutionError(reason, 409)
            else:
                reason = await persisted_rejection(db, 'nse', portfolio_id)
                if reason:
                    raise TransactionExecutionError(reason, 409)
            if existing is not None and existing.quantity > 0:
                raise TransactionExecutionError(
                    f"Already holding {existing.quantity:.0f} shares of {symbol} — close first",
                    status_code=409,
                )
            if position_count >= MAX_POSITIONS:
                raise TransactionExecutionError(
                    f"Max {MAX_POSITIONS} positions reached"
                )
        elif side == "sell":
            if existing is None or existing.quantity <= 0:
                raise TransactionExecutionError(
                    f"No position to sell for {symbol}"
                )
            if quantity > existing.quantity:
                raise TransactionExecutionError(
                    f"Cannot sell {quantity} shares — only "
                    f"{existing.quantity:.0f} held"
                )
        else:
            raise TransactionExecutionError(f"Unknown side: {side}")

        if exit_guard is not None and (side != 'sell' or not exit_guard(existing, current_price)):
            raise TransactionExecutionError('Risk exit no longer applicable', 409)

        # ---- 6. Create order (flush to get id, NOT commit) ----
        order = Order(
            portfolio_id=portfolio_id,
            symbol=symbol,
            order_type=OrderType(order_type),
            side=OrderSide(side),
            quantity=quantity,
            limit_price=limit_price,
            status=OrderStatus.PENDING,
            strategy_name=strategy_name,
            reasoning=reasoning,
        )
        db.add(order)
        await db.flush()

        # ---- 7. Simulate fill ----
        charge_dp = True
        if side == 'sell' and mode == 'live':
            local_day = datetime.now(IST).date()
            day_start = IST.localize(datetime.combine(local_day, time.min)).astimezone(timezone.utc).replace(tzinfo=None)
            earlier_sale = await db.scalar(select(Trade.id).where(
                Trade.portfolio_id == portfolio_id, Trade.symbol == symbol, Trade.side == 'sell',
                Trade.filled_at >= day_start, Trade.filled_at < day_start + timedelta(days=1),
            ).limit(1))
            charge_dp = earlier_sale is None
        success, trade, message = await self._order_executor.execute_order(
            order, current_price, portfolio, existing_position=existing,
            charge_dp=mode == 'live' and charge_dp,
        )

        if not success or trade is None:
            summary = self._order_summary(order)
            summary['id'] = None  # The rejected order is not persisted.
            summary['status'] = OrderStatus.REJECTED.value
            await db.rollback()
            return {
                "success": False,
                "message": message,
                "order": summary,
                "trade_id": None,
            }

        # ---- 8. Mutate position / trade ----
        db.add(trade)

        if side == "buy":
            fill_price = trade.fill_price
            txn_cost = trade.transaction_cost

            if existing is not None:
                # weight-average accumulation (safety path —
                # duplicate check above normally prevents this)
                old_qty = existing.quantity
                old_avg = existing.average_price
                existing.quantity += trade.quantity
                existing.average_price = _round_paise(
                    (old_avg * old_qty + fill_price * trade.quantity)
                    / existing.quantity
                )
                existing.entry_transaction_cost = _round_paise(
                    existing.entry_transaction_cost + txn_cost
                )
            else:
                existing = Position(
                    portfolio_id=portfolio_id,
                    symbol=symbol,
                    side=PositionSide.LONG,
                    quantity=trade.quantity,
                    average_price=fill_price,
                    entry_transaction_cost=txn_cost,
                    current_price=current_price,
                    market_value=0.0,
                    unrealized_pnl=0.0,
                    unrealized_pnl_percent=0.0,
                )
                db.add(existing)
                # flush to trigger UNIQUE constraint check early
                await db.flush()

            # compute unrealized
            existing.current_price = current_price
            existing.market_value = _round_paise(existing.quantity * current_price)
            cb = existing.cost_basis()
            existing.unrealized_pnl = _round_paise(existing.market_value - cb)
            existing.unrealized_pnl_percent = (
                _round_paise((existing.unrealized_pnl / cb) * 100.0)
                if cb > 0
                else 0.0
            )

        else:  # sell
            sell_qty = min(trade.quantity, existing.quantity)  # type: ignore[union-attr]
            existing.quantity -= sell_qty                                              # type: ignore[union-attr]

            if existing.quantity <= 0:                                                 # type: ignore[union-attr]
                await db.delete(existing)
            else:
                # scale remaining entry cost proportionally
                remaining_ratio = existing.quantity / (existing.quantity + sell_qty)   # type: ignore[union-attr]
                existing.entry_transaction_cost = _round_paise(                        # type: ignore[union-attr]
                    existing.entry_transaction_cost * remaining_ratio                  # type: ignore[union-attr]
                )
                existing.current_price = current_price                                 # type: ignore[union-attr]
                existing.market_value = _round_paise(                                  # type: ignore[union-attr]
                    existing.quantity * current_price
                )
                cb = existing.cost_basis()                                             # type: ignore[union-attr]
                existing.unrealized_pnl = _round_paise(                                # type: ignore[union-attr]
                    existing.market_value - cb
                )
                existing.unrealized_pnl_percent = (
                    _round_paise((existing.unrealized_pnl / cb) * 100.0)               # type: ignore[union-attr]
                    if cb > 0
                    else 0.0
                )

        # ---- 9. Aggregate portfolio-level unrealized ----
        result = await db.execute(
            select(Position).where(Position.portfolio_id == portfolio_id)
        )
        remaining = list(result.scalars().all())
        total_unreal = _round_paise(
            sum(
                _round_paise(p.quantity * p.current_price) - p.cost_basis()
                for p in remaining
            )
        )
        portfolio.unrealized_pnl = total_unreal
        portfolio.updated_at = datetime.now(timezone.utc)

        # Materialize the response before commit; no post-commit database I/O.
        await db.flush()
        summary = self._order_summary(order)
        trade_id = trade.id
        payload = {"success": True, "message": "Order executed", "order": summary, "trade_id": trade_id}
        if request_id is not None:
            db.add(NSEOrderRequest(portfolio_id=portfolio_id, request_id=request_id,
                                   fingerprint=fingerprint, response=payload))
        await db.commit()

        logger.info(
            "TxExecutor: %s %s %.0f @ ₹%.2f  txn=₹%.2f  %s",
            side, symbol, quantity,
            order.average_fill_price or 0,
            order.transaction_cost or 0,
            f"P&L=₹{trade.pnl:.2f}" if trade.pnl is not None else "",
        )

        return payload

    @staticmethod
    async def _replay(db, portfolio_id, request_id, fingerprint):
        if portfolio_id is None or request_id is None:
            return None
        row = await db.get(NSEOrderRequest, (portfolio_id, request_id))
        if row is None:
            return None
        if row.fingerprint != fingerprint:
            raise TransactionExecutionError('Idempotency key already used for a different order', 409)
        return row.response

    @staticmethod
    def _autonomy_enabled() -> bool:
        from app.engine.scheduler import scheduler
        return scheduler.autonomous_enabled

    @staticmethod
    async def _resolve_portfolio_id(db: AsyncSession) -> int:
        result = await db.execute(
            select(Portfolio.id).where(Portfolio.is_active == True)
        )
        pid = result.scalars().first()
        if pid is not None:
            return pid

        # auto-create
        portfolio = Portfolio(
            initial_capital=settings.VIRTUAL_CAPITAL,
            current_capital=settings.VIRTUAL_CAPITAL,
            cash_balance=settings.VIRTUAL_CAPITAL,
        )
        db.add(portfolio)
        await db.flush()
        return portfolio.id

    @staticmethod
    def _order_summary(order: Order) -> Dict[str, Any]:
        return {
            "id": order.id,
            "symbol": order.symbol,
            "side": order.side.value,
            "quantity": order.quantity,
            "status": order.status.value,
            "fill_price": order.average_fill_price,
            "transaction_cost": order.transaction_cost,
        }


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
transaction_executor = TransactionExecutor()
