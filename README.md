# PaperTrade

A localhost-only paper trading terminal with independent NSE/INR and Kraken spot/USD books. It never submits real orders. Research models and experimental books do not trade in the operational portfolios.

The Overview presents observed portfolio valuations, not a substitute instrument chart. Five-minute snapshots are retained for 90 days and are skipped when open holdings lack fresh exchange marks. Charts and CSV export do not reconstruct missing history. Today’s P&L is unavailable without an observed boundary baseline. See Markets for the live candle and rolling tick views.

The System Health workspace shows process samples, provider freshness, scheduler state and operational versus experimental engine state. Resource observations are bounded to the latest 60 samples. Individual RSS numbers are not additive on unified memory hardware.

Mission Control retains `null` equity for unmarked books, including swing holdings outside a fresh-quote session; it never substitutes cash or zero for their equity. Malformed worker telemetry is reported as unhealthy without blocking other workers. Unavailable ledgers are listed in the response's `ledger_errors` and counted in Worker errors.

NSE forward comparisons read the existing strategy/passive checkpoints at common
recorded IST minutes, beginning with both books' first scheduled evaluation. They
exclude initialization-only cash history and never carry missing marks forward.
Historical net liquidation includes the frozen workers' exit-cost estimates; it
is not realized profit or a live after-hours quote. Paid fees and realized P&L are
shown separately. Passive controls include their actual cash and unfilled
whole-share allocations, not an assumed fully invested index. Summary recorded
exits include the original benchmark; the operational USD book's legacy counter
is disclosed separately from its reconstructable fill history.

The optional, execution-independent medium-duration diagnostic is run with
`backend/.venv/bin/python ml/medium_duration.py --archive /path/to/completed-kraken-bars.json`.
Input JSON supplies `source`, `as_of` (UTC epoch seconds), and `intervals` mapping
`"30"`/`"240"` to symbols and completed raw Kraken OHLC rows. It rejects invalid,
duplicate or incomplete bars, excludes gap-spanning labels, and reports fixed
30-minute to 72-hour hypotheses with delayed entries, fees, friction and purged
chronological diagnostics. These are retrospective opportunity labels, not actual
trades, executable returns or automatic strategy enablement.
See the [December 11 forward-performance review](reports/forward-performance-2026-12-11.md).

The [weekend validation and Monday preparation review](reports/weekend-validation-2026-12-11.md)
separates first-session attribution from independent historical accounting.
The published source checkpoint includes an isolated `frozen-swing/` dependency
bundle for the separately deployed swing checkout; it must not replace the
operational backend or enable another worker. Its README documents research-only
replay and source provenance. The existing 20-session rules remain frozen;
40-session cases are sensitivity research only.

The [December 12 short-hold research](reports/short-hold-research-2026-12-12.md)
compares independent 1/3/5-session hypotheses with daily/weekly/20-session entry
cadences, explicit delivery costs, sector/correlation controls and chronological
validation. These prototypes are research-only: no robust candidate was found,
no new worker is enabled, and all frozen strategies and learning remain unchanged.

The read-only NSE depth hub resumes connection epochs from its persisted session ledger after restarts, preserving earlier session records and preventing connection-ID collisions. A missing future exchange calendar is displayed explicitly rather than inventing the next swing date.

### macOS autonomous-worker sleep protection

Run `backend/.venv/bin/python scripts/install-runtime-guard.py` once on the worker host.
The user LaunchAgent uses RunAtLoad/KeepAlive and owns `caffeinate -is` while autonomous
worker services are loaded. It does not request display wakefulness or change global
power settings. Idle system sleep is inhibited on battery; the system-sleep assertion
applies on AC. Lid closure, explicit sleep, shutdown, logout and power loss remain
limitations. After reboot, user agents require login (and FileVault unlock, if enabled).

Mission Control exposes guard freshness, uptime, dated sleep/wake history, missed/late
swing evaluations, expired entry windows, delayed/overdue exits and observed feed
availability. The private journal lives under
`~/Library/Application Support/PaperTrade/runtime/`. Gaps in monitoring are **unknown**,
not inferred feed uptime or confirmed sleep. Power history enumeration is nonblocking.
The observer never writes trading ledgers. A loaded worker with persistently stale
telemetry receives a rate-limited SIGTERM and recovers via its existing KeepAlive
service; unloaded services are not enabled automatically.

On recovery, existing swing/model owners retain their entry-window, delayed-quote,
depth and session checks. The microstructure owner durably journals resting orders
and known partial fills, discards unobservable queue priority after a time/feed gap,
and restarts transient features without resetting settled learning. Orders and
settled learning commit in the same fully synchronous WAL transaction each tick.
Overdue exits still require executable live quotes; recovery never forces a trade.
No claim of a physical sleep/reboot test follows from simulated or process-restart tests.

The read-only NSE depth study filters stale frames and internal gaps, purges training
labels that overlap the holdout, and uses delayed, whole-share, depth-limited BBO taker
proxies including fees. Its `hypothetical_candidates` are not actual trades or proof
of executable returns. One-second snapshots and five-level aggregate sizes cannot
identify queue position, cancellations, hidden liquidity or impact.

Architecture: provider callbacks feed `app/data/market_stream.py` → shared latest marks and bounded subscribers → valuation, experimental runners, and SSE. Operational execution and isolated experiment execution own separate persistence paths. The frontend uses same-origin `/api` rewrites. See `RECOVERY_CHECKLIST.md` for test evidence and known gaps, including full fee verification and live NSE acceptance.

### Current Capabilities

- ✓ Virtual capital management (₹1,00,000 default)
- ✓ Autonomous buy/sell order execution with simulated fills
- ✓ Position tracking with real-time P&L calculation
- ✓ Multiple strategies: EMA Crossover, RSI, MACD
- ✓ AI strategy integration (ready for Ollama connection)
- ✓ Transaction cost simulation (brokerage, STT, GST, stamp duty)
- ✓ Slippage modeling for realistic fills
- ✓ Portfolio analytics: realized/unrealized P&L, drawdown tracking
- ✓ Risk metrics: exposure, position limits
- ✓ Historical data via yfinance
- ✓ Upstox API adapter (ready for credentials)
- ✓ React/TypeScript dashboard with dark theme
- ✓ PostgreSQL/SQLite persistent database
- ✓ Auto-refresh every 30 seconds

## Features

## Architecture

```
PaperTradingWebapp/
├── backend/              # FastAPI Python backend
│   ├── core/            # Configuration, security, logging
│   ├── engine/          # Trading engine, order execution, P&L calculation
│   ├── strategies/      # Trading strategy implementations
│   ├── data/            # Market data providers (yfinance, Upstox)
│   ├── ai/              # AI agent integration (Ollama, etc.)
│   ├── models/          # Database models and schemas
│   ├── api/             # REST API endpoints
│   └── tests/           # Unit and integration tests
├── frontend/            # React + TypeScript UI
│   ├── src/
│   │   ├── components/  # Dashboard, charts, positions, orders
│   │   ├── pages/       # Route pages
│   │   ├── hooks/       # Custom React hooks
│   │   ├── services/    # API clients
│   │   └── stores/      # State management
│   └── public/
├── database/            # Schema migrations, seed data
├── scripts/             # Utility scripts
└── docs/               # Documentation
```

## Quick Start

### Prerequisites

- Python 3.10+ (3.14 tested)
- Node.js 18+ (LTS)
- macOS/Apple Silicon or Linux

### One-Command Start

```bash
# Make executable
chmod +x start.sh

# Run both servers
./start.sh
```

### Manual Start

#### Backend (Port 8001)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8001
```

API available at http://localhost:8001/api

#### Frontend (Port 3000)

```bash
cd frontend
npm install
npm run build
NEXT_PUBLIC_API_URL=http://localhost:8001/api npm run start
```

Open http://localhost:3000

### API Endpoints

- `GET /api/portfolio/` - Current portfolio state
- `POST /api/orders/` - Place buy/sell order
- `GET /api/orders/` - Order history
- `POST /api/strategies/analyze` - Strategy analysis
- `GET /api/market/prices` - Current prices
- `GET /api/market/historical` - Historical data
- `GET /api/analytics/trades` - Trade history
- `GET /api/analytics/pnl` - P&L chart data
- `GET /api/analytics/leaderboard` - Strategy performance
- `GET /api/analytics/risk` - Risk metrics
- `GET /api/portfolio/reset` - Reset to initial capital

## Testing

```bash
# Backend tests
cd backend
pytest -v

# Frontend tests
cd frontend
npm test
```

## Safety

- **SIMULATED TRADING ONLY** - No real money or broker order submission
- All decisions are paper trades with virtual capital
- Historical and live data are strictly separated
- No paid APIs without explicit approval

## License

MIT License - See LICENSE file for details

## Crypto ledger, market selection and live experiments

- **Overview → Overview market** switches between the INR NSE dashboard and USD Kraken dashboard. Crypto fills, valuation and reconciliation are available at `GET /api/crypto/trades` and `GET /api/crypto/portfolio`. The crypto fill ledger starts at the migration; it does not synthesize old fills from historical counters. The executor records the fill and portfolio changes in one SQLite write transaction. Paper buys cross the ask, sells cross the bid, and the 0.40% per-side fee is a conservative Kraken Pro spot base-tier assumption, not a user-specific fee quote. A legacy confidence score is not an expected return and cannot satisfy the autonomous entry cost gate.
- **Strategies → Live experimental portfolios** shows persisted profiles, decisions and independently funded books in `backend/shadow.db` (override with `SHADOW_DB`). Enable experiments individually. Disabling experimental entries does not disable risk exits. Event samples warm up on each process start; a strategy requires at least 30 completed sample buckets. Missing prices do not trigger simulated fills. Experimental promotion records are review metadata only and never modify the operational engine.
- **Research:** `ml/research.py` explicitly labels the Binance USDT archive as a proxy, not Kraken USD validation. Backtests mark to observed prices, remove trades crossing evaluation boundaries, and keep class scores uncalibrated. Maker execution remains a simplified trade-through approximation; it cannot determine queue priority. Nothing in `ml/` is imported by live execution.
- **Kronos:** Mini and Small ran on Apple MLX using 256 hourly BTC proxy bars and a 12-bar forecast. Three warm calls gave median latencies of 25.16 ms and 41.29 ms; peak process RSS was about 217 MiB and 245 MiB respectively. These are hardware checks, not evidence of trading edge. Kronos remains optional and is not deployed.

### Continuous learning and observation

The NSE Overview tracks `NSE_DAILY_RESEARCH_TARGET_INR` (default ₹2,000). This is reporting only; it cannot affect order selection or sizing. The target is 2% per trading session on ₹100,000 starting capital, not an expected return. Daily changes require consecutive exchange-session journal marks near the close (the current session can show an as-of mark). Missing closes are not treated as zero, and USD is never converted implicitly.

Standalone research tools: `ml/universe.py --market crypto` discovers active Kraken USD pairs using a single turnover/spread snapshot; `ml/universe.py --market nse --index nifty50` joins official constituent ISINs to Upstox cash-instrument metadata. Neither changes a live subscription. `ml/flash_replay.py` records public Kraken BTC/USD BBO and trade events when given `--capture-seconds`, or replays an existing recording without network access. It uses modeled taker fees, slippage, observable top-of-book quantity and a fixed latency, not executable historical fills. `ml/opportunity.py` is an isolated ranking policy; it is not an operational entry gate.

The backend collects completed five-minute OHLCV from Kraken spot and Upstox V3 using the existing public/authorized adapters. Research data, predictions, job state, and candidate versions go to `ml/artifacts/continuous/` (override with `PAPERTRADE_LEARNING_DIR`). This is separate from both trading databases. Candles and predictions are retained for 180 days; training uses at most 60 days. No prices are backfilled across a missing interval.

The launchd backend supervises a serial research worker in `ml/.venv`: evaluate every hour, check training daily outside the NSE session, and compare weekly. Overrides are `PAPERTRADE_LEARN_EVALUATE_SECONDS`, `PAPERTRADE_LEARN_TRAIN_SECONDS`, and `PAPERTRADE_LEARN_COMPARE_SECONDS`. A fit requires at least 2,000 purged training rows and 500 new holdout rows. Workers have one model-compute thread, reduced scheduling priority, a 120 CPU-second soft limit, a sampled 768 MiB RSS ceiling, and a ten-minute wall-clock timeout. The optional Kronos Mini adapter and its weights must already be installed/cached in the research environment; the worker runs offline and does not fine-tune it.

See **System Health → ML models** or `GET /api/intel/learning` for job state, next due time, data counts, model versions, and forecast error. A version is a research challenger, not an execution input. Forecast BUY/SELL/HOLD labels are not orders; research cost assumptions are not account-verified fees. Existing operational strategies remain the champions; no training job can replace them or change their risk parameters. Older artifacts are retained as evidence. If the current operational crypto scanner lacks a cost-clearing expected return, its entry order is rejected even when the engine is enabled.

### Release and data recovery

Keep the existing `.next` directory until the candidate production build passes a real-browser smoke test on a different port. Save the current build before switching and restarting only the frontend LaunchAgent. For an online SQLite backup, use SQLite's `.backup` command, not a raw file copy, then run `PRAGMA integrity_check` on the backup. Never overwrite a running database with an older snapshot.

Run `scripts/publish.sh --dry` to see the sanitized source diff. It stages tracked, approved paths in a disposable clean clone; it does not modify the operational repository or permanent mirror. `scripts/publish.sh` pushes to public `main` only from that disposable clone. Runtime data, credentials, model weights and operational history are not exported.


### Stabilization and research

Use **T** on a chart to open the rolling event canvas. Time windows are 10s, 30s, 1m or 5m. Pausing the view does not pause data collection or any paper engine. The event view preserves provider timestamp precision where available and does not imply that quote samples are fills.

New experimental comparison books start enabled with a maximum of two positions and 5% initial capital per entry. Existing configurations are retained. Decisions are saved in `shadow.db`; operational crypto autonomy remains a separate control. Experimental books do not share cash or fills with either operational portfolio. For optional operational feed-driven stops and targets, `NSE_STOP_LOSS_PERCENT`, `NSE_TAKE_PROFIT_PERCENT`, `CRYPTO_STOP_LOSS_PERCENT` and `CRYPTO_TAKE_PROFIT_PERCENT` default to zero (not configured). Configured risk exits can run with new entries disabled; they still require a valid session where applicable and revalidate the quote and position before any simulated exit.

`ml/kronos_evaluate.py` is an optional Apple MLX benchmark using locally cached historical Binance BTC/USDT bars, not Kraken USD data. Run the `mini` and `small` variants in the research environment after installing `kronos_mlx`, `mlx`, and the research dependencies. It is never loaded by the operational backend. See [RECOVERY_CHECKLIST.md](RECOVERY_CHECKLIST.md) for measured results, fee assumptions and remaining acceptance gaps.
