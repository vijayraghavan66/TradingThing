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
