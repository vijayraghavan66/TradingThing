# Paper Trading Backend

FastAPI backend for AI-powered paper trading platform.

## Setup

```bash
# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Copy environment file
cp .env.example .env
# Edit .env and configure settings

# Run server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

## API Endpoints

- `GET /api/portfolio` - Get portfolio state
- `POST /api/orders` - Create order
- `GET /api/strategies` - List strategies
- `GET /api/market-data/historical` - Get historical data
- `GET /api/analytics/pnl` - Get P&L chart
- `GET /health` - Health check

## Features

- Virtual portfolio management
- Order execution with transaction costs
- Multiple trading strategies (EMA, RSI, MACD, AI)
- Market data from Yahoo Finance
- Upstox integration (requires credentials)
- SQLite persistence

### Backend execution safeguards

For safe NSE order retries, pass `Idempotency-Key` on `POST /api/orders` and reuse it only for the identical order in the same portfolio. The key accepts 1–128 ASCII letters, digits, `-`, `_`, `.`, or `:`. Successful orders are recorded with their receipt in the same SQLite transaction. Rejected attempts do not consume a key.

Entry protection uses the first complete fresh valuation of each NSE/IST or crypto/UTC day as its daily baseline and persists the observed equity peak. The drawdown latch does not clear automatically. Entry protection is not a liquidation trigger. Configured position stops and targets can still reduce exposure when strategy entries are disabled, subject to valid sessions and fresh quotes. No legacy valuations or stop levels are inferred.

The included NSE cash exceptions cover 2026. To apply a verified holiday list or exchange circular, set `NSE_CALENDAR_FILE` to a local JSON file containing `years` (a list of covered years), `source` (an NSE/Upstox HTTPS reference), and `exceptions` (a mapping of `YYYY-MM-DD` to ordered `[open, close]` IST pairs; use `[]` for a closure). Supply the complete exception list for every overridden year. Out-of-coverage years or an invalid override are non-tradable. See `.env.example` for paper fee, slippage and Ollama idle lease settings.
