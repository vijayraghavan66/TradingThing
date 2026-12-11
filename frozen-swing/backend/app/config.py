"""Application configuration"""

from pydantic_settings import BaseSettings
from typing import Optional
from pydantic import Field


class Settings(BaseSettings):
    """Application settings from environment variables."""

    # Application
    APP_NAME: str = "Paper Trading Platform"
    APP_ENV: str = "development"
    DEBUG: bool = True
    # SQL tracing prints bound ledger values; require separate explicit opt-in.
    SQL_ECHO: bool = False

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./paper_trading.db"

    # Virtual capital and research reporting only (never used by execution).
    VIRTUAL_CAPITAL: float = 100_000.0
    NSE_DAILY_RESEARCH_TARGET_INR: float = Field(default=2000, gt=0, le=1_000_000_000, allow_inf_nan=False)

    # Upstox – only the Analytics Token is needed (no API key / secret)
    UPSTOX_ANALYTICS_TOKEN: Optional[str] = None

    # AI Settings — optimised for Apple M5 + 16 GB unified memory
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    AI_MODEL: str = "llama3.2:3b"
    AI_CTX_TOKENS: int = 2048
    AI_MAX_OUT_TOKENS: int = 200       # thinking + JSON within 200 tokens → ~3 s
    AI_TEMPERATURE: float = 0.15
    AI_IDLE_SECONDS: int = Field(default=120, ge=0, le=3600)

    # Transaction Costs (decimals, not percent)
    NSE_DELIVERY_BROKERAGE: float = 20.0  # INR per executed delivery order
    SECV_TAX: float = 0.001
    STAMP_DUTY: float = 0.00015
    GST_PERCENT: float = 0.18
    EXCHANGE_CHGS: float = 0.0000297
    SLTP_CHGS: float = 0.000001

    # Optional charges: confirm your delivery DP and IPFT rates before setting.
    NSE_DP_SELL_FEE: float = Field(default=20.0, ge=0, allow_inf_nan=False)
    NSE_IPFT_RATE: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    NSE_SLIPPAGE_PERCENT: float = Field(default=0.05, ge=0, lt=100)
    KRAKEN_TAKER_RATE: float = Field(default=0.004, ge=0, lt=1)  # assumed, not account-verified
    KRAKEN_SLIPPAGE_PERCENT: float = Field(default=0.0, ge=0, lt=100)
    NSE_CALENDAR_FILE: Optional[str] = None

    # Risk Limits
    MAX_POSITION_SIZE_PERCENT: float = 10.0
    MAX_DAILY_LOSS_PERCENT: float = Field(default=5.0, gt=0, le=100)
    MAX_DRAWDOWN_PERCENT: float = Field(default=10.0, gt=0, le=100)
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
