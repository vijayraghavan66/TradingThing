"""Market data model - stores historical and real-time data"""

from sqlalchemy import Column, Integer, String, Float, DateTime, Index, Boolean
from datetime import datetime
from .base import Base


class MarketData(Base):
    """OHLCV market data"""
    
    __tablename__ = "market_data"
    
    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    timeframe = Column(String(10), nullable=False)  # '1m', '5m', '15m', '1h', '1d'
    timestamp = Column(DateTime, nullable=False, index=True)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Float, nullable=False)
    vwap = Column(Float, nullable=True)
    source = Column(String(50), nullable=False)  # 'yfinance', 'upstox', 'mock'
    
    __table_args__ = (
        Index('idx_symbol_timeframe_timestamp', 'symbol', 'timeframe', 'timestamp', unique=True),
    )


class SymbolInfo(Base):
    """Symbol metadata"""
    __tablename__ = "symbol_info"
    
    symbol = Column(String(20), primary_key=True)
    name = Column(String(200), nullable=True)
    exchange = Column(String(20), nullable=True)
    sector = Column(String(100), nullable=True)
    industry = Column(String(100), nullable=True)
    lot_size = Column(Integer, nullable=True, default=1)
    tick_size = Column(Float, nullable=True, default=0.05)
    is_active = Column(Boolean, nullable=False, default=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
