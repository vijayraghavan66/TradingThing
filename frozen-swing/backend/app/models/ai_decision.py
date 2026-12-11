"""AI decision model - tracks AI trading decisions"""

from sqlalchemy import Column, Integer, String, Float, DateTime, Text, Boolean
from datetime import datetime
from .base import Base


class AIDecision(Base):
    """AI-generated trading decision with reasoning"""
    
    __tablename__ = "ai_decisions"
    
    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    decision_type = Column(String(20), nullable=False)  # 'buy', 'sell', 'hold', 'watch'
    confidence = Column(Float, nullable=True)  # 0.0 to 1.0
    suggested_action = Column(String(50), nullable=True)  # 'open_position', 'close_position', 'add_position', 'reduce_position'
    suggested_quantity = Column(Float, nullable=True)
    suggested_price = Column(Float, nullable=True)
    stop_loss = Column(Float, nullable=True)
    take_profit = Column(Float, nullable=True)
    
    # AI reasoning and analysis
    reasoning = Column(Text, nullable=True)
    analysis_summary = Column(Text, nullable=True)
    factors_considered = Column(Text, nullable=True)  # JSON string of factors
    
    # Market context at decision time
    current_price = Column(Float, nullable=True)
    technical_indicators = Column(Text, nullable=True)  # JSON string
    market_sentiment = Column(String(20), nullable=True)  # 'bullish', 'bearish', 'neutral'
    
    # Outcome tracking
    is_executed = Column(Boolean, nullable=False, default=False)
    was_profitable = Column(Boolean, nullable=True)
    actual_pnl = Column(Float, nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
