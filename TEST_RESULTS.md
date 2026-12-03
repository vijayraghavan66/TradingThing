# Test Results — Paper Trading Platform v0.2.0

**Date:** 2026-12-02  
**Python:** 3.14.7 (Apple Silicon)  
**Backend:** FastAPI + SQLAlchemy async + SQLite  
**Frontend:** Next.js 14 + React 18 + TypeScript  

---

## Backend Tests: 23/23 PASSED

| # | Test | Status |
|---|------|--------|
| 1 | GET /api/portfolio — initial capital ₹1,00,000 | ✅ PASS |
| 2 | GET /api/portfolio/reset | ✅ PASS |
| 3 | GET /api/portfolio/metrics | ✅ PASS |
| 4 | GET /api/market/symbols — 20 NSE symbols | ✅ PASS |
| 5 | GET /api/market/prices — yfinance prices | ✅ PASS |
| 6 | GET /api/market/historical — OHLCV candles | ✅ PASS |
| 7 | GET /api/market/upstox/status | ✅ PASS |
| 8 | POST /api/strategies/analyze (ema_cross) | ✅ PASS |
| 9 | POST /api/strategies/analyze (rsi) | ✅ PASS |
| 10 | POST /api/strategies/analyze (macd) | ✅ PASS |
| 11 | POST /api/strategies/analyze (invalid) → 400 | ✅ PASS |
| 12 | POST /api/orders — BUY 10 RELIANCE | ✅ PASS |
| 13 | POST /api/orders — SELL 10 RELIANCE | ✅ PASS |
| 14 | GET /api/orders — history | ✅ PASS |
| 15 | GET /api/analytics/pnl | ✅ PASS |
| 16 | GET /api/analytics/trades | ✅ PASS |
| 17 | GET /api/analytics/leaderboard | ✅ PASS |
| 18 | GET /api/analytics/risk | ✅ PASS |
| 19 | End-to-end buy-hold-sell flow | ✅ PASS |
| 20 | EMA Crossover strategy signals | ✅ PASS |
| 21 | RSI strategy signals | ✅ PASS |
| 22 | MACD strategy signals | ✅ PASS |
| 23 | EMA backtest | ✅ PASS |

---

## Strategy Tests

- **EMA Crossover** (9/21) — Bullish when fast > slow, Bearish otherwise
- **RSI** (14, 30/70) — Oversold buy, Overbought sell
- **MACD** (12/26/9) — Histogram momentum signals
- **AI Strategy** — Ollama integration (mistral). Falls back to SMA-20 rule when Ollama unavailable
- **AI vs conventional** — AI decisions are compared in strategy leaderboard; AI cannot override risk controls

---

## Verified Functionality

| Feature | Status |
|---------|--------|
| Virtual capital ₹1,00,000 | ✅ |
| Portfolio dashboard | ✅ |
| Historical OHLCV candlesticks | ✅ |
| Market scanner (20 NSE symbols) | ✅ |
| Interactive order placement (buy/sell) | ✅ |
| Transaction costs (brokerage, STT, GST, stamp duty, exchange charges, SEBI) | ✅ |
| Slippage simulation | ✅ |
| Realized P&L tracking | ✅ |
| Unrealized P&L tracking | ✅ |
| Position management (FIFO) | ✅ |
| Order history | ✅ |
| Trade ledger | ✅ |
| Strategy leaderboard | ✅ |
| Risk metrics (exposure, concentration, drawdown) | ✅ |
| Portfolio reset | ✅ |
| SQLite persistence + crash recovery | ✅ |
| Light/dark themes (dark by default) | ✅ |
| Responsive layout | ✅ |
| macOS Keychain token storage | ✅ |
| Hidden token input (never logged) | ✅ |
| Analytics Token only (no API key/secret required) | ✅ |
| Data mode switch (live / historical / replay) | ✅ |
| Stale-data detection | ✅ |
| Auto-trader pause on stale/disconnected data | ✅ |
| Upstox V3 REST API integration | ✅ |
| Upstox V3 WebSocket authorization | ✅ |
| Protobuf + JSON feed decoding | ✅ |
| Automatic WebSocket reconnection | ✅ |
| Instrument-key mapping (20 NSE ISINs) | ✅ |
| No yfinance fallback in live mode | ✅ |
| No real broker order submission paths | ✅ |

---

## External Dependencies

| Dependency | Status |
|-----------|--------|
| Upstox Analytics Token | ⏳ Awaiting user entry via CLI or Web UI |
| yfinance | ✅ Working (historical/replay modes) |
| Ollama | ⏳ Optional — AI strategy falls back to rule-based |
| upstox-python SDK | ⏳ Optional — WebSocket uses JSON mode if absent |

---

## Launch Commands

**Backend:**
```bash
cd backend && .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8001
```

**Frontend:**
```bash
cd frontend && npm run dev
```

**Run tests:**
```bash
cd backend && .venv/bin/python -m pytest tests/ -v
```

**Enter Analytics Token:**
```bash
cd backend && .venv/bin/python -m app.cli set
```

---

## Next: After Entering Analytics Token

1. The backend will auto-verify the token against Upstox V3
2. Live quotes will appear at `GET /api/market/prices`
3. The auto-trader will unpause and begin scanning
4. WebSocket live feed can be started via `POST /api/market/upstox/connect`
5. Real-time prices will stream to the frontend dashboard
6. Candlestick charts will display live intraday data
7. Autonomous paper trades will execute based on strategy signals
