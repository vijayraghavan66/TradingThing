"""Position model - tracks open holdings"""

from sqlalchemy import Column, Integer, Float, String, DateTime, ForeignKey, Enum, UniqueConstraint
from sqlalchemy.orm import relationship
from datetime import datetime
import enum
from .base import Base


class PositionSide(str, enum.Enum):
    """Position direction"""
    LONG = "long"
    SHORT = "short"


class Position(Base):
    """Open market position"""
    
    __tablename__ = "positions"
    __table_args__ = (
        UniqueConstraint("portfolio_id", "symbol", name="uq_portfolio_symbol"),
    )
    
    id = Column(Integer, primary_key=True, index=True)
    portfolio_id = Column(Integer, ForeignKey("portfolios.id"), nullable=False)
    symbol = Column(String(20), nullable=False, index=True)
    side = Column(Enum(PositionSide), nullable=False)
    quantity = Column(Float, nullable=False)
    average_price = Column(Float, nullable=False)
    entry_transaction_cost = Column(Float, nullable=False, default=0.0)
    current_price = Column(Float, nullable=False)
    market_value = Column(Float, nullable=False)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    unrealized_pnl_percent = Column(Float, nullable=False, default=0.0)
    opened_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    portfolio = relationship("Portfolio", back_populates="positions")
    orders = relationship("Order", back_populates="position", cascade="all, delete-orphan")
    
    def cost_basis(self) -> float:
        """Total cost basis = (avg_price × qty) + entry transaction costs."""
        return (self.quantity * self.average_price) + self.entry_transaction_cost

    def update_pnl(self, current_price: float):
        """Update unrealized P&L with current price.

        Unrealized P&L = market_value - cost_basis (for LONG).
        Cost basis includes entry transaction costs already paid.
        """
        self.current_price = current_price
        self.market_value = self.quantity * current_price

        if self.side == PositionSide.LONG:
            cb = self.cost_basis()
            self.unrealized_pnl = self.market_value - cb
        else:  # SHORT
            cb = self.cost_basis()
            self.unrealized_pnl = cb - self.market_value

        if cb > 0:
            self.unrealized_pnl_percent = (self.unrealized_pnl / cb) * 100.0
        else:
            self.unrealized_pnl_percent = 0.0
