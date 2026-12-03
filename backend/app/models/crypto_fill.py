"""Append-only ledger for new crypto paper fills; legacy aggregates are not backfilled."""
from sqlalchemy import Column, ForeignKey, Integer, String, UniqueConstraint
from .base import Base


class CryptoFill(Base):
    __tablename__ = "crypto_fills"
    __table_args__ = (UniqueConstraint("portfolio_id", "request_id"),)
    id = Column(Integer, primary_key=True)
    portfolio_id = Column(Integer, ForeignKey("crypto_portfolios.id"), nullable=False, index=True)
    request_id = Column(String(100), nullable=True)
    symbol = Column(String, nullable=False)
    side = Column(String, nullable=False)
    origin = Column(String, nullable=False)
    quantity = Column(String, nullable=False)
    price = Column(String, nullable=False)
    fee_cents = Column(Integer, nullable=False)
    notional_cents = Column(Integer, nullable=False)
    realized_cents = Column(Integer, nullable=True)
    quote_source = Column(String, nullable=False)
    quote_timestamp = Column(String, nullable=False)
    filled_at = Column(String, nullable=False)

    def payload(self):
        return dict(id=self.id, symbol=self.symbol, side=self.side, origin=self.origin,
                    quantity=float(self.quantity), price=float(self.price), fee=self.fee_cents / 100,
                    notional=self.notional_cents / 100, realized_pnl=None if self.realized_cents is None
                    else self.realized_cents / 100, quote_source=self.quote_source,
                    quote_timestamp=self.quote_timestamp, filled_at=self.filled_at)
