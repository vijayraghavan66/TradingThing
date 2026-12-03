"""Order execution engine — handles simulated order filling.

Accounting invariants (enforced here and in orders.py):
  Equity        = cash_balance + sum(market_value of open positions)
  Cost basis    = (avg_price × qty) + recorded entry transaction costs
  Unrealized    = market_value − cost_basis
  Realized P&L  = net sale proceeds − allocated cost_basis
  Net P&L       = equity − initial_capital = realized + unrealized
  Zero positions → unrealized = 0, equity = cash
"""

from datetime import datetime
from typing import Optional, Tuple
import random
from app.models.order import Order, OrderStatus, OrderType, OrderSide
from app.models.trade import Trade
from app.models.portfolio import Portfolio
from app.models.position import Position, PositionSide
from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def _round_paise(value: float) -> float:
    """Round to the nearest paise (2 decimal places)."""
    return round(value, 2)


class OrderExecutor:
    """Simulates order execution with realistic fills and costs."""

    def __init__(self):
        self.slippage_percent = 0.05  # Default 0.05 % slippage
        self.min_tick_size = 0.05

    # ------------------------------------------------------------------
    # Transaction costs
    # ------------------------------------------------------------------
    def calculate_transaction_costs(self, fill_value: float) -> float:
        """Calculate total transaction costs for a trade (including spread)."""
        # Brokerage: max ₹50 per trade
        brokerage = min(fill_value * (settings.BRKERAGE_PERCENT / 100.0), 50.0)
        # STT (buy-side: 0.1 % on equity delivery; sell-side: 0.1 %)
        stt = fill_value * settings.SECV_TAX
        # Stamp duty (buy-side only; 0.015 % on equity delivery)
        stamp_duty = fill_value * settings.STAMP_DUTY
        # GST (18 % on brokerage)
        gst = brokerage * (settings.GST_PERCENT / 100.0)
        # Exchange charges
        exchange_charges = fill_value * settings.EXCHANGE_CHGS
        # SEBI turnover fee
        sebi_fee = fill_value * settings.SLTP_CHGS

        total = brokerage + stt + stamp_duty + gst + exchange_charges + sebi_fee
        return _round_paise(total)

    # ------------------------------------------------------------------
    # Slippage
    # ------------------------------------------------------------------
    def calculate_slippage(self, order: Order, current_price: float) -> float:
        """Calculate per-share slippage amount."""
        if order.order_type == OrderType.MARKET:
            base = current_price * (self.slippage_percent / 100.0)
            return _round_paise(base * random.uniform(0.5, 1.5))
        elif order.order_type == OrderType.LIMIT:
            if (order.side == OrderSide.BUY and (order.limit_price or 0) >= current_price) or \
               (order.side == OrderSide.SELL and (order.limit_price or 0) <= current_price):
                return 0.0
            return _round_paise(current_price * (self.slippage_percent / 200.0))
        return _round_paise(current_price * (self.slippage_percent / 100.0))

    # ------------------------------------------------------------------
    # Fill simulation
    # ------------------------------------------------------------------
    def simulate_fill(self, order: Order, current_price: float) -> Tuple[bool, float, float]:
        """Returns (filled, fill_price, per_share_slippage)."""
        slippage_ps = self.calculate_slippage(order, current_price)

        if order.order_type == OrderType.MARKET:
            fill = (current_price + slippage_ps) if order.side == OrderSide.BUY else (current_price - slippage_ps)
        elif order.order_type == OrderType.LIMIT:
            lp = order.limit_price or 0
            if (order.side == OrderSide.BUY and lp < current_price) or \
               (order.side == OrderSide.SELL and lp > current_price):
                return False, 0.0, 0.0
            fill = lp
        elif order.order_type in (OrderType.STOP_LOSS, OrderType.STOP_LOSS_LIMIT):
            sp = order.stop_price or 0
            if order.side == OrderSide.SELL and current_price <= sp:
                fill = current_price - slippage_ps
            elif order.side == OrderSide.BUY and current_price >= sp:
                fill = current_price + slippage_ps
            else:
                return False, 0.0, 0.0
        else:
            fill = current_price

        fill = _round_paise(round(fill / self.min_tick_size) * self.min_tick_size)
        return True, fill, slippage_ps

    # ------------------------------------------------------------------
    # Core execution
    # ------------------------------------------------------------------
    async def execute_order(
        self,
        order: Order,
        current_price: float,
        portfolio: Portfolio,
        existing_position: Optional[Position] = None,
    ) -> Tuple[bool, Optional[Trade], str]:
        """Execute a single order.  Returns (success, trade_or_None, message)."""
        if order.is_complete():
            return False, None, "Order already complete"

        if not await self._check_risk_limits(order, portfolio):
            return False, None, "Order rejected by risk management"

        filled, fill_price, _slippage = self.simulate_fill(order, current_price)
        if not filled:
            order.status = OrderStatus.REJECTED
            order.updated_at = datetime.utcnow()
            return False, None, "Order not filled (limit/stop conditions not met)"

        fill_value = _round_paise(order.quantity * fill_price)
        txn_cost = self.calculate_transaction_costs(fill_value)

        # --- update order ----------------------------------------------------
        order.filled_quantity = order.quantity
        order.average_fill_price = fill_price
        order.status = OrderStatus.FILLED
        order.filled_at = datetime.utcnow()
        order.transaction_cost = txn_cost
        order.updated_at = datetime.utcnow()

        # --- realised P&L for sells ------------------------------------------
        pnl: Optional[float] = None
        if order.side == OrderSide.SELL and existing_position is not None and existing_position.quantity > 0:
            sell_qty = min(order.quantity, existing_position.quantity)
            # Allocated cost basis (proportional share of full position cost basis)
            full_cb = existing_position.cost_basis()
            per_share_cb = full_cb / existing_position.quantity if existing_position.quantity > 0 else 0.0
            allocated_cb = _round_paise(per_share_cb * sell_qty)
            # Net sale proceeds
            net_proceeds = _round_paise(fill_value - txn_cost)
            # Realised P&L = net_proceeds − allocated_cost_basis
            pnl = _round_paise(net_proceeds - allocated_cb)
            portfolio.realized_pnl = _round_paise(portfolio.realized_pnl + pnl)

        # --- update cash -----------------------------------------------------
        if order.side == OrderSide.BUY:
            total_cost = _round_paise(fill_value + txn_cost)
            portfolio.cash_balance = _round_paise(portfolio.cash_balance - total_cost)
            portfolio.total_entry_costs = _round_paise(portfolio.total_entry_costs + txn_cost)
        else:
            net_proceeds = _round_paise(fill_value - txn_cost)
            portfolio.cash_balance = _round_paise(portfolio.cash_balance + net_proceeds)
            portfolio.total_exit_costs = _round_paise(portfolio.total_exit_costs + txn_cost)

        trade = Trade.from_order(order, pnl)
        portfolio.total_trades += 1
        portfolio.updated_at = datetime.utcnow()

        logger.info(
            "Order filled: %s %s %.0f @ ₹%.2f  txn=₹%.2f  %s",
            order.side.value, order.symbol, order.quantity, fill_price, txn_cost,
            f"P&L=₹{pnl:.2f}" if pnl is not None else "",
        )
        return True, trade, "Order executed successfully"

    # ------------------------------------------------------------------
    async def _check_risk_limits(self, order: Order, portfolio: Portfolio) -> bool:
        max_position_value = portfolio.current_capital * (settings.MAX_POSITION_SIZE_PERCENT / 100.0)
        order_value = order.quantity * (order.limit_price or order.stop_price or 100)
        if order_value > max_position_value:
            logger.warning("Order exceeds max position size: ₹%.2f > ₹%.2f", order_value, max_position_value)
            return False
        return True
