"""Test configuration — isolated test database.

Every test run gets a fresh temporary SQLite database.
The production paper_trading.db is NEVER touched by tests.
"""

import asyncio
import os
import sys
import tempfile
from typing import AsyncGenerator

import pytest

# ---- Step 0: hold a reference to the original module objects we need to patch ----
# We import settings and base early, BEFORE FastAPI / main imports,
# so we can redirect everything to the test database.

# Force a unique temp database path per test run
_TEST_DB_DIR = tempfile.mkdtemp(prefix="test_paper_")
_TEST_DB_URL = f"sqlite+aiosqlite:///{_TEST_DB_DIR}/test.db"

os.environ["PYTEST_RUNNING"] = "1"
os.environ["PAPER_TRADING_DATABASE_URL"] = _TEST_DB_URL

# ---- Step 1: redirect settings BEFORE any app code touches it ----
from app.config import settings
settings.DATABASE_URL = _TEST_DB_URL

# ---- Step 2: build a new engine + session factory pointing at the test DB ----
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

_test_engine = create_async_engine(_TEST_DB_URL, echo=False)
_TestSessionLocal = async_sessionmaker(_test_engine, class_=AsyncSession, expire_on_commit=False)

# ---- Step 3: monkey-patch the base module so ALL code uses the test DB ----
from app.models import base
base.engine = _test_engine
base.AsyncSessionLocal = _TestSessionLocal

async def _test_get_db():
    async with _TestSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()

base.get_db = _test_get_db

# ---- Step 4: now it's safe to import FastAPI app ----
from app.data import set_data_mode
set_data_mode("historical")  # Tests run in historical mode — no market-close checks

from app.main import app


# ======================================================================
# Fixtures
# ======================================================================

@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(autouse=True)
async def _ensure_tables():
    """Drop and re-create all tables before each test — guarantees isolation."""
    from app.models.base import Base
    async with _test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    # Teardown is handled by the temp directory


@pytest.fixture
async def client(monkeypatch):
    """Use a stable historical execution mark; price/history API tests are separate."""
    import importlib
    from unittest.mock import AsyncMock
    tx = importlib.import_module('app.engine.transaction_executor')
    monkeypatch.setattr(tx, 'get_current_price_auto', AsyncMock(return_value=100.0))
    from httpx import AsyncClient, ASGITransport
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
