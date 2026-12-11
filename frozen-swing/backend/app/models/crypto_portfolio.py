"""Crypto portfolio model — isolated from equities (separate DB table)."""

from sqlalchemy import Column, Integer, Float, String, DateTime, Boolean
from datetime import datetime, timezone
from .base import Base


class CryptoPortfolio(Base):
    """Virtual crypto portfolio — independent of equities portfolio.

    Accounting: all values in USD, using Decimal-equivalent Float with paise-level
    rounding.  Fractional quantities supported.
    """

    __tablename__ = "crypto_portfolios"

    id = Column(Integer, primary_key=True, index=True)
    initial_capital = Column(Float, nullable=False, default=1000.0)
    cash_balance = Column(Float, nullable=False, default=1000.0)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    total_entry_costs = Column(Float, nullable=False, default=0.0)
    total_exit_costs = Column(Float, nullable=False, default=0.0)
    total_trades = Column(Integer, nullable=False, default=0)
    max_drawdown = Column(Float, nullable=False, default=0.0)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    def total_equity(self) -> float:
        return self.cash_balance + getattr(self, '_cached_market_value', 0.0)

    def net_pnl(self) -> float:
        return self.realized_pnl + getattr(self, '_cached_unrealized', 0.0)

    def return_percent(self) -> float:
        if self.initial_capital == 0:
            return 0.0
        return round((self.total_equity() - self.initial_capital) / self.initial_capital * 100, 2)
