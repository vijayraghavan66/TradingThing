"""Tests for portfolio module"""

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

from app.models.base import Base, AsyncSessionLocal
from app.models.portfolio import Portfolio
from app.engine.pnl import PnLCalculator


@pytest.fixture
async def test_db():
    """Create test database"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    
    async with async_session() as session:
        yield session
    
    await engine.dispose()


@pytest.mark.asyncio
async def test_portfolio_creation(test_db):
    """Test portfolio initialization"""
    portfolio = Portfolio(
        initial_capital=100000.0,
        current_capital=100000.0,
        cash_balance=100000.0,
    )
    
    test_db.add(portfolio)
    await test_db.commit()
    await test_db.refresh(portfolio)
    
    assert portfolio.initial_capital == 100000.0
    assert portfolio.current_capital == 100000.0
    assert portfolio.total_equity() == 100000.0
    assert portfolio.return_percent() == 0.0


@pytest.mark.asyncio
async def test_portfolio_return_calculation(test_db):
    """Test portfolio return percentage"""
    portfolio = Portfolio(
        initial_capital=100000.0,
        current_capital=110000.0,
        cash_balance=100000.0,
        unrealized_pnl=10000.0,
        realized_pnl=5000.0,
    )
    
    test_db.add(portfolio)
    await test_db.commit()
    
    # Total equity = cash + unrealized
    assert portfolio.total_equity() == 110000.0
    
    # Return = (total_equity + realized - initial) / initial
    expected_return = ((110000.0 + 5000.0 - 100000.0) / 100000.0) * 100
    assert portfolio.return_percent() == expected_return


def test_pnl_calculator():
    """Test P&L calculation"""
    # Test realized P&L
    class MockTrade:
        def __init__(self, side, pnl):
            self.side = side
            self.pnl = pnl
    
    buy_trade = MockTrade("buy", 0)
    sell_trade = MockTrade("sell", 1500.50)
    
    assert PnLCalculator.calculate_realized_pnl(buy_trade) == 0.0
    assert PnLCalculator.calculate_realized_pnl(sell_trade) == 1500.50
