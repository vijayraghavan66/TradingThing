"""Autonomous paper-trading engine — strict mode separation.

Architecture:
  1. DeterministicScreener pre-filters ALL symbols with fast Python indicators.
  2. Only shortlisted stocks (with actionable signals) are sent to AI.
  3. AI inference runs asynchronously, never blocking market streaming or UI.
  4. Ensemble voting among all strategies, including AI, decides trades.
  5. All execution flows through TransactionExecutor — one serialised pipeline.
  6. Expired AI decisions are discarded; market conditions re-validated before execution.

Live mode:       Upstox V3 only; pauses when data is stale.
Historical mode: Upstox historical / yfinance for backtesting.
Replay mode:     yfinance only (no live trading).

Never submits real broker orders.  AI analyses opportunities;
risk controls and portfolio accounting are deterministic.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from collections import Counter
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.config import settings
from app.core.keychain import get_analytics_token
from app.core.logging import get_logger
from app.data import (
    get_current_price_auto,
    get_data_mode,
    get_historical_data_auto,
    upstox_client,
)
from app.engine.screener import DeterministicScreener
from app.engine.transaction_executor import transaction_executor, TransactionExecutionError
from app.models.base import AsyncSessionLocal
from app.models.portfolio import Portfolio
from app.models.position import Position
from app.strategies import AIStrategy, EMACrossoverStrategy, MACDStrategy, RSIStrategy
from app.strategies.base import SignalType

logger = get_logger(__name__)

SCAN_SYMBOLS = [
    "RELIANCE.NS", "TATASTEEL.NS", "INFY.NS", "HDFCBANK.NS",
    "ICICIBANK.NS", "SBIN.NS", "BHARTIARTL.NS", "ITC.NS",
    "HINDUNILVR.NS", "LT.NS", "TCS.NS",
]

MIN_CONFIDENCE = 60.0
SCAN_INTERVAL = 120          # seconds between scans
MAX_POSITIONS = 5
POSITION_SIZE_PCT = 10.0
MAX_STALE_SECONDS = 120      # pause autonomous trading when live data is this old
AI_DECISION_EXPIRY_S = 300   # discard AI decisions older than 5 min


class AutoTrader:
    """Background engine — scans, analyses, autonomously trades (paper only)."""

    def __init__(self) -> None:
        self.running = False
        self.paused = False        # paused because of stale data / mode
        self._task: Optional[asyncio.Task] = None
        self.strategies = [
            EMACrossoverStrategy(fast_period=9, slow_period=21),
            RSIStrategy(period=14, oversold=30, overbought=70),
            MACDStrategy(fast_period=12, slow_period=26, signal_period=9),
            AIStrategy(),
        ]
        self.screener = DeterministicScreener()        # fast pre-filter
        self._ai_decision_cache: Dict[str, Dict] = {}  # symbol → {analysis, timestamp}
        self.current_signals: Dict[str, List[Dict]] = {}
        self.scan_count = 0
        self.last_scan: Optional[datetime] = None
        self.trades_placed = 0
        self.decisions = Counter()
        self.start_time: Optional[datetime] = None

    # ---- control -----------------------------------------------------------

    async def run(self) -> None:
        if self.running:
            return
        self.running = True
        self.paused = False
        self.start_time = datetime.now(timezone.utc)
        logger.info("🤖 Auto-trader started (mode=%s)", get_data_mode())

        for s in self.strategies:
            if isinstance(s, AIStrategy):
                await s.initialize_ai()

        while self.running:
            mode = get_data_mode()

            if mode == "live":
                # Check for valid token and auth
                upstox_token = get_analytics_token()
                if not upstox_token:
                    if not self.paused:
                        logger.warning("⏸️  Pausing — no Upstox Analytics Token in Keychain")
                        self.paused = True
                    await asyncio.sleep(5)
                    continue

                if not upstox_client._api_client:
                    await upstox_client.initialize()

                if not upstox_client.auth_valid:
                    # Auto-verify — the token exists, just needs auth check
                    verify_result = await upstox_client.verify_authentication()
                    if not verify_result.get("success"):
                        if not self.paused:
                            logger.warning("⏸️  Pausing — Upstox auth failed: %s", verify_result.get("message"))
                            self.paused = True
                        await asyncio.sleep(10)
                        continue

                # Fetch warmup quotes to seed the stale-data timestamp
                if upstox_client.is_stale(MAX_STALE_SECONDS):
                    warmup = await upstox_client.get_market_quotes(SCAN_SYMBOLS[:3])
                    if not warmup:
                        if not self.paused:
                            logger.warning("⏸️  Pausing — cannot reach Upstox V3 for live data")
                            self.paused = True
                        await asyncio.sleep(5)
                        continue

                if self.paused:
                    logger.info("▶️  Resuming — live data restored")
                    self.paused = False

            elif mode == "replay":
                self.paused = True
                logger.debug("Replay mode — auto-trading paused")
                await asyncio.sleep(5)
                continue

            try:
                await self._scan_cycle(mode)
                self.scan_count += 1
                self.last_scan = datetime.now(timezone.utc)
            except Exception:
                logger.exception("Auto-trader scan error")

            for _ in range(SCAN_INTERVAL):
                if not self.running:
                    break
                await asyncio.sleep(1)

        logger.info("Auto-trader stopped")

    def stop(self) -> None:
        self.running = False

    # ---- scan --------------------------------------------------------------

    async def _scan_cycle(self, mode: str) -> None:
        async with AsyncSessionLocal() as db:
            # Portfolio
            result = await db.execute(select(Portfolio).where(Portfolio.is_active == True))
            portfolio = result.scalars().first()
            if not portfolio:
                return

            # Existing positions
            result = await db.execute(select(Position))
            positions: List[Position] = list(result.scalars().all())
            position_symbols = {p.symbol for p in positions}

            # ---------- prices ----------
            prices: Dict[str, Optional[float]] = {}
            if mode == "live":
                quotes = await upstox_client.get_market_quotes(SCAN_SYMBOLS)
                for sym, q in quotes.items():
                    ltp = q.get("last_price")
                    if ltp is not None:
                        prices[sym] = float(ltp)
                if not prices:
                    self.decisions['no_live_quotes'] += 1
                    logger.warning("No live quotes — skipping scan")
                    return
            else:
                for sym in SCAN_SYMBOLS:
                    prices[sym] = await get_current_price_auto(sym)

            # ---------- Step 1: Deterministic screener (fast, no AI) ----------
            screened = await self.screener.screen(SCAN_SYMBOLS)
            shortlisted_symbols = set(screened.keys())

            # Re-validate existing positions even if not screened
            for psym in position_symbols:
                shortlisted_symbols.add(psym)

            # ---------- Step 2: Run AI ONLY on shortlisted symbols ----------
            ai_strat = next((s for s in self.strategies if isinstance(s, AIStrategy)), None)

            now_ts = datetime.now(timezone.utc)
            for sym in list(shortlisted_symbols):
                current_price = prices.get(sym)
                if current_price is None:
                    continue
                df = await get_historical_data_auto(sym, now_ts - timedelta(days=90), now_ts)
                if df.empty:
                    continue

                # Check AI decision cache — discard if expired
                cached = self._ai_decision_cache.get(sym)
                if cached:
                    age = (now_ts - cached["timestamp"]).total_seconds()
                    if age > AI_DECISION_EXPIRY_S:
                        del self._ai_decision_cache[sym]
                        logger.debug("AI decision expired for %s (%.0f s old)", sym, age)

                # AI runs asynchronously — queue if not cached
                if ai_strat and ai_strat.ai_available and sym not in self._ai_decision_cache:
                    try:
                        ai_signal = await ai_strat.generate_signals(df, current_price, sym)
                        self._ai_decision_cache[sym] = {
                            "signal": ai_signal,
                            "timestamp": now_ts,
                        }
                    except Exception:
                        logger.debug("AI inference failed for %s", sym)

            # ---------- Step 3: Full ensemble (all strategies) ----------
            start_date = now_ts - timedelta(days=90)
            all_signals: Dict[str, list] = {}

            for sym in shortlisted_symbols:
                current_price = prices.get(sym)
                if current_price is None:
                    continue

                df = await get_historical_data_auto(sym, start_date, now_ts)
                if df.empty:
                    continue

                sym_signals = []
                for strategy in self.strategies:
                    try:
                        # For AI strategy: use cached decision if available
                        if isinstance(strategy, AIStrategy) and sym in self._ai_decision_cache:
                            cached_signal = self._ai_decision_cache[sym]["signal"]
                            age_s = (now_ts - self._ai_decision_cache[sym]["timestamp"]).total_seconds()
                            if age_s <= AI_DECISION_EXPIRY_S:
                                cached_signal["confidence"] = float(cached_signal.get("confidence", 0))
                                if cached_signal["confidence"] >= MIN_CONFIDENCE:
                                    sym_signals.append({
                                        "strategy": cached_signal.get("strategy_name", "AI (Ollama)"),
                                        "signal": cached_signal["signal_type"],
                                        "confidence": cached_signal["confidence"],
                                        "reasoning": cached_signal.get("reasoning", ""),
                                        "action": cached_signal.get("suggested_action", "hold"),
                                    })
                                continue

                        signal = await strategy.generate_signals(df, current_price, sym)
                        if signal.get("confidence", 0) >= MIN_CONFIDENCE:
                            sym_signals.append({
                                "strategy": signal.get("strategy_name", strategy.name),
                                "signal": signal["signal_type"],
                                "confidence": signal["confidence"],
                                "reasoning": signal.get("reasoning", ""),
                                "action": signal.get("suggested_action", "hold"),
                            })
                    except Exception:
                        logger.debug("%s failed for %s", strategy.name, sym)
                if sym_signals:
                    all_signals[sym] = sym_signals

            self.current_signals = all_signals

            # ---------- decide (ensemble voting) ----------
            position_symbols = set()  # refreshed live — re-query after each trade
            result3 = await db.execute(select(Position.symbol))
            position_symbols = {row[0] for row in result3.all()}
            can_open = len(position_symbols) < MAX_POSITIONS

            self.decisions['held_without_signal'] += len(position_symbols - all_signals.keys())
            self.decisions['unheld_without_signal'] += len(set(SCAN_SYMBOLS) - position_symbols - all_signals.keys())
            # Evaluate signal-driven exits first so a legitimate exit releases a slot in this scan.
            for sym in sorted(all_signals, key=lambda s: (s not in position_symbols, s)):
                signals = all_signals[sym]
                buy_votes = sum(1 for s in signals if s["signal"] == SignalType.BUY)
                sell_votes = sum(1 for s in signals if s["signal"] == SignalType.SELL)
                total = len(signals)
                if total == 0:
                    continue
                avg_conf = sum(s["confidence"] for s in signals) / total

                if sym in position_symbols:
                    if sell_votes > buy_votes and avg_conf >= MIN_CONFIDENCE:
                        await self._execute_sell(db, portfolio, sym)
                        # Refresh positions after sell
                        result4 = await db.execute(select(Position.symbol))
                        position_symbols = {row[0] for row in result4.all()}
                        can_open = len(position_symbols) < MAX_POSITIONS
                    else:
                        self.decisions['no_sell_consensus'] += 1
                elif buy_votes <= sell_votes or avg_conf < MIN_CONFIDENCE:
                    self.decisions['no_buy_consensus'] += 1
                elif not can_open:
                    self.decisions['max_positions'] += 1
                else:
                    if await self._execute_buy(db, portfolio, sym, prices[sym]):
                        self.trades_placed += 1
                    else:
                        self.decisions['buy_not_filled'] += 1
                    result5 = await db.execute(select(Position.symbol))
                    position_symbols = {row[0] for row in result5.all()}
                    can_open = len(position_symbols) < MAX_POSITIONS

            await db.commit()

    # ---- buy / sell (delegated to TransactionExecutor) ---------------------

    async def _execute_buy(self, db, portfolio: Portfolio, symbol: str, price: float) -> bool:
        max_value = portfolio.cash_balance * (POSITION_SIZE_PCT / 100)
        qty = int(max_value / price) if price > 0 else 0
        if qty <= 0:
            return False

        logger.info("🤖 AUTO-BUY %d %s @ ₹%.2f", qty, symbol, price)

        try:
            result = await transaction_executor.execute(
                db=db,
                symbol=symbol,
                side="buy",
                quantity=qty,
                order_type="market",
                strategy_name="AutoTrader-Ensemble",
                reasoning=f"Ensemble buy signal: {self._signals_summary(symbol)}",
                is_autonomous=True,
            )
            if result.get("success"):
                logger.info("✅ AUTO-BUY filled: %d %s", qty, symbol)
                return True
            logger.warning("❌ AUTO-BUY rejected: %s — %s", symbol, result.get("message"))
        except TransactionExecutionError as e:
            logger.warning("❌ AUTO-BUY rejected: %s — %s", symbol, e.message)
        return False

    # ---- sell --------------------------------------------------------------

    async def _execute_sell(self, db, portfolio: Portfolio, symbol: str) -> None:
        result = await db.execute(select(Position).where(Position.symbol == symbol))
        position = result.scalars().first()
        if not position or position.quantity <= 0:
            return

        logger.info("🤖 AUTO-SELL %.0f %s", position.quantity, symbol)

        try:
            result = await transaction_executor.execute(
                db=db,
                symbol=symbol,
                side="sell",
                quantity=int(position.quantity),
                order_type="market",
                strategy_name="AutoTrader-Ensemble",
                reasoning=f"Ensemble sell signal: {self._signals_summary(symbol)}",
                is_autonomous=True,
            )
            if result.get("success"):
                logger.info("✅ AUTO-SELL filled: %s", symbol)
            else:
                logger.warning("❌ AUTO-SELL rejected: %s — %s", symbol, result.get("message"))
        except TransactionExecutionError as e:
            logger.warning("❌ AUTO-SELL rejected: %s — %s", symbol, e.message)

    # ---- helpers -----------------------------------------------------------

    def _signals_summary(self, symbol: str) -> str:
        sigs = self.current_signals.get(symbol, [])
        names = [s["strategy"] for s in sigs]
        types = [s["signal"] for s in sigs]
        return f"{', '.join(names)} → {', '.join(types)}"

    # ---- status ------------------------------------------------------------

    def get_status(self) -> Dict[str, Any]:
        return {
            "running": self.running,
            "paused": self.paused,
            "mode": get_data_mode(),
            "scan_count": self.scan_count,
            "last_scan": self.last_scan.isoformat() if self.last_scan else None,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "trades_placed": self.trades_placed,
            "decision_counts": dict(self.decisions),
            "active_strategies": [s.name for s in self.strategies],
            "scan_interval_seconds": SCAN_INTERVAL,
            "watched_symbols": SCAN_SYMBOLS,
            "current_signals_count": sum(len(v) for v in self.current_signals.values()),
            "stale": upstox_client.is_stale(MAX_STALE_SECONDS) if get_data_mode() == "live" else False,
        }
