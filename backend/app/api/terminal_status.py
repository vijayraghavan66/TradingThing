"""Lightweight status projection; observations never start or stop an engine."""
import asyncio
from collections import deque
from contextlib import closing
from datetime import datetime, timezone
import shutil
import sqlite3
import subprocess
import time

from fastapi import APIRouter
import psutil
from sqlalchemy import text

from app.core.logging import get_logger
from app.data.market_stream import nse_stream, crypto_stream
from app.models.base import AsyncSessionLocal

router = APIRouter()
logger = get_logger(__name__)
started = time.monotonic()
readings = deque(maxlen=60)
processes = {}


def probe():
    import http.client
    result = {}
    for name, port in {'Backend': 8001, 'Frontend': 3000, 'Ollama': 11434}.items():
        pid = None
        if name == 'Backend':
            import os
            pid = os.getpid()
        else:
            try:
                executable = shutil.which('lsof') or '/usr/sbin/lsof'
                response = subprocess.run([executable,'-nP',f'-iTCP:{port}','-sTCP:LISTEN','-t'], capture_output=True, text=True, timeout=1.5)
                pids = set(response.stdout.split())
                pid = int(pids.pop()) if len(pids)==1 else None
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass
        if pid is not None:
            try:
                proc = processes.get(name)
                if proc is None or proc.pid != pid or not proc.is_running():
                    proc = processes[name] = psutil.Process(pid)
                result[name] = dict(pid=pid, cpu_pct=proc.cpu_percent(), rss_mib=round(proc.memory_info().rss/2**20,2), threads=proc.num_threads(), uptime_seconds=round(time.time()-proc.create_time()))
            except (psutil.Error, OSError):
                pass
        if name != 'Backend':
            try:
                with closing(http.client.HTTPConnection('127.0.0.1',port,timeout=1)) as conn:
                    conn.request('GET','/api/version' if name=='Ollama' else '/')
                    result.setdefault(name,{})['http_ok'] = conn.getresponse().status == 200
            except (OSError, http.client.HTTPException):
                result.setdefault(name,{})['http_ok'] = False
    return dict(at=datetime.now(timezone.utc).isoformat(), processes=result, swap_mib=round(psutil.swap_memory().used/2**20,2))


async def sample_resources():
    while True:
        try:
            readings.append(await asyncio.to_thread(probe))
        except Exception:
            logger.exception('Resource sample failed')
        await asyncio.sleep(15)


def feed(stream, connected, closed=False):
    from app.engine.quote_safety import fresh
    from math import isfinite
    ticks = [t for t in stream.latest.values() if t.exchange_ts and isfinite(t.price) and t.price > 0]
    current = [t for t in ticks if fresh(t.exchange_ts,60)]
    last = max(ticks,key=lambda t:t.ingest_ts,default=None)
    m = stream.metrics
    state = 'Market closed' if closed else 'Receiving' if current else 'Stale' if connected or ticks else 'Disconnected'
    return dict(state=state, detail='Freshness is based on exchange time, not socket state.', last=last.exchange_ts if last else None, metrics={
        'Socket connected':connected,'Fresh symbols':len(current),'Last source':last.source if last else None,
        'Ingested events (session)':m.ticks_ingested,'Dropped subscriber events':m.ticks_dropped,'Subscribers':m.subscribers,
        'Recent ingestion rate (events/s)':round(m.ticks_per_second,2) if current and time.monotonic()-m.last_tick_ts<=5 else 0})


@router.get('/terminal-status')
async def terminal_status():
    from app.engine.scheduler import scheduler
    from app.data import upstox_client
    from app.data.kraken_provider import kraken_client
    from app.api.intel import _runners, _tasks
    from app.config import settings

    s = scheduler.get_status()
    c = s['crypto_trader']
    opened = s['market_status']['is_open']
    current = readings[-1] if readings else {}
    resources = current.get('processes',{})
    components = {}
    for label in ('Backend','Frontend','Ollama'):
        process = resources.get(label,{})
        ok = True if label=='Backend' else process.get('http_ok')
        components[label] = dict(state='Running' if ok else 'Unavailable' if ok is False else 'Checking', detail='Local HTTP check. RSS values are per process, not additive unified memory.', last=current.get('at'),metrics=process)
    components['Upstox'] = feed(nse_stream,upstox_client.ws_connected,not opened)
    components['Upstox']['metrics']['Authentication verified'] = upstox_client.auth_valid
    components['Kraken'] = feed(crypto_stream,kraken_client.ws_connected)
    components['NSE operational'] = dict(state='Disabled' if not s['autonomous_enabled'] else 'Waiting for market' if not opened else 'Scanning' if s['trader_running'] and not s['trader_paused'] else 'Paused', detail=s.get('state_reason') or 'Operational paper book.',metrics={'Scans':s['trader_scan_count'],'Fills (session)':s['trader_trades_placed']})
    components['Crypto operational'] = dict(state='Disabled' if not s['crypto_autonomous_enabled'] else 'Scanning' if c['running'] and not c['paused'] else 'Paused', detail='Independent operational paper book.',last=c['last_scan'],metrics={'Scans':c['scan_count'],'Fills (session)':c['trades_placed']})
    for i,market in enumerate(('nse','crypto')):
        runner = _runners.get(market)
        running = bool(runner and len(_tasks)>i and not _tasks[i].done())
        events = runner.events if runner else 0
        components[f'{market.upper()} experimental'] = dict(state=('Waiting for market' if market=='nse' and not opened else 'Running' if events else 'Waiting for data') if running else 'Stopped', detail='Isolated shadow portfolios; running does not imply candidate warm-up has completed.',metrics={'Accepted events':events})
    monitors = {t.get_name() for t in asyncio.all_tasks()}
    components['Risk worker'] = dict(state='Running' if {'nse-operational-risk','crypto-operational-risk','operational-entry-protection'} <= monitors else 'Degraded',detail='Monitors configured stops and targets and persistent daily-loss and drawdown limits. Zero stop/target means not configured.',metrics={f'{m} {k} (%)':getattr(settings,f'{m}_{k}_PERCENT') for m in ('NSE','CRYPTO') for k in ('STOP_LOSS','TAKE_PROFIT')})
    components['Scheduler'] = dict(state=s['scheduler_state'],detail=s.get('state_reason') or 'Local session scheduler.',last=s['last_health_check'],metrics={'Uptime (s)':s['uptime_seconds'],'Keep awake':s['keep_awake'],'Consecutive failures':s['consecutive_failures']})
    from app.intel.learning import state as learning_state
    try:
        async with asyncio.timeout(1):
            learning = await asyncio.to_thread(learning_state)
    except (TimeoutError, OSError, ValueError, sqlite3.Error):
        learning = {'state': 'Unavailable'}
    jobs = learning.get('jobs', {})
    train = jobs.get('train', {})
    components['ML models'] = dict(state='Experimental only' if learning.get('state') == 'experimental_only' else learning['state'],
        detail='Versioned research forecasts only. The operational executors do not consume these models.',
        last=train.get('finished'), metrics={'Training': train.get('status', 'Waiting'),
            'Next training due (UTC)': datetime.fromtimestamp(train['next_at'], timezone.utc).isoformat() if 'next_at' in train else None,
            'NSE samples': learning.get('samples', {}).get('nse', 0), 'Crypto samples': learning.get('samples', {}).get('crypto', 0),
            'Predictions': learning.get('predictions', 0), 'Recent model versions': len(learning.get('versions', []))})
    components['SSE stream'] = dict(state='Available',detail='Subscription counters are backend market fan-out counts, including internal consumers.',metrics={'NSE subscriptions':nse_stream.metrics.subscribers,'Crypto subscriptions':crypto_stream.metrics.subscribers})
    try:
        async with asyncio.timeout(1):
            async with AsyncSessionLocal() as db:
                await db.execute(text('SELECT 1'))
                from sqlalchemy import select
                from app.engine.entry_protection import OperationalRisk
                from app.models.portfolio import Portfolio
                from app.models.crypto_portfolio import CryptoPortfolio
                for market, portfolio in (('nse', Portfolio), ('crypto', CryptoPortfolio)):
                    pid = await db.scalar(select(portfolio.id).where(portfolio.is_active.is_(True)))
                    state = await db.get(OperationalRisk, (market, pid)) if pid is not None else None
                    components['Risk worker']['metrics'][f'{market.upper()} entry protection'] = (
                        'Drawdown locked' if state and state.drawdown_locked else
                        'Daily loss locked pending next fresh session/day' if state and state.day_locked else
                        f'Sampled for {state.day}' if state else 'Waiting for first valid valuation')

        components['Database'] = dict(state='Reachable',detail='Operational SQLite read probe succeeded. This is not a full integrity scan.')
    except Exception:
        components['Database'] = dict(state='Unavailable',detail='Operational SQLite read probe failed or timed out.')
    return dict(uptime_seconds=round(time.monotonic()-started), components=components, resources=list(readings))
