"""Persistent learning supervisor. Only reads market data; owns a separate research store."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import signal
import sqlite3
import time

import psutil

from app.core.logging import get_logger

LOG = get_logger(__name__)
ROOT = Path(__file__).resolve().parents[3]
HOME = Path(os.getenv('PAPERTRADE_LEARNING_DIR', ROOT / 'ml' / 'artifacts' / 'continuous'))
STEP = 300


def connect(home):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(home / 'learning.db', timeout=5)
    db.execute('pragma journal_mode=wal')
    db.executescript('''
        create table if not exists bars(market text, symbol text, ts integer, o real, h real, l real, c real, v real, source text,
                                      primary key(market,symbol,ts));
        create table if not exists jobs(kind text primary key, started integer, finished integer, status text);
        create table if not exists versions(version text primary key, model text, market text, created integer, metadata text);
        create table if not exists predictions(version text, market text, symbol text, ts integer, target integer,
            expected real, decision text, rationale text, actual real, primary key(version,symbol,ts));
    ''')
    return db


def normalize(frame, market, symbol, now):
    from app.core.market_calendar import is_market_open
    from app.engine.quote_safety import exchange_epoch
    result = []
    for row in frame.itertuples():
        try:
            ts = exchange_epoch(str(getattr(row, 'timestamp', row.Index)))
            if ts is None or ts % STEP or ts + STEP > now:
                continue
            if market == 'nse' and not is_market_open(datetime.fromtimestamp(ts, timezone.utc)):
                continue
            o, h, l, c, v = map(float, (row.open, row.high, row.low, row.close, row.volume))
            if all(map(math.isfinite, (o,h,l,c,v))) and 0 < l <= min(o,c) <= max(o,c) <= h and v >= 0:
                result.append((market, symbol, int(ts), o, h, l, c, v,
                               'upstox_v3' if market == 'nse' else 'kraken_ohlc'))
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
    return result


def store(rows, now, *, home=None):
    from contextlib import closing
    with closing(connect(home or HOME)) as db, db:
        db.executemany('insert or ignore into bars values(?,?,?,?,?,?,?,?,?)', rows)
        db.execute('delete from bars where ts < ?', (now - 180 * 86400,))
        # Preserve forecast/version history independently of raw candle retention.


def latest_candle(market, symbol):
    from contextlib import closing
    with closing(connect(HOME)) as db:
        return db.execute('select max(ts) from bars where market=? and symbol=?', (market, symbol)).fetchone()[0]


async def collect():
    from app.data import upstox_client
    from app.data.kraken_provider import DISPLAY_SYMBOLS, kraken_client
    from app.engine.auto_trader import SCAN_SYMBOLS
    from zoneinfo import ZoneInfo
    symbols = [('crypto', s) for s in DISPLAY_SYMBOLS] + [('nse', s) for s in SCAN_SYMBOLS]
    while True:
        for market, symbol in symbols:
            now = datetime.now(timezone.utc)
            try:
                cursor = await asyncio.to_thread(latest_candle, market, symbol)
                start = datetime.fromtimestamp(cursor, timezone.utc) if cursor else now - timedelta(days=3 if market == 'crypto' else 7)
                if market == 'crypto':
                    frame = await kraken_client.get_historical(symbol, start, now, interval=5)
                else:
                    ist_zone = ZoneInfo('Asia/Kolkata')
                    frame = await upstox_client.get_historical_candles(symbol, start.astimezone(ist_zone), now.astimezone(ist_zone), '5minutes')
                rows = await asyncio.to_thread(normalize, frame, market, symbol, now.timestamp())
                if rows:
                    await asyncio.to_thread(store, rows, int(now.timestamp()))
                else:
                    LOG.warning('No complete learning candles for %s %s', market, symbol)
            except Exception:
                LOG.exception('Learning history collection failed for %s %s', market, symbol)
            # One request at a time; the operational feeds own their own connections.
            await asyncio.sleep(5)
        await asyncio.sleep(900)


SCHEDULE = {'evaluate': 3600, 'train': 86400, 'compare': 7 * 86400}


def interval(kind):
    default = 300 if kind == 'evaluate' and os.getenv('PAPERTRADE_MODEL_PAPER') == '1' else SCHEDULE[kind]
    return max(60, int(os.getenv(f'PAPERTRADE_LEARN_{kind.upper()}_SECONDS', default)))


def state():
    from contextlib import closing
    if not (HOME / 'learning.db').is_file():
        return {'state': 'initializing'}
    with closing(connect(HOME)) as db:
        jobs = {k: dict(started=s, finished=f, status=v, next_at=(f or s) + interval(k))
                for k,s,f,v in db.execute('select * from jobs')}
        versions = [dict(version=v, model=m, market=mk, created=t, **json.loads(meta))
                    for v,m,mk,t,meta in db.execute('select * from versions order by created desc limit 24')]
        comparison = HOME / 'comparison.json'
        return dict(state='experimental_only', jobs=jobs, intervals_s={k:interval(k) for k in SCHEDULE},
                    comparison=json.loads(comparison.read_text()) if comparison.is_file() else None,
                    samples=dict(db.execute('select market,count(*) from bars group by market')),
                    predictions=db.execute('select count(*) from predictions').fetchone()[0], versions=versions,
                    recent_predictions=[dict(zip(('version','market','symbol','ts','target','expected_return','decision','rationale','realized_return'), row))
                                        for row in db.execute('select * from predictions order by ts desc limit 20')])


def record(kind, started, finished, status):
    from contextlib import closing
    with closing(connect(HOME)) as db, db:
        db.execute('insert or replace into jobs values(?,?,?,?)', (kind,started,finished,status))


async def run_worker(kind):
    py = ROOT / 'ml' / '.venv' / 'bin' / 'python'
    start = int(time.time())
    if not py.is_file():
        await asyncio.to_thread(record, kind, start, start, 'research environment unavailable')
        return
    env = {key: os.environ[key] for key in ('HOME', 'PATH', 'TMPDIR', 'LANG', 'HF_HOME') if key in os.environ}
    env.update(OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', VECLIB_MAXIMUM_THREADS='1',
               MKL_NUM_THREADS='1', HF_HUB_OFFLINE='1')
    log_path = HOME / 'worker.log'
    if log_path.exists() and log_path.stat().st_size > 1_000_000:
        log_path.replace(HOME / 'worker.previous.log')
    await asyncio.to_thread(record, kind, start, None, 'running')
    status = 'interrupted'
    deadline = time.monotonic() + 600
    p = None
    try:
        with log_path.open('a') as out:
            p = await asyncio.create_subprocess_exec('/usr/bin/nice', '-n', '10', str(py),
                    str(ROOT / 'ml' / 'continuous.py'), kind, str(HOME),
                    stdout=out, stderr=out, env=env, start_new_session=True)
            proc = psutil.Process(p.pid)
            while p.returncode is None:
                try:
                    await asyncio.wait_for(p.wait(), 1)
                except asyncio.TimeoutError:
                    try:
                        if proc.memory_info().rss > 768 * 2**20 or time.monotonic() > deadline:
                            status = 'resource limit exceeded'
                            break
                    except psutil.NoSuchProcess:
                        break
            if status == 'interrupted' and p.returncode is not None:
                status = {0: 'complete', 10: 'waiting for sufficient new labels', 11: 'previous worker still active'}.get(p.returncode, f'failed ({p.returncode})')
    finally:
        if p is not None and p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await p.wait()
        await asyncio.to_thread(record, kind, start, int(time.time()), status)


async def schedule():
    from app.core.market_calendar import is_market_open
    from contextlib import closing
    def due():
        with closing(connect(HOME)) as db:
            return {k:(f or s) for k,s,f,_ in db.execute('select * from jobs')}
    while True:
        try:
            last = await asyncio.to_thread(due)
            now = time.time()
            for kind in ('train','evaluate','compare'):
                if now - last.get(kind,0) >= interval(kind) and (kind != 'train' or not is_market_open()):
                    await run_worker(kind)
        except Exception:
            LOG.exception('Continuous learning scheduler failed; will retry')
        await asyncio.sleep(60)
