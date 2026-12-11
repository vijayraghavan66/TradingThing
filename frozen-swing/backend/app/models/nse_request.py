"""Immutable replay receipt, committed with its NSE paper fill."""
from sqlalchemy import JSON, Column, ForeignKey, Integer, String

from app.models.base import Base


class NSEOrderRequest(Base):
    __tablename__ = 'nse_order_requests'

    portfolio_id = Column(Integer, ForeignKey('portfolios.id'), primary_key=True)
    request_id = Column(String(128), primary_key=True)
    fingerprint = Column(String, nullable=False)
    response = Column(JSON, nullable=False)
