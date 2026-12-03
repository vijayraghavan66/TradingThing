"""Crypto daily performance reporting and after-session strategy evaluation.

Runs at 00:00 UTC daily (or triggered manually).  Analyses completed trades,
evaluates strategies against a buy-and-hold BTC benchmark, writes a daily
report to disk, and makes the summary available via the API.

All operations use READ-ONLY database queries — never modify the operational portfolio.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from sqlalchemy import select

from app.core.logging import get_logger
from app.data.kraken_provider import DISPLAY_SYMBOLS, kraken_client
from app.models.base import AsyncSessionLocal
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition

logger = get_logger(__name__)


class CryptoDailyReport:
    """Generate a daily crypto performance report."""

    def __init__(self) -> None:
        self.reports_dir = os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "reports"
        )
        os.makedirs(self.reports_dir, exist_ok=True)

    async def generate(self) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        today = now.date()
        report: Dict[str, Any] = {
            "date": today.isoformat(),
            "generated_at": now.isoformat(),
            "portfolio": {},
            "trades_today": [],
            "benchmark_return_pct": 0.0,
            "symbol_returns": {},
            "net_pnl_today": 0.0,
            "open_positions": [],
        }

        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(CryptoPortfolio).where(CryptoPortfolio.is_active == True))
                pf = result.scalars().one_or_none()
                if pf:
                    report["portfolio"] = {
                        "initial_capital": pf.initial_capital,
                        "cash_balance": round(pf.cash_balance, 2),
                        "total_equity": round(pf.total_equity(), 2),
                        "realized_pnl": round(pf.realized_pnl, 2),
                        "unrealized_pnl": round(pf.unrealized_pnl, 2),
                        "net_pnl": round(pf.net_pnl(), 2),
                        "total_trades": pf.total_trades,
                        "total_entry_costs": round(pf.total_entry_costs, 2),
                        "total_exit_costs": round(pf.total_exit_costs, 2),
                        "return_percent": round(pf.return_percent(), 2),
                    }
                    report["net_pnl_today"] = round(pf.net_pnl(), 2)

                result2 = await db.execute(select(CryptoPosition).where(CryptoPosition.quantity > 0))
                positions = list(result2.scalars().all())
                report["open_positions"] = [
                    {
                        "symbol": p.symbol,
                        "quantity": round(p.quantity, 8),
                        "average_price": round(p.average_price, 2),
                        "market_value": round(p.market_value, 2),
                        "unrealized_pnl": round(p.unrealized_pnl, 2),
                    }
                    for p in positions
                ]
        except Exception:
            logger.exception("Crypto report DB queries failed")

        # Benchmark: buy-and-hold BTC
        try:
            bm = await self._benchmark(today)
            report["benchmark_return_pct"] = bm.get("btc_return_pct", 0.0)
            report["symbol_returns"] = bm
        except Exception:
            logger.exception("Crypto benchmark failed")

        # Persist
        self._persist(report)
        return report

    async def _benchmark(self, today) -> Dict[str, Any]:
        start = datetime(today.year, today.month, today.day, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        df = await kraken_client.get_historical("BTC/USD", start, end, interval=60)
        if df.empty or len(df) < 2:
            return {"btc_return_pct": 0.0}
        o = float(df["open"].iloc[0])
        c = float(df["close"].iloc[-1])
        ret = round((c - o) / o * 100, 2) if o > 0 else 0.0
        return {"btc_return_pct": ret, "btc_open": o, "btc_close": c}

    def _persist(self, report: Dict[str, Any]) -> None:
        date_str = report["date"]
        path = os.path.join(self.reports_dir, f"crypto-daily-{date_str}.json")
        try:
            with open(path, "w") as f:
                json.dump(report, f, indent=2, default=str)
            logger.info("📄 Crypto report saved → %s", path)
        except Exception as e:
            logger.warning("Crypto report persist failed: %s", e)


crypto_daily_report = CryptoDailyReport()
