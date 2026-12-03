"""Daily performance reporting and after-market strategy evaluation.

Runs every market day after 15:30 IST.  Analyses completed trades, evaluates
strategies against benchmarks, writes a daily report to disk, and makes the
summary available via the API.

All operations use READ-ONLY database queries or isolated analytics — they
never modify the operational portfolio.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pandas as pd
import numpy as np
from sqlalchemy import select, func

from app.config import settings
from app.core.logging import get_logger
from app.core.market_calendar import IST, ist_now, is_market_open, session_candle_count
from app.data import get_historical_data_auto, upstox_client
from app.models.base import AsyncSessionLocal
from app.models.trade import Trade
from app.models.order import Order
from app.models.position import Position
from app.models.portfolio import Portfolio
from app.models.strategy import Strategy
from app.engine.screener import DeterministicScreener
from app.strategies import EMACrossoverStrategy, RSIStrategy, MACDStrategy

logger = get_logger(__name__)

SCAN_SYMBOLS = [
    "RELIANCE.NS", "TATASTEEL.NS", "INFY.NS", "HDFCBANK.NS",
    "ICICIBANK.NS", "SBIN.NS", "BHARTIARTL.NS", "ITC.NS",
    "HINDUNILVR.NS", "LT.NS", "TCS.NS",
]

# ---------------------------------------------------------------------------
# Daily report generator
# ---------------------------------------------------------------------------
class DailyReport:
    """Generate a daily performance report with strategy evaluation."""

    def __init__(self) -> None:
        self.reports_dir = os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "reports"
        )
        os.makedirs(self.reports_dir, exist_ok=True)

    # ------------------------------------------------------------------
    async def generate(self) -> Dict[str, Any]:
        """Generate a full after-market report and persist it.

        Returns the report dict — also written to ./reports/YYYY-MM-DD.json.
        """
        now = ist_now()
        today = now.date()

        report: Dict[str, Any] = {
            "date": today.isoformat(),
            "generated_at": now.isoformat(),
            "market_status": "closed",
            "portfolio": {},
            "trades_today": [],
            "strategy_performance": [],
            "symbol_returns": {},
            "benchmark_return_pct": 0.0,
            "net_pnl_today": 0.0,
            "drawdown_pct": 0.0,
            "open_positions": [],
            "notes": [],
        }

        try:
            async with AsyncSessionLocal() as db:
                report.update(await self._portfolio_snapshot(db, now))
                report["trades_today"] = await self._trades_today(db, today)
                report["strategy_performance"] = await self._strategy_eval(db)
                report["open_positions"] = await self._open_positions(db)
                report["net_pnl_today"] = sum(t.get("pnl", 0.0) or 0.0 for t in report["trades_today"])
        except Exception:
            logger.exception("Report DB queries failed")

        # Benchmark: buy-and-hold RELIANCE.NS from session open to close
        try:
            bm = await self._benchmark_return(today)
            report["benchmark_return_pct"] = bm.get("return_pct", 0.0)
            report["symbol_returns"] = bm.get("symbols", {})
        except Exception:
            logger.exception("Benchmark computation failed")

        # Drawdown
        if report["portfolio"].get("initial_capital", 0) > 0:
            eq = report["portfolio"].get("total_equity", 0)
            ic = report["portfolio"]["initial_capital"]
            report["drawdown_pct"] = round((1.0 - eq / ic) * 100, 2) if eq < ic else 0.0

        # Persist
        self._persist(report)

        logger.info(
            "📊 Daily report: P&L=₹%.2f  trades=%d  benchmark=%.2f%%  drawdown=%.2f%%",
            report["net_pnl_today"],
            len(report["trades_today"]),
            report["benchmark_return_pct"],
            report["drawdown_pct"],
        )
        return report

    # ------------------------------------------------------------------
    async def _portfolio_snapshot(self, db, now: datetime) -> Dict[str, Any]:
        result = await db.execute(select(Portfolio).where(Portfolio.is_active == True))
        pf = result.scalars().first()
        if not pf:
            return {"portfolio": {"cash_balance": 0, "total_equity": 0, "initial_capital": 0}}
        return {
            "portfolio": {
                "cash_balance": round(pf.cash_balance, 2),
                "total_equity": round(pf.total_equity(), 2),
                "realized_pnl": round(pf.realized_pnl, 2),
                "unrealized_pnl": round(pf.unrealized_pnl, 2),
                "initial_capital": round(pf.initial_capital, 2),
                "total_trades": pf.total_trades,
                "total_entry_costs": round(pf.total_entry_costs, 2),
                "total_exit_costs": round(pf.total_exit_costs, 2),
            }
        }

    async def _trades_today(self, db, today) -> List[Dict[str, Any]]:
        start = datetime(today.year, today.month, today.day, tzinfo=IST)
        end = start + timedelta(days=1)
        result = await db.execute(
            select(Trade).where(
                Trade.filled_at >= start,
                Trade.filled_at < end,
            ).order_by(Trade.filled_at)
        )
        trades = result.scalars().all()
        return [
            {
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "quantity": t.quantity,
                "fill_price": t.fill_price,
                "fill_value": t.fill_value,
                "transaction_cost": t.transaction_cost,
                "pnl": t.pnl,
                "trade_type": t.trade_type,
                "strategy_name": t.strategy_name,
                "filled_at": t.filled_at.isoformat() if t.filled_at else None,
            }
            for t in trades
        ]

    async def _strategy_eval(self, db) -> List[Dict[str, Any]]:
        result = await db.execute(
            select(Strategy).where(Strategy.is_active == True)
        )
        strategies = result.scalars().all()
        evals = []
        for s in strategies:
            evals.append({
                "name": s.name,
                "type": s.strategy_type,
                "total_trades": s.total_trades,
                "win_rate": s.win_rate,
                "total_pnl": s.total_pnl,
                "profit_factor": s.profit_factor,
                "sharpe_ratio": s.sharpe_ratio,
                "max_drawdown": s.max_drawdown,
            })
        return sorted(evals, key=lambda e: e.get("total_pnl", 0), reverse=True)

    async def _open_positions(self, db) -> List[Dict[str, Any]]:
        result = await db.execute(select(Position).where(Position.quantity > 0))
        positions = result.scalars().all()
        return [
            {
                "symbol": p.symbol,
                "quantity": p.quantity,
                "average_price": p.average_price,
                "current_price": p.current_price,
                "market_value": p.market_value,
                "unrealized_pnl": p.unrealized_pnl,
                "unrealized_pnl_percent": p.unrealized_pnl_percent,
            }
            for p in positions
        ]

    async def _benchmark_return(self, today) -> Dict[str, Any]:
        """Calculate buy-and-hold benchmark for major NSE symbols.

        Uses the open at 09:15 IST and the close at 15:30 IST.
        """
        start = datetime(today.year, today.month, today.day, 9, 15, tzinfo=IST)
        end = datetime(today.year, today.month, today.day, 15, 30, tzinfo=IST)

        symbols_ret = {}
        bench_ret = 0.0
        count = 0

        for sym in SCAN_SYMBOLS[:5]:  # top 5 for benchmark
            try:
                # Fetch intraday 5-min candles to get open and close
                df = await get_historical_data_auto(sym, start, end, interval="5m")
                if df.empty or len(df) < 2:
                    # Fall back to daily
                    df_daily = await get_historical_data_auto(sym, start, end, interval="days")
                    if not df_daily.empty:
                        o = float(df_daily["open"].iloc[0])
                        c = float(df_daily["close"].iloc[-1])
                    else:
                        continue
                else:
                    o = float(df["open"].iloc[0])
                    c = float(df["close"].iloc[-1])

                if o > 0:
                    ret = round((c - o) / o * 100, 2)
                    symbols_ret[sym] = ret
                    bench_ret += ret
                    count += 1
            except Exception:
                pass

        avg_ret = round(bench_ret / count, 2) if count > 0 else 0.0
        return {"return_pct": avg_ret, "symbols": symbols_ret}

    # ---- persistence -------------------------------------------------------
    def _persist(self, report: Dict[str, Any]) -> None:
        date_str = report["date"]
        path = os.path.join(self.reports_dir, f"daily-{date_str}.json")
        try:
            with open(path, "w") as f:
                json.dump(report, f, indent=2, default=str)
            logger.info("📄 Report saved → %s", path)
        except Exception as e:
            logger.warning("Failed to persist report: %s", e)

    # ---- backtest (isolated) -----------------------------------------------

    async def run_isolated_backtest(
        self,
        strategy_name: str = "ema_cross",
        symbol: str = "RELIANCE.NS",
        lookback_days: int = 30,
        initial_capital: float = 100_000,
    ) -> Dict[str, Any]:
        """Run a backtest on an isolated portfolio — never touches the operational DB.

        Returns a dict with trades, metrics, and equity curve.
        """
        from app.engine.execution import OrderExecutor

        end = ist_now()
        start = end - timedelta(days=lookback_days)
        df = await get_historical_data_auto(symbol, start, end, interval="days")
        if df.empty:
            return {"success": False, "message": f"No historical data for {symbol}"}

        # Select strategy
        strategy_map = {
            "ema_cross": EMACrossoverStrategy(fast_period=9, slow_period=21),
            "rsi": RSIStrategy(period=14, oversold=30, overbought=70),
            "macd": MACDStrategy(fast_period=12, slow_period=26, signal_period=9),
        }
        strategy = strategy_map.get(strategy_name)
        if not strategy:
            return {"success": False, "message": f"Unknown strategy: {strategy_name}"}

        executor = OrderExecutor()
        cash = initial_capital
        position = 0
        trades: List[Dict] = []
        equity_curve: List[Dict] = []

        for i in range(40, len(df)):
            row = df.iloc[i]
            price = float(row["close"])

            # Use the last 40 days as warmup
            window = df.iloc[: i + 1]

            signal = strategy.generate_signals_sync(window, price, symbol)
            signal_type = signal.get("signal_type", "hold")

            # Simulate execution
            if signal_type == "buy" and position == 0:
                qty = int(cash * 0.1 / price)
                if qty > 0:
                    fill_value = qty * price
                    txn = executor.calculate_transaction_costs(fill_value)
                    cash -= (fill_value + txn)
                    position = qty
                    trades.append({
                        "bar": i,
                        "side": "buy",
                        "price": price,
                        "qty": qty,
                        "txn": txn,
                    })

            elif signal_type == "sell" and position > 0:
                fill_value = position * price
                txn = executor.calculate_transaction_costs(fill_value)
                entry_txn = sum(t["txn"] for t in trades if t["side"] == "buy")
                pnl = (fill_value - txn) - (position * trades[0]["price"] + entry_txn)
                cash += (fill_value - txn)
                trades.append({
                    "bar": i,
                    "side": "sell",
                    "price": price,
                    "qty": position,
                    "txn": txn,
                    "pnl": round(pnl, 2),
                })
                position = 0

            equity = cash + (position * price if position > 0 else 0)
            equity_curve.append({
                "date": str(df.index[i]),
                "equity": round(equity, 2),
            })

        # Metrics
        total_pnl = round(equity - initial_capital, 2) if equity_curve else 0
        sell_trades = [t for t in trades if t.get("pnl") is not None]
        wins = [t for t in sell_trades if t.get("pnl", 0) > 0]
        win_rate = round(len(wins) / len(sell_trades) * 100, 2) if sell_trades else 0

        return {
            "success": True,
            "strategy": strategy_name,
            "symbol": symbol,
            "lookback_days": lookback_days,
            "total_trades": len(trades),
            "sell_trades": len(sell_trades),
            "win_rate_pct": win_rate,
            "net_pnl": total_pnl,
            "return_pct": round(total_pnl / initial_capital * 100, 2),
            "trades": trades,
            "equity_curve": equity_curve,
        }


# Singleton
daily_report = DailyReport()
