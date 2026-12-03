"""API routes"""

from .portfolio import router as portfolio_router
from .orders import router as orders_router
from .strategies import router as strategies_router
from .market_data import router as market_data_router
from .analytics import router as analytics_router
from .crypto import router as crypto_router

__all__ = [
    "portfolio_router",
    "orders_router",
    "strategies_router",
    "market_data_router",
    "analytics_router",
    "crypto_router",
]
