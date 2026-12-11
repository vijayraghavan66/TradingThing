"""Trade model - tracks executed trades"""

from sqlalchemy import Column, Integer, Float, String, DateTime, ForeignKey, Boolean
from sqlalchemy.orm import relationship
from datetime import datetime
from .base import Base


class Trade(Base):
    """Executed trade record"""
    
    __tablename__ = "trades"
    
    id = Column(Integer, primary_key=True, index=True)
    portfolio_id = Column(Integer, ForeignKey("portfolios.id"), nullable=False)
    symbol = Column(String(20), nullable=False, index=True)
    side = Column(String(10), nullable=False)  # 'buy' or 'sell'
    quantity = Column(Float, nullable=False)
    fill_price = Column(Float, nullable=False)
    fill_value = Column(Float, nullable=False)
    transaction_cost = Column(Float, nullable=False)
    net_amount = Column(Float, nullable=False)  # fill_value +/- transaction_cost
    pnl = Column(Float, nullable=True)  # For sell trades, calculated P&L
    trade_type = Column(String(20), nullable=True)  # 'entry', 'exit', 'partial'
    strategy_name = Column(String(100), nullable=True)
    ai_decision_id = Column(Integer, nullable=True)
    reasoning = Column(String(2000), nullable=True)
    filled_at = Column(DateTime, default=datetime.utcnow, index=True)
    
    # Relationships
    portfolio = relationship("Portfolio", back_populates="trades")
    
    @classmethod
    def from_order(cls, order, pnl: float = None) -> "Trade":
        """Create trade from filled order."""
        fv = round(order.filled_quantity * order.average_fill_price, 2)
        if order.side.value == "buy":
            net = round(fv + order.transaction_cost, 2)
        else:
            net = round(fv - order.transaction_cost, 2)
        return cls(
            portfolio_id=order.portfolio_id,
            symbol=order.symbol,
            side=order.side.value,
            quantity=order.filled_quantity,
            fill_price=order.average_fill_price,
            fill_value=fv,
            transaction_cost=order.transaction_cost,
            net_amount=net,
            pnl=pnl,
            trade_type="entry" if order.side.value == "buy" else "exit",
            strategy_name=order.strategy_name,
            ai_decision_id=order.ai_decision_id,
            reasoning=order.reasoning,
            filled_at=order.filled_at,
        )
