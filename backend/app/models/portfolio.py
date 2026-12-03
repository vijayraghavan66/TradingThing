"""Portfolio model - tracks virtual capital and P&L"""

from sqlalchemy import Column, Integer, Float, String, DateTime, Boolean
from sqlalchemy.orm import relationship
from datetime import datetime
from .base import Base


class Portfolio(Base):
    """Virtual portfolio tracking capital and performance"""
    
    __tablename__ = "portfolios"
    
    id = Column(Integer, primary_key=True, index=True)
    initial_capital = Column(Float, nullable=False, default=100000.0)
    current_capital = Column(Float, nullable=False, default=100000.0)
    cash_balance = Column(Float, nullable=False, default=100000.0)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    total_entry_costs = Column(Float, nullable=False, default=0.0)
    total_exit_costs = Column(Float, nullable=False, default=0.0)
    total_trades = Column(Integer, nullable=False, default=0)
    winning_trades = Column(Integer, nullable=False, default=0)
    losing_trades = Column(Integer, nullable=False, default=0)
    max_drawdown = Column(Float, nullable=False, default=0.0)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    positions = relationship("Position", back_populates="portfolio", cascade="all, delete-orphan")
    orders = relationship("Order", back_populates="portfolio", cascade="all, delete-orphan")
    trades = relationship("Trade", back_populates="portfolio", cascade="all, delete-orphan")
    
    def total_equity(self) -> float:
        """Total portfolio equity = cash + market value of open positions.

        This is the correct definition: cash already reflects all settled
        transactions, and the market value of holdings is what we own now.
        The sum is directly comparable to initial_capital.
        """
        return self.cash_balance + self.market_value_of_positions()

    def market_value_of_positions(self) -> float:
        """Sum of market values across all open positions (provided by caller)."""
        return getattr(self, '_cached_market_value', 0.0)

    def return_percent(self) -> float:
        """Total return as percentage relative to initial capital."""
        if self.initial_capital == 0:
            return 0.0
        return ((self.total_equity() - self.initial_capital) / self.initial_capital) * 100

    def net_pnl(self) -> float:
        """Net P&L = realized_pnl + total unrealized across open positions."""
        return self.realized_pnl + getattr(self, '_cached_unrealized', 0.0)
