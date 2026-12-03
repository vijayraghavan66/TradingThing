"""Autonomous trading scheduler — Asia/Kolkata, NSE calendar, safe windows.

This module REPLACES the old AutoTrader background task.  Instead of a
bare asyncio loop that starts on boot, the scheduler:

1.  Listens to the NSE session calendar (09:15–15:30 IST, Mon–Fri).
2.  Pre-warms the market-data connection 5 min before opening.
3.  Runs autonomous scanning ONLY when ALL safety gates are green:
      - market open
      - Upstox auth valid
      - data fresh (< STALE_THRESHOLD sec)
      - risk controls enabled
      - mode is "live"
      - user has explicitly enabled autonomous trading
4.  Pauses immediately on stale data, auth failure, or mode switch.
5.  Resumes automatically when conditions recover (within a session).
6.  Runs after-market analysis after 15:30 (daily P&L, backtest on
    isolated DB, strategy comparison).
7.  Detects Mac sleep/wake and re-validates everything.

The scheduler runs as a single background asyncio.Task started by main.py.
It never mutates the portfolio itself — all execution flows through
TransactionExecutor (the single serialised pipeline).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from sqlalchemy.engine import make_url
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from app.config import settings
from app.core.keychain import get_analytics_token
from app.core.logging import get_logger
from app.core.market_calendar import (
    IST,
    ist_now,
    is_market_open,
    market_status,
    next_session_start,
)
from app.data import get_data_mode, set_data_mode, upstox_client
from app.engine.auto_trader import AutoTrader, SCAN_SYMBOLS

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
STALE_THRESHOLD_S = 120          # pause if quotes older than this
PRE_OPEN_MINUTES = 5            # how early to warm up
AUTH_RETRY_S = 30               # retry auth every N seconds
HEARTBEAT_S = 15                # scheduler heartbeat interval when idle
WALL_CLOCK_TOLERANCE_S = 60     # if wall clock jumps > this, assume sleep/wake
BACKUP_INTERVAL_S = 3600        # auto-backup every hour

# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------
class TradingScheduler:
    """Persistent scheduler — survives restarts, detects sleep/wake, auto-backups."""

    _STATE_FILE = os.path.join(os.path.dirname(__file__), "..", "..", ".scheduler_state.json")
    BACKUP_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "..", "backups")

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._running = False

        # User-controlled master switch — persisted across restarts
        self.autonomous_enabled, self.crypto_autonomous_enabled = self._load_autonomous_state()

        # The actual scan engine (shared)
        self.trader = AutoTrader()
        self._crypto_trader_task: Optional[asyncio.Task] = None

        # State
        self.state: str = "idle"
        self.state_reason: str = ""
        self.last_health_check: Optional[datetime] = None
        self.last_error: Optional[str] = None
        self.consecutive_failures = 0
        self._last_wall_clock: float = time.monotonic()
        self._last_ist_tick: Optional[datetime] = None

        # After-market
        self.last_daily_report: Optional[datetime] = None
        self._last_backup: datetime = datetime(2026, 1, 1, tzinfo=IST)
        self.start_time: Optional[datetime] = None
        self.uptime_seconds: float = 0.0

    # ---- Persistent autonomous state ---------------------------------------

    def _load_autonomous_state(self) -> tuple[bool, bool]:
        try:
            data = json.loads(Path(self._STATE_FILE).read_text())
            if not isinstance(data, dict):
                raise ValueError('Expected an object')
            return (data.get('autonomous_enabled') is True, data.get('crypto_autonomous_enabled') is True)
        except FileNotFoundError:
            return False, False
        except (OSError, ValueError):
            logger.warning('Cannot read persisted scheduler settings; defaulting to disabled')
            return False, False

    def set_autonomous(self, *, equities=None, crypto=None) -> None:
        equities = self.autonomous_enabled if equities is None else equities
        crypto = self.crypto_autonomous_enabled if crypto is None else crypto
        target = Path(self._STATE_FILE)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=target.parent, delete=False) as file:
            temp = Path(file.name)
            try:
                json.dump({'autonomous_enabled': equities, 'crypto_autonomous_enabled': crypto}, file)
                file.flush()
                os.fsync(file.fileno())
                file.close()
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)
        self.autonomous_enabled, self.crypto_autonomous_enabled = equities, crypto

    # ---- Keep-awake (caffeinate) -------------------------------------------

    @property
    def keep_awake_enabled(self) -> bool:
        return os.path.exists(self._caffeinate_pid_file())

    def _caffeinate_pid_file(self) -> str:
        return os.path.join(os.path.dirname(self._STATE_FILE), ".caffeinate.pid")

    def enable_keep_awake(self) -> bool:
        """Prevent Mac sleep while on AC power — uses caffeinate."""
        if self.keep_awake_enabled:
            return True
        try:
            # Only keep awake when on AC power
            import subprocess
            ac = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True)
            if "AC Power" not in ac.stdout:
                logger.info("Keep-awake: not on AC power — skipping")
                return False
            proc = subprocess.Popen(
                ["caffeinate", "-d", "-i"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            with open(self._caffeinate_pid_file(), "w") as f:
                f.write(str(proc.pid))
            logger.info("☕ Keep-awake enabled (caffeinate pid %d)", proc.pid)
            return True
        except Exception as e:
            logger.warning("Keep-awake failed: %s", e)
            return False

    def disable_keep_awake(self) -> bool:
        pf = self._caffeinate_pid_file()
        if not os.path.exists(pf):
            return True
        try:
            pid = int(open(pf).read().strip())
            os.kill(pid, 15)  # SIGTERM
            os.remove(pf)
            logger.info("Keep-awake disabled")
            return True
        except Exception:
            try:
                os.remove(pf)
            except Exception:
                pass
            return True

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.start_time = datetime.now()
        self._last_wall_clock = time.monotonic()
        self._task = asyncio.create_task(self._loop())
        # Crypto runs 24/7 — independent of NSE calendar
        if self.crypto_autonomous_enabled:
            self._crypto_trader_task = asyncio.create_task(self._run_crypto_trader())
        # Auto-enable keep-awake if any autonomous trading is persisted
        if self.autonomous_enabled or self.crypto_autonomous_enabled:
            self.enable_keep_awake()
        logger.info(
            "📅 TradingScheduler started (equities=%s, crypto=%s, keep_awake=%s)",
            self.autonomous_enabled,
            self.crypto_autonomous_enabled,
            self.keep_awake_enabled,
        )

    async def stop(self) -> None:
        self._running = False
        self.disable_keep_awake()
        if self.trader.running:
            self.trader.stop()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        # Stop crypto trader
        from app.engine.crypto_auto_trader import crypto_auto_trader
        if crypto_auto_trader.running:
            crypto_auto_trader.stop()
        if self._crypto_trader_task:
            self._crypto_trader_task.cancel()
            try:
                await self._crypto_trader_task
            except asyncio.CancelledError:
                pass
        self.state = "idle"
        logger.info("📅 TradingScheduler stopped")

    # ------------------------------------------------------------------
    # Main loop — runs forever, checks conditions every heartbeat
    # ------------------------------------------------------------------
    async def _loop(self) -> None:
        while self._running:
            try:
                await self._tick()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Scheduler tick error")
                self.last_error = type(exc).__name__
                self.consecutive_failures += 1
                self._pause('Scheduler health check failed', stop_trader=True)
                await asyncio.sleep(5)
                continue

            self.consecutive_failures = 0
            await asyncio.sleep(HEARTBEAT_S)

    async def _tick(self) -> None:
        now = ist_now()
        self.last_health_check = now

        # ---- auto-backup (hourly) ----
        if (now - self._last_backup).total_seconds() > BACKUP_INTERVAL_S:
            await self._auto_backup(now)

        # ---- sleep / wake detection ----
        wall_now = time.monotonic()
        wall_delta = wall_now - self._last_wall_clock
        self._last_wall_clock = wall_now

        if wall_delta > HEARTBEAT_S + WALL_CLOCK_TOLERANCE_S:
            ist_delta = (
                (now - self._last_ist_tick).total_seconds()
                if self._last_ist_tick else 0
            )
            logger.warning(
                "⏰ Wall-clock jump detected (%.0f s, IST delta %.0f s) — re-validating everything",
                wall_delta, ist_delta,
            )
            await self._wake_revalidate(now)

        self._last_ist_tick = now

        # ---- Market state machine ----
        ms = market_status(now)
        status = ms["status"]
        mode = get_data_mode()

        # Update uptime
        if self.start_time:
            self.uptime_seconds = (datetime.now() - self.start_time).total_seconds()

        if not self.autonomous_enabled:
            if self.state != "idle":
                self.state = "idle"
                self.state_reason = "Autonomous trading disabled by user"
                if self.trader.running:
                    self.trader.stop()
            return

        if mode != "live":
            if self.state not in ("idle", "paused"):
                self._pause("Mode is not live", stop_trader=True)
            self.state = "paused"
            self.state_reason = f"Data mode is '{mode}' — must be 'live'"
            return

        if status in ("weekend", "holiday", "calendar_unavailable"):
            self.state = "paused" if status == "calendar_unavailable" else "idle"
            self.state_reason = ms["message"]
            if self.trader.running:
                self.trader.stop()
            return

        if not ms["is_open"] and status not in ("closed", "pre_open"):
            self._pause("NSE calendar state is not executable", stop_trader=True)
            return

        if status == "closed":
            if self.state != "post_market":
                self.state = "post_market"
                self.state_reason = ms["message"]
                if self.trader.running:
                    self.trader.stop()
                # Disconnect WebSocket — market is closed
                await upstox_client.disconnect_websocket()
                await self._after_market_analysis(now)
            return

        if status == "pre_open":
            if self.state != "pre_open":
                self.state = "pre_open"
                self.state_reason = "Warming up before market open"
                await self._pre_open_warmup()
            return

        # ---- market is OPEN — safety gates ----
        if not await self._all_safety_gates_pass():
            self._pause(self.state_reason or 'Safety gate failed', stop_trader=True)
            return

        if not self.trader.running:
            logger.info("▶️  All safety gates passed — starting autonomous scan engine")
            self.state = "scanning"
            self.state_reason = ""
            # Ensure WebSocket once before starting (NOT on every tick)
            if not upstox_client.ws_connected and not getattr(upstox_client, "_ws_connecting", False):
                logger.info("📡 Connecting Upstox WS before scan engine start")
                await upstox_client.ensure_websocket(SCAN_SYMBOLS)
            asyncio.create_task(self.trader.run())

    # ---- Wake revalidation -------------------------------------------------

    async def _wake_revalidate(self, now: datetime) -> None:
        """Re-validate auth, data, and market conditions after Mac wake."""
        logger.info("🌅 Post-wake revalidation")
        self.state = "idle"
        if self.trader.running:
            self.trader.stop()

        # Re-init Upstox (token may have expired, SDK client may be stale)
        if upstox_client._api_client:
            await upstox_client.close()
        await upstox_client.initialize()
        await upstox_client.verify_authentication()

        ms = market_status(now)
        logger.info("Revalidation: market=%s auth=%s", ms["status"], upstox_client.auth_valid)

        # Reconnect WebSocket if market is open
        if ms.get("is_open"):
            await upstox_client.ensure_websocket(SCAN_SYMBOLS)
            logger.info("📡 WebSocket reconnected after wake")

    # ---- Auto-backup -------------------------------------------------------

    async def _auto_backup(self, now: datetime) -> None:
        """Backup the operational database (hourly, rotate old copies)."""
        db_path = make_url(settings.DATABASE_URL).database
        if not db_path or not Path(db_path).is_file():
            return
        try:
            await asyncio.to_thread(self._backup_sqlite, Path(db_path), now)
            self._last_backup = now
        except (sqlite3.Error, OSError) as exc:
            logger.warning('Auto-backup failed: %s', exc)

    def _backup_sqlite(self, source: Path, now: datetime) -> None:
        directory = Path(self.BACKUP_DIR)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"paper_trading.db.{now.strftime('%Y%m%d_%H%M%S')}.bak"
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as file:
            temp = Path(file.name)
        try:
            deadline = time.monotonic() + 10

            def check_deadline(*_):
                if time.monotonic() > deadline:
                    raise TimeoutError('SQLite backup timed out')

            with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as src:
                with closing(sqlite3.connect(temp)) as dst:
                    src.backup(dst, pages=128, progress=check_deadline)
                    if dst.execute('PRAGMA quick_check').fetchone() != ('ok',):
                        raise sqlite3.DatabaseError('Backup failed integrity check')
            os.replace(temp, target)
            for old in sorted(directory.glob('paper_trading.db.*.bak'), reverse=True)[50:]:
                old.unlink()
        finally:
            temp.unlink(missing_ok=True)

    # ---- Safety gates ------------------------------------------------------

    async def _all_safety_gates_pass(self) -> bool:
        if not upstox_client._api_client:
            await upstox_client.initialize()
        if not upstox_client.auth_valid:
            vr = await upstox_client.verify_authentication()
            if not vr.get("success"):
                self.state_reason = f"Upstox auth: {vr.get('message', 'unknown')}"
                return False

        from app.data.market_stream import nse_stream
        from app.engine.quote_safety import fresh
        if not any(fresh(tick.exchange_ts, STALE_THRESHOLD_S) for tick in nse_stream.latest.values()):
            quotes = await upstox_client.get_market_quotes(SCAN_SYMBOLS[:3])
            if not any(fresh(quote.get('exchange_timestamp'), STALE_THRESHOLD_S) for quote in quotes.values()):
                self.state_reason = 'No recent NSE exchange timestamps'
                return False

        if settings.MAX_POSITION_SIZE_PERCENT <= 0:
            self.state_reason = "Risk limits disabled"
            return False

        return True

    # ---- Pre-open warm-up --------------------------------------------------

    async def _pre_open_warmup(self) -> None:
        logger.info("🔥 Pre-open warm-up — verifying auth & connectivity")
        if not upstox_client._api_client:
            await upstox_client.initialize()
        await upstox_client.verify_authentication()

        # Establish WebSocket (idempotent — no-op if already connected)
        ws_ok = await upstox_client.ensure_websocket(SCAN_SYMBOLS)
        if ws_ok:
            logger.info("📡 WebSocket connected during pre-open warmup")

        quotes = await upstox_client.get_market_quotes(SCAN_SYMBOLS[:3])
        if quotes:
            logger.info("✅ Pre-open warm-up complete: %d quotes seeded", len(quotes))
        else:
            logger.warning("⚠️  Pre-open warm-up: no quotes returned")

    # ---- After-market analysis ---------------------------------------------

    async def _after_market_analysis(self, now: datetime) -> None:
        if self.last_daily_report and (now - self.last_daily_report) < timedelta(hours=1):
            return
        logger.info("📊 After-market analysis starting…")

        try:
            from app.engine.reporting import daily_report
            report = await daily_report.generate()
            self._after_market_results = report
            logger.info(
                "📊 After-market analysis complete — P&L=₹%.2f, %d trades, benchmark=%.2f%%",
                report.get("net_pnl_today", 0),
                len(report.get("trades_today", [])),
                report.get("benchmark_return_pct", 0),
            )
        except Exception:
            logger.exception("After-market analysis failed")

        # Also generate crypto daily report
        try:
            from app.engine.crypto_reports import crypto_daily_report
            crypto_report = await crypto_daily_report.generate()
            self._crypto_report_results = crypto_report
            logger.info(
                "📊 Crypto report — P&L=$%.2f, %d trades",
                crypto_report.get("net_pnl_today", 0),
                len(crypto_report.get("trades_today", [])),
            )
        except Exception:
            logger.exception("Crypto daily report failed")

        self.last_daily_report = now

    # ---- Helpers -----------------------------------------------------------

    def _pause(self, reason: str, *, stop_trader: bool = False) -> None:
        if self.state != "paused":
            logger.warning("⏸️  Pausing autonomous trading: %s", reason)
            self.state = "paused"
            self.state_reason = reason
        if stop_trader and self.trader.running:
            self.trader.stop()

    # ---- Crypto trader management ------------------------------------------

    async def _run_crypto_trader(self) -> None:
        """Start the crypto auto-trader.  Runs 24/7 — independent of NSE calendar.
        
        Auto-recovers from crashes: if run() raises an unhandled exception,
        the task sleeps 5 s and restarts automatically.
        """
        from app.engine.crypto_auto_trader import crypto_auto_trader
        logger.info("🤖 Crypto auto-trader task started")
        while self._running and self.crypto_autonomous_enabled:
            try:
                await crypto_auto_trader.run()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Crypto auto-trader crashed — restarting in 5 s")
                if crypto_auto_trader.running:
                    crypto_auto_trader.stop()
                await asyncio.sleep(5)
                continue
            if not self.crypto_autonomous_enabled:
                break
            await asyncio.sleep(1)
        if crypto_auto_trader.running:
            crypto_auto_trader.stop()
        logger.info("Crypto auto-trader task stopped")

    # ---- Status ------------------------------------------------------------

    def get_status(self) -> Dict[str, Any]:
        ms = market_status()
        from app.engine.crypto_auto_trader import crypto_auto_trader
        return {
            "scheduler_state": self.state,
            "state_reason": self.state_reason,
            "autonomous_enabled": self.autonomous_enabled,
            "crypto_autonomous_enabled": self.crypto_autonomous_enabled,
            "autonomous_persisted": self._load_autonomous_state()[0],
            "trader_running": self.trader.running,
            "trader_paused": self.trader.paused,
            "trader_scan_count": self.trader.scan_count,
            "trader_trades_placed": self.trader.trades_placed,
            "crypto_trader": crypto_auto_trader.get_status(),
            "last_health_check": self.last_health_check.isoformat() if self.last_health_check else None,
            "last_error": self.last_error,
            "consecutive_failures": self.consecutive_failures,
            "uptime_seconds": self.uptime_seconds,
            "keep_awake": self.keep_awake_enabled,
            "market_status": ms,
            "data_mode": get_data_mode(),
            "upstox_connected": upstox_client.ws_connected if upstox_client._api_client else False,
            "upstox_auth_valid": upstox_client.auth_valid,
            "stale": upstox_client.is_stale(STALE_THRESHOLD_S),
        }


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
scheduler = TradingScheduler()
