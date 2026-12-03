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
import math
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
        self.slippage_percent = settings.NSE_SLIPPAGE_PERCENT
        self.min_tick_size = 0.05

    # ------------------------------------------------------------------
    # Transaction costs
    # ------------------------------------------------------------------
    def calculate_transaction_costs(self, fill_value: float, side: OrderSide, *, charge_dp: bool = True) -> float:
        """Paper delivery estimate, not a broker contract note."""
        from decimal import Decimal, ROUND_HALF_UP
        d = lambda value: Decimal(str(value))
        value = d(fill_value)
        taxable = (d(settings.NSE_DELIVERY_BROKERAGE) + value *
                   (d(settings.EXCHANGE_CHGS) + d(settings.SLTP_CHGS) + d(settings.NSE_IPFT_RATE)))
        if side == OrderSide.SELL and charge_dp:
            taxable += d(settings.NSE_DP_SELL_FEE)
        duties = value * (d(settings.SECV_TAX) + (d(settings.STAMP_DUTY) if side == OrderSide.BUY else 0))
        return float((taxable * (1 + d(settings.GST_PERCENT)) + duties).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP))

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
            # Fill at the available price, not at the less favorable limit.
            ticks = current_price / self.min_tick_size
            ticks = math.ceil(ticks - 1e-9) if order.side == OrderSide.BUY else math.floor(ticks + 1e-9)
            fill = _round_paise(ticks * self.min_tick_size)
            if (order.side == OrderSide.BUY and fill > lp) or (order.side == OrderSide.SELL and fill < lp):
                return False, 0.0, 0.0
            return True, fill, 0.0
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
        charge_dp: bool = True,
    ) -> Tuple[bool, Optional[Trade], str]:
        """Execute a single order.  Returns (success, trade_or_None, message)."""
        if order.is_complete():
            return False, None, "Order already complete"

        filled, fill_price, _slippage = self.simulate_fill(order, current_price)
        if not filled:
            order.status = OrderStatus.REJECTED
            order.updated_at = datetime.utcnow()
            return False, None, "Order not filled (limit/stop conditions not met)"

        fill_value = _round_paise(order.quantity * fill_price)
        if fill_value <= 0:
            return False, None, 'Fill value must be positive'
        txn_cost = self.calculate_transaction_costs(fill_value, order.side, charge_dp=charge_dp)
        if order.side == OrderSide.BUY:
            cap = _round_paise(portfolio.current_capital * settings.MAX_POSITION_SIZE_PERCENT / 100)
            if fill_value > cap or cap <= 0:
                return False, None, 'Order exceeds maximum position size'
            if _round_paise(fill_value + txn_cost) > portfolio.cash_balance:
                return False, None, 'Insufficient cash for fill and fees'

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
            remaining = existing_position.quantity - sell_qty
            # Use the complement of the remaining basis so rounding cannot lose a paise.
            entry_fees_left = _round_paise(existing_position.entry_transaction_cost *
                                         (remaining / existing_position.quantity))
            remaining_basis = _round_paise(remaining * existing_position.average_price + entry_fees_left)
            allocated_cb = _round_paise(existing_position.cost_basis() - remaining_basis)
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

        return True, trade, "Order executed successfully"
