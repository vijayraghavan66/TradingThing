"""Risk management module"""

from typing import Optional, List
from app.models.order import Order, OrderSide
from app.models.portfolio import Portfolio
from app.models.position import Position
from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class RiskManager:
    """Enforce risk limits and position sizing"""
    
    def __init__(self):
        self.max_position_percent = settings.MAX_POSITION_SIZE_PERCENT
        self.max_daily_loss_percent = settings.MAX_DAILY_LOSS_PERCENT
        self.max_open_orders = settings.MAX_OPEN_ORDERS
    
    def calculate_position_size(
        self,
        portfolio: Portfolio,
        symbol: str,
        entry_price: float,
        stop_loss_price: Optional[float] = None
    ) -> float:
        """
        Calculate maximum position size based on risk limits.
        
        If stop_loss is provided, uses risk-based position sizing.
        Otherwise, uses capital-based sizing.
        """
        # Maximum capital allocation for this position
        max_position_value = portfolio.current_capital * (self.max_position_percent / 100)
        
        if stop_loss_price and entry_price > 0:
            # Risk-based sizing: limit loss to a percentage of position value
            risk_per_share = abs(entry_price - stop_loss_price)
            max_risk = max_position_value * 0.02  # Risk max 2% of position value
            
            if risk_per_share > 0:
                quantity = max_risk / risk_per_share
            else:
                quantity = max_position_value / entry_price
        else:
            # Capital-based sizing
            quantity = max_position_value / entry_price if entry_price > 0 else 0
        
        # Round to integer (for most stocks)
        quantity = int(quantity)
        
        return max(quantity, 0)
    
    def check_position_limit(
        self,
        portfolio: Portfolio,
        existing_positions: List[Position],
        new_order: Order
    ) -> tuple[bool, str]:
        """
        Check if new order violates position limits.
        Returns: (is_allowed, reason)
        """
        # Calculate existing exposure for this symbol
        existing_exposure = 0.0
        for pos in existing_positions:
            if pos.symbol == new_order.symbol:
                existing_exposure += pos.market_value
        
        # Calculate new order value
        order_price = new_order.limit_price or new_order.stop_price or 100
        order_value = new_order.quantity * order_price
        
        # Total exposure after order
        total_exposure = existing_exposure + order_value
        
        # Check against limit
        max_exposure = portfolio.current_capital * (self.max_position_percent / 100)
        
        if total_exposure > max_exposure:
            return False, f"Exceeds max position size: ₹{total_exposure:.2f} > ₹{max_exposure:.2f}"
        
        return True, "Within limits"
    
    def check_daily_loss_limit(
        self,
        portfolio: Portfolio,
        daily_pnl: float
    ) -> tuple[bool, str]:
        """
        Check if daily loss limit is breached.
        Returns: (is_allowed, reason)
        """
        max_daily_loss = portfolio.current_capital * (self.max_daily_loss_percent / 100)
        
        if daily_pnl < -max_daily_loss:
            return False, f"Daily loss limit breached: ₹{daily_pnl:.2f} < -₹{max_daily_loss:.2f}"
        
        return True, "Within limits"
    
    def check_concentration_risk(
        self,
        portfolio: Portfolio,
        existing_positions: List[Position],
        new_symbol: str,
        new_position_value: float
    ) -> tuple[bool, str]:
        """
        Check for concentration risk (too much in one stock/sector).
        Returns: (is_allowed, reason)
        """
        # Calculate total portfolio value
        total_value = portfolio.current_capital + portfolio.unrealized_pnl
        
        if total_value == 0:
            return True, "No portfolio value to compare"
        
        # Find existing position in this symbol
        existing_position_value = 0.0
        for pos in existing_positions:
            if pos.symbol == new_symbol:
                existing_position_value = pos.market_value
                break
        
        # Total exposure to this symbol
        total_symbol_exposure = existing_position_value + new_position_value
        
        # Check concentration (max 25% in single stock)
        max_concentration = 25.0  # Percentage
        current_concentration = (total_symbol_exposure / total_value) * 100
        
        if current_concentration > max_concentration:
            return False, f"Concentration risk: {current_concentration:.1f}% > {max_concentration:.1f}%"
        
        return True, "Within limits"
    
    def calculate_hedge_ratio(
        self,
        long_positions: List[Position],
        short_positions: List[Position]
    ) -> float:
        """
        Calculate portfolio hedge ratio.
        Returns ratio of short exposure to long exposure.
        """
        long_exposure = sum(p.market_value for p in long_positions)
        short_exposure = sum(abs(p.market_value) for p in short_positions)
        
        if long_exposure == 0:
            return 0.0
        
        return short_exposure / long_exposure
    
    def stress_test_position(
        self,
        position: Position,
        price_change_percent: float
    ) -> float:
        """
        Calculate P&L impact of a price change scenario.
        """
        price_change = position.current_price * (price_change_percent / 100)
        
        if position.side.value == "long":
            pnl_impact = position.quantity * price_change
        else:  # short
            pnl_impact = -position.quantity * price_change
        
        return pnl_impact
