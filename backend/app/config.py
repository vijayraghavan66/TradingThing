"""Application configuration"""

from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    """Application settings from environment variables."""

    # Application
    APP_NAME: str = "Paper Trading Platform"
    APP_ENV: str = "development"
    DEBUG: bool = True

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./paper_trading.db"

    # Virtual Capital
    VIRTUAL_CAPITAL: float = 100_000.0

    # Upstox – only the Analytics Token is needed (no API key / secret)
    UPSTOX_ANALYTICS_TOKEN: Optional[str] = None

    # AI Settings — optimised for Apple M5 + 16 GB unified memory
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    AI_MODEL: str = "llama3.2:3b"
    AI_CTX_TOKENS: int = 2048
    AI_MAX_OUT_TOKENS: int = 200       # thinking + JSON within 200 tokens → ~3 s
    AI_TEMPERATURE: float = 0.15
    AI_KEEP_ALIVE: str = "-1"           # persistent model loading

    # Transaction Costs (decimals, not percent)
    NSE_DELIVERY_BROKERAGE: float = 20.0  # INR per executed delivery order
    SECV_TAX: float = 0.001
    STAMP_DUTY: float = 0.00015
    GST_PERCENT: float = 0.18
    EXCHANGE_CHGS: float = 0.0000297
    SLTP_CHGS: float = 0.000001

    # Risk Limits
    MAX_POSITION_SIZE_PERCENT: float = 10.0
    MAX_DAILY_LOSS_PERCENT: float = 5.0
    MAX_OPEN_ORDERS: int = 10
    # An existing position has no inferred stop or target. Zero means unconfigured.
    NSE_STOP_LOSS_PERCENT: float = 0.0
    NSE_TAKE_PROFIT_PERCENT: float = 0.0
    CRYPTO_STOP_LOSS_PERCENT: float = 0.0
    CRYPTO_TAKE_PROFIT_PERCENT: float = 0.0

    # Market Data
    DEFAULT_SYMBOL: str = "RELIANCE.NS"
    DEFAULT_TIMEFRAME: str = "1d"

    # Data modes: "live", "historical", "replay"
    DATA_MODE: str = "live"

    # Stale data threshold (seconds) — pause trading if quotes are older
    STALE_DATA_SECONDS: int = 120

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True


settings = Settings()


def get_settings() -> Settings:
    return settings
