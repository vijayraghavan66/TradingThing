"""Crypto position model."""

from __future__ import annotations
from sqlalchemy import Column, Integer, Float, String, DateTime, ForeignKey
from datetime import datetime, timezone
from .base import Base

_round = lambda v: round(v, 8)


class CryptoPosition(Base):
    __tablename__ = "crypto_positions"

    id = Column(Integer, primary_key=True, index=True)
    portfolio_id = Column(Integer, ForeignKey("crypto_portfolios.id"), nullable=False, index=True)
    symbol = Column(String, nullable=False)
    quantity = Column(Float, nullable=False, default=0.0)  # fractional
    average_price = Column(Float, nullable=False, default=0.0)
    entry_transaction_cost = Column(Float, nullable=False, default=0.0)
    current_price = Column(Float, nullable=False, default=0.0)
    market_value = Column(Float, nullable=False, default=0.0)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    unrealized_pnl_percent = Column(Float, nullable=False, default=0.0)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    def cost_basis(self) -> float:
        return _round(self.average_price * self.quantity + self.entry_transaction_cost)
