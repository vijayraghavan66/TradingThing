"""Autonomous crypto paper-trading engine — 24/7 operation.

Uses Kraken free public data (no API key required).
Shares the same AI model (llama3.2:3b) as equities for opportunity evaluation.

Architecture mirrors equities AutoTrader:
  1. Deterministic screener pre-filters symbols with fast Python indicators.
  2. Only shortlisted symbols are sent to the AI.
  3. Ensemble voting across all strategies decides trades.
  4. All execution flows through CryptoExecutor — serialised pipeline.
  5. Expired AI decisions are discarded; market conditions revalidated.

Stale-data and risk controls are enforced per-symbol (not per-market).
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.config import settings
from app.core.logging import get_logger
from app.data.kraken_provider import (
    DISPLAY_SYMBOLS,
    KRAKEN_SYMBOLS,
    STALE_THRESHOLD_S,
    kraken_client,
)
from app.core.events import (
    publish_scan, publish_ai_inference, publish_signal,
    publish_execution, publish_connection, publish_ws_tick,
)
from app.engine.crypto_executor import crypto_executor, CryptoTransactionError
from app.engine.crypto_strategies import (
    crypto_ema_signal,
    crypto_rsi_signal,
    crypto_macd_signal,
    crypto_volume_signal,
)
from app.engine.screener import DeterministicScreener
from app.models.base import AsyncSessionLocal
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition
from app.strategies import AIStrategy
from app.strategies.base import SignalType

logger = get_logger(__name__)

CRYPTO_SCAN_SYMBOLS = DISPLAY_SYMBOLS  # all supported pairs
CRYPTO_SCAN_INTERVAL = 60  # seconds (24/7 market — scan more often)
CRYPTO_MAX_POSITIONS = 5
CRYPTO_POSITION_SIZE_PCT = 10.0
CRYPTO_MIN_CONFIDENCE = 60.0
CRYPTO_AI_EXPIRY_S = 300  # discard AI decisions older than 5 min
CRYPTO_MAX_STALE_S = 90  # pause if Kraken stale > 90 s


class CryptoAutoTrader:
    """Background engine — scans crypto markets 24/7, autonomously trades (paper only)."""

    def __init__(self) -> None:
        self.running: bool = False
        self.paused: bool = False
        self._task: Optional[asyncio.Task] = None
        self.screener = DeterministicScreener()
        self._ai_strategy: Optional[AIStrategy] = None
        self._ai_decision_cache: Dict[str, Dict] = {}
        self.current_signals: Dict[str, List[Dict]] = {}
        self.scan_count: int = 0
        self.last_scan: Optional[datetime] = None
        self.trades_placed: int = 0
        self.decisions = Counter()
        self.start_time: Optional[datetime] = None

    # ---- control -----------------------------------------------------------

    async def run(self) -> None:
        if self.running:
            return
        self.running = True
        self.paused = False
        self.start_time = datetime.now(timezone.utc)
        logger.info("🤖 Crypto auto-trader started")

        # Initialise AI (shared model — llama3.2:3b)
        self._ai_strategy = AIStrategy()
        await self._ai_strategy.initialize_ai()

        # Ensure Kraken WebSocket is connected (idempotent)
        await kraken_client.connect_websocket(CRYPTO_SCAN_SYMBOLS[:5])

        while self.running:
            # ---- Global staleness guard ----
            if kraken_client.is_stale(CRYPTO_MAX_STALE_S):
                if not self.paused:
                    logger.warning("⏸️  Crypto paused — Kraken data stale")
                    self.paused = True
                # Try to refresh
                _ = await kraken_client.get_quotes(CRYPTO_SCAN_SYMBOLS[:3])
                await asyncio.sleep(5)
                continue
            else:
                if self.paused:
                    logger.info("▶️  Crypto resumed — Kraken data fresh")
                    self.paused = False

            # ---- Ensure WebSocket is alive ----
            if not kraken_client.ws_connected:
                await kraken_client.connect_websocket(CRYPTO_SCAN_SYMBOLS[:5])

            # ---- Scan ----
            try:
                await self._scan_cycle()
                self.scan_count += 1
                self.last_scan = datetime.now(timezone.utc)
            except Exception:
                logger.exception("Crypto auto-trader scan error")

            for _ in range(CRYPTO_SCAN_INTERVAL):
                if not self.running:
                    break
                await asyncio.sleep(1)

        logger.info("Crypto auto-trader stopped")

    def stop(self) -> None:
        self.running = False

    # ---- scan cycle --------------------------------------------------------

    async def _scan_cycle(self) -> None:
        async with AsyncSessionLocal() as db:
            # Portfolio
            result = await db.execute(
                select(CryptoPortfolio).where(CryptoPortfolio.is_active == True)
            )
            portfolio = result.scalars().one_or_none()
            if not portfolio:
                portfolio = CryptoPortfolio(initial_capital=1000.0, cash_balance=1000.0)
                db.add(portfolio)
                await db.commit()
                await db.refresh(portfolio)

            # Execution can roll back and expire all ORM instances in this session.
            # Carry only scalar values across order attempts.
            portfolio_id = portfolio.id
            position_query = select(CryptoPosition.symbol).where(CryptoPosition.portfolio_id == portfolio_id)
            position_symbols = set(await db.scalars(position_query))

            # ---- prices (fetch fresh if needed) ----
            if kraken_client.is_stale(STALE_THRESHOLD_S):
                await kraken_client.get_quotes(CRYPTO_SCAN_SYMBOLS)
            quotes = await kraken_client.get_quotes(CRYPTO_SCAN_SYMBOLS)
            if not quotes:
                self.decisions['no_quotes'] += 1
                logger.warning("Crypto — no quotes, skipping scan")
                return

            prices: Dict[str, float] = {}
            for sym, q in quotes.items():
                prices[sym] = float(q.get("last_price", (q.get("bid", 0) + q.get("ask", 0)) / 2))

            # ---- Step 1: deterministic screener (all symbols) ----
            now = datetime.now(timezone.utc)
            start_date = now - timedelta(days=60)

            all_signals: Dict[str, List[Dict]] = {}
            shortlisted: set = set()

            for sym in CRYPTO_SCAN_SYMBOLS:
                cur = prices.get(sym)
                if cur is None or cur <= 0:
                    self.decisions['missing_price'] += 1
                    continue

                df = await kraken_client.get_historical(sym, start_date, now, interval=60)
                if df.empty or len(df) < 30:
                    self.decisions['insufficient_history'] += 1
                    continue

                sym_signals: List[Dict] = []

                # EMA
                try:
                    s = await crypto_ema_signal(df, cur, sym)
                    if s["confidence"] >= CRYPTO_MIN_CONFIDENCE:
                        sym_signals.append({"strategy": s.get("strategy_name", "Crypto EMA"), "signal": s["signal_type"], "confidence": s["confidence"], "reasoning": s.get("reasoning", ""), "action": s.get("suggested_action", "hold")})
                except Exception:
                    pass

                # RSI
                try:
                    s = await crypto_rsi_signal(df, cur, sym)
                    if s["confidence"] >= CRYPTO_MIN_CONFIDENCE:
                        sym_signals.append({"strategy": s.get("strategy_name", "Crypto RSI"), "signal": s["signal_type"], "confidence": s["confidence"], "reasoning": s.get("reasoning", ""), "action": s.get("suggested_action", "hold")})
                except Exception:
                    pass

                # MACD
                try:
                    s = await crypto_macd_signal(df, cur, sym)
                    if s["confidence"] >= CRYPTO_MIN_CONFIDENCE:
                        sym_signals.append({"strategy": s.get("strategy_name", "Crypto MACD"), "signal": s["signal_type"], "confidence": s["confidence"], "reasoning": s.get("reasoning", ""), "action": s.get("suggested_action", "hold")})
                except Exception:
                    pass

                # Volume
                try:
                    s = await crypto_volume_signal(df, cur, sym)
                    if s["confidence"] >= CRYPTO_MIN_CONFIDENCE:
                        sym_signals.append({"strategy": s.get("strategy_name", "Crypto Volume"), "signal": s["signal_type"], "confidence": s["confidence"], "reasoning": s.get("reasoning", ""), "action": s.get("suggested_action", "hold")})
                except Exception:
                    pass

                if sym_signals:
                    shortlisted.add(sym)
                    all_signals[sym] = sym_signals

            # ---- Step 2: AI only on shortlisted ----
            if self._ai_strategy and self._ai_strategy.ai_available:
                for sym in list(shortlisted):
                    cur = prices.get(sym)
                    if cur is None:
                        continue
                    df = await kraken_client.get_historical(sym, start_date, now, interval=60)
                    if df.empty:
                        continue

                    # Check cache
                    cached = self._ai_decision_cache.get(sym)
                    if cached:
                        age = (now - cached["timestamp"]).total_seconds()
                        if age > CRYPTO_AI_EXPIRY_S:
                            del self._ai_decision_cache[sym]

                    if sym not in self._ai_decision_cache:
                        try:
                            ai_signal = await self._ai_strategy.generate_signals(df, cur, sym)
                            self._ai_decision_cache[sym] = {"signal": ai_signal, "timestamp": now}
                            logger.debug("AI cached for %s: %s (conf=%.0f)", sym,
                                       ai_signal.get("signal_type","?"), ai_signal.get("confidence",0))
                        except Exception as exc:
                            logger.warning("AI inference failed for %s: %s — will retry next scan", sym, exc)

                    # Apply cached AI decision
                    if sym in self._ai_decision_cache:
                        ai = self._ai_decision_cache[sym]["signal"]
                        age_s = (now - self._ai_decision_cache[sym]["timestamp"]).total_seconds()
                        if age_s <= CRYPTO_AI_EXPIRY_S and ai.get("confidence", 0) >= CRYPTO_MIN_CONFIDENCE:
                            all_signals.setdefault(sym, []).append({
                                "strategy": ai.get("strategy_name", "Crypto AI"),
                                "signal": ai.get("signal_type", "hold"),
                                "confidence": ai.get("confidence", 0),
                                "reasoning": ai.get("reasoning", ""),
                                "action": ai.get("suggested_action", "hold"),
                            })

            self.current_signals = all_signals

            # Publish scan event
            sig_count = sum(len(v) for v in all_signals.values())
            publish_scan("crypto", self.scan_count + 1, (datetime.now(timezone.utc) - now).total_seconds() * 1000,
                         len(CRYPTO_SCAN_SYMBOLS), sig_count)
            # Publish individual signal events
            for sym, sigs in all_signals.items():
                for s in sigs:
                    publish_signal("crypto", sym, s["strategy"], s["signal"], s["confidence"], s.get("reasoning", ""))
            # Publish AI inference events (all, not just high-confidence)
            for sym in list(self._ai_decision_cache.keys()):
                cached = self._ai_decision_cache.get(sym)
                if cached and (now - cached["timestamp"]).total_seconds() <= CRYPTO_AI_EXPIRY_S:
                    ai = cached["signal"]
                    ai_gen = ai.get("ai_generated", False)
                    pub_confidence = ai.get("confidence", 0)
                    # Publish even sub-threshold AI — so monitoring shows ALL AI calls
                    publish_ai_inference(
                        sym,
                        self._ai_strategy._model_in_use or "llama3.2:3b",
                        ai.get("signal_type", "hold"),
                        pub_confidence,
                        ai.get("inference_latency_ms", 0),
                        ai.get("reasoning", ""),
                        ai_gen,
                    )
                    # Publish as signal ONLY if confidence meets threshold
                    if pub_confidence >= CRYPTO_MIN_CONFIDENCE:
                        publish_signal("crypto", sym, ai.get("strategy_name", "Crypto AI"),
                                     ai.get("signal_type", "hold"), pub_confidence, ai.get("reasoning", ""))

            # ---- Step 3: ensemble voting & trade ----
            self.decisions['held_without_signal'] += len(position_symbols - all_signals.keys())
            self.decisions['unheld_without_signal'] += len(set(CRYPTO_SCAN_SYMBOLS) - position_symbols - all_signals.keys())
            for sym, signals in all_signals.items():
                buy_votes = sum(1 for s in signals if s["signal"] == SignalType.BUY)
                sell_votes = sum(1 for s in signals if s["signal"] == SignalType.SELL)
                total = len(signals)
                if total == 0:
                    continue
                avg_conf = sum(s["confidence"] for s in signals) / total

                if sym in position_symbols:
                    if sell_votes > buy_votes and avg_conf >= CRYPTO_MIN_CONFIDENCE:
                        await self._execute_sell(db, portfolio_id, sym)
                        position_symbols = set(await db.scalars(position_query))
                    else:
                        self.decisions['no_sell_consensus'] += 1
                elif buy_votes <= sell_votes or avg_conf < CRYPTO_MIN_CONFIDENCE:
                    self.decisions['no_buy_consensus'] += 1
                elif len(position_symbols) >= CRYPTO_MAX_POSITIONS:
                    self.decisions['max_positions'] += 1
                elif kraken_client.is_symbol_stale(sym, CRYPTO_MAX_STALE_S):
                    self.decisions['stale_quote'] += 1
                elif prices.get(sym, 0) <= 0:
                    self.decisions['invalid_price'] += 1
                else:
                    if await self._execute_buy(db, portfolio_id, sym, prices[sym]):
                        self.trades_placed += 1
                    else:
                        self.decisions['buy_not_filled'] += 1
                    position_symbols = set(await db.scalars(position_query))

    # ---- buy / sell --------------------------------------------------------

    async def _execute_buy(self, db, portfolio_id: int, symbol: str, price: float) -> bool | None:
        cash = await db.scalar(select(CryptoPortfolio.cash_balance).where(CryptoPortfolio.id == portfolio_id))
        if cash is None:
            return
        max_usd = cash * (CRYPTO_POSITION_SIZE_PCT / 100)
        qty = max_usd / price if price > 0 else 0
        if qty <= 0:
            return
        # Round to sensible fractional: 4 decimal places for BTC, 2 for ETH, etc.
        if "BTC" in symbol:
            qty = round(qty, 6)
        elif "ETH" in symbol:
            qty = round(qty, 4)
        elif "SOL" in symbol:
            qty = round(qty, 2)
        else:
            qty = round(qty, 2)

        logger.info("🤖 CRYPTO-AUTO-BUY %.6f %s @ $%.2f", qty, symbol, price)
        try:
            result = await crypto_executor.execute(
                db=db, symbol=symbol, side="buy", quantity=qty, is_autonomous=True,
            )
            publish_execution("crypto", symbol, "buy", qty, price,
                              result.get("success", False), result.get("message", ""),
                              result.get("realized_pnl"))
            if result.get("success"):
                logger.info("✅ CRYPTO-AUTO-BUY filled: %.6f %s", qty, symbol)
                return True
            else:
                logger.warning("❌ CRYPTO-AUTO-BUY rejected: %s — %s", symbol, result.get("message"))
        except CryptoTransactionError as e:
            publish_execution("crypto", symbol, "buy", qty, price, False, e.message)
            logger.warning("❌ CRYPTO-AUTO-BUY rejected: %s — %s", symbol, e.message)

    async def _execute_sell(self, db, portfolio_id: int, symbol: str) -> None:
        quantity = await db.scalar(
            select(CryptoPosition.quantity).where(
                CryptoPosition.portfolio_id == portfolio_id,
                CryptoPosition.symbol == symbol,
            )
        )
        if quantity is None or quantity <= 0:
            return

        logger.info("🤖 CRYPTO-AUTO-SELL %.6f %s", quantity, symbol)
        try:
            sell_result = await crypto_executor.execute(
                db=db, symbol=symbol, side="sell", quantity=quantity, is_autonomous=True,
            )
            publish_execution("crypto", symbol, "sell", quantity, 0,
                              sell_result.get("success", False), sell_result.get("message", ""),
                              sell_result.get("realized_pnl"))
            if sell_result.get("success"):
                logger.info("✅ CRYPTO-AUTO-SELL filled: %s", symbol)
            else:
                logger.warning("❌ CRYPTO-AUTO-SELL rejected: %s — %s", symbol, sell_result.get("message"))
        except CryptoTransactionError as e:
            publish_execution("crypto", symbol, "sell", quantity, 0, False, e.message)
            logger.warning("❌ CRYPTO-AUTO-SELL rejected: %s — %s", symbol, e.message)

    # ---- status ------------------------------------------------------------

    def get_status(self) -> Dict[str, Any]:
        # Summarise latest signals for monitoring
        latest_signals = []
        for sym, sigs in self.current_signals.items():
            for s in sigs:
                latest_signals.append({
                    "symbol": sym,
                    "strategy": s.get("strategy", "?"),
                    "signal": s.get("signal", "?"),
                    "confidence": s.get("confidence", 0),
                })
        latest_ai_decisions = []
        for sym, cached in self._ai_decision_cache.items():
            age_s = (datetime.now(timezone.utc) - cached["timestamp"]).total_seconds()
            ai = cached["signal"]
            latest_ai_decisions.append({
                "symbol": sym,
                "signal": ai.get("signal_type", "?"),
                "confidence": ai.get("confidence", 0),
                "age_s": round(age_s, 0),
                "ai_generated": ai.get("ai_generated", False),
                "reasoning": (ai.get("reasoning", "") or "")[:120],
                "model": ai.get("model") or (self._ai_strategy._model_in_use if self._ai_strategy else "llama3.2:3b"),
            })
        return {
            "running": self.running,
            "paused": self.paused,
            "scan_count": self.scan_count,
            "last_scan": self.last_scan.isoformat() if self.last_scan else None,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "trades_placed": self.trades_placed,
            "watched_symbols": CRYPTO_SCAN_SYMBOLS,
            "ws_connected": kraken_client.ws_connected,
            "ws_message_count": kraken_client.ws_message_count,
            "stale": kraken_client.ws_stale,
            "current_signals_count": sum(len(v) for v in self.current_signals.values()),
            "current_signals": latest_signals,
            "ai_decisions": latest_ai_decisions,
        }


# Singleton
crypto_auto_trader = CryptoAutoTrader()
