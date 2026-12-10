"""Independent NSE-only data and execution worker; never starts the trading backend."""
import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import gzip
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import time

import httpx
import psutil

from app.core.keychain import get_analytics_token
from app.core.market_calendar import is_market_open
from app.engine.quote_safety import exchange_epoch
from app.intel.learning import connect
from app.intel.model_paper import ModelPaper
from app.intel.paper_market import NSE, UNIT
from app.intel.quote_schedule import QuoteSchedule

ROOT = Path(__file__).resolve().parents[3]
BASE = 'https://api.upstox.com'
MASTER = 'https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz'


@dataclass(frozen=True)
class Quote:
    epoch: float
    bid: float
    ask: float
    depth: float
    turnover: float


def instruments(rows):
    result, seen = {}, set()
    for r in rows:
        isin, symbol = r.get('isin', ''), r.get('trading_symbol', '')
        key = r.get('instrument_key')
        if (r.get('segment') == 'NSE_EQ' and r.get('instrument_type') == 'EQ' and r.get('lot_size') == 1
                and isin.startswith(('INE', 'INF')) and symbol and key == f'NSE_EQ|{isin}' and isin not in seen):
            result[symbol + '.NS'] = key
            seen.add(isin)
    return result


def quotes(payload, keys, now, *, clock_skew=0):
    inverse = {key:symbol for symbol,key in keys.items()}
    result = {}
    for q in payload.values():
        symbol = inverse.get(q.get('instrument_token'))
        if not symbol:
            continue
        try:
            stamp = exchange_epoch(q['timestamp'])
            trade = exchange_epoch(q['last_trade_time'])
            if stamp is None or trade is None or not (-clock_skew <= now-stamp <= 15 and -clock_skew <= now-trade <= 60):
                continue
            if clock_skew:
                # Backdate conservatively: skew must never advance delayed eligibility.
                stamp = min(stamp - clock_skew, now)
                if now-stamp > 15 or now-(trade-clock_skew) > 60:
                    continue
            b, a = q['depth']['buy'][0], q['depth']['sell'][0]
            bid, ask = float(b['price']), float(a['price'])
            depth = min(bid*float(b['quantity']), ask*float(a['quantity']))
            turnover = float(q['last_price'])*float(q['volume'])
            if 0 < bid <= ask and min(float(b['quantity']), float(a['quantity']), depth, turnover) > 0 and all(map(math.isfinite,(bid,ask,depth,turnover))):
                result[symbol] = Quote(stamp,bid,ask,depth,turnover)
        except (TypeError, ValueError, KeyError, IndexError, OverflowError):
            continue
    return result


def candles(raw, symbol, now):
    result = []
    for row in raw:
        try:
            ts = exchange_epoch(row[0])
            if not ts or ts % 300 or ts + 300 > now or not is_market_open(datetime.fromtimestamp(ts, timezone.utc)):
                continue
            o,h,l,c,v = map(float,row[1:6])
            if all(map(math.isfinite,(o,h,l,c,v))) and 0 < l <= min(o,c) <= max(o,c) <= h and v >= 0:
                result.append(('nse',symbol,int(ts),o,h,l,c,v,'upstox_v3'))
        except (TypeError, ValueError, IndexError, OverflowError):
            continue
    return result


def seed(home, source):
    """Read-only import of provider bars, never import or replay prior forecasts."""
    if not source.is_file():
        raise ValueError('Seed database does not exist')
    with closing(connect(home)) as db, db:
        db.execute('attach database ? as seed', (source.resolve().as_uri()+'?mode=ro',))
        db.execute("insert or ignore into bars select * from seed.bars where market='nse' and source='upstox_v3'")


class Worker:
    def __init__(self, home, ml_python, entries=False):
        self.home = home
        self.ml_python = ml_python
        self.entries = entries
        self.client = httpx.Client(timeout=8, trust_env=False)
        self.master = {}
        self.universe_at = 0
        self.cohort = {}
        self.cursor = 0
        self.last_history = {}
        self.history_turn = 0
        self.book = ModelPaper(home/'nse_model_paper.sqlite3',home/'learning.db',NSE)
        self.next_screen = self.next_candle = self.next_eval = 0
        marker = home / 'last-training'
        self.next_train = marker.stat().st_mtime + 86400 if marker.exists() else 0
        self.child = None
        self.child_kind = None
        self.job_status = {}
        self.metrics = dict(bulk_calls=0, candle_calls=0, failures=0, fresh_quotes=0)
        self.cycle_seen = set()
        self.previous_scan_quotes = 0
        self.execution_schedule = QuoteSchedule()

    def request(self, path, token, params=None):
        response = self.client.get(BASE+path, params=params, headers={'Authorization': f'Bearer {token}'})
        response.raise_for_status()
        payload = response.json()
        if payload.get('status') != 'success':
            raise ValueError('Market data unavailable')
        return payload['data']

    def refresh(self, now):
        if self.master and now - self.universe_at < 86400:
            return
        response = self.client.get(MASTER)
        response.raise_for_status()
        data = instruments(json.loads(gzip.decompress(response.content)))
        if not data:
            raise ValueError('No eligible cash instruments in metadata')
        self.master = data
        self.universe_at = now

    def quote_batch(self, symbols, token, *, clock_skew=0):
        keys = {s:self.master[s] for s in symbols if s in self.master}
        if not keys:
            return {}
        self.metrics['bulk_calls'] += 1
        data = self.request('/v3/market-quote/quotes',token,{'instrument_key':','.join(keys.values())})
        return quotes(data,keys,time.time(),clock_skew=clock_skew)

    def cycle(self, now, token):
        self.refresh(now)
        # Small execution batch is separate from rotating discovery and always includes held symbols.
        with closing(sqlite3.connect(self.home/'learning.db')) as db:
            recent = {s for s, in db.execute('select distinct symbol from paper_publications where published>=?',
                                           (now-120,))} if db.execute("select 1 from sqlite_master where name='paper_publications'").fetchone() else set()
            latest = dict(db.execute("select symbol,max(ts) from bars where market='nse' group by symbol"))
        held = self.book.held()
        live = {}
        served = 0
        try:
            for batch in self.execution_schedule.plan(held, recent):
                live.update(self.quote_batch(batch, token))
                served += len(batch)
        finally:
            # A failed candidate request must not discard valid held-position quotes.
            self.metrics.update(fresh_quotes=len(live), execution_requested=served,
                                execution_backlog=max(0, len(held | recent) - served),
                                held_without_quote=len(held - live.keys()))
            self.book.step(live,time.time(),entries=self.entries)
        if now >= self.next_screen:
            self.next_screen = now+20
            symbols = list(self.master)
            batch = symbols[self.cursor:self.cursor+200]
            if self.cursor == 0:
                self.previous_scan_quotes = len(self.cycle_seen)
                self.cycle_seen.clear()
            self.cursor = 0 if self.cursor+200 >= len(symbols) else self.cursor+200
            broad = self.quote_batch(batch,token)
            self.cycle_seen.update(broad)
            for s,q in broad.items():
                if q.turnover >= NSE.min_turnover and q.depth >= NSE.lot/UNIT and q.ask <= q.bid*(1+NSE.max_spread):
                    self.cohort[s] = (now,q.turnover)
            self.cohort = dict(sorted(((s,x) for s,x in self.cohort.items() if now-x[0]<900),
                                      key=lambda x:(x[1][1],x[0]),reverse=True)[:32])
        if now >= self.next_candle:
            self.next_candle = now+20
            warm = sorted((s for s in latest if s in self.master),
                          key=lambda s:(latest[s],s),reverse=True)[:16]
            options = (set(warm)|set(self.cohort)|held) & self.master.keys()
            eligible = [s for s in options if now-self.last_history.get(s,0)>=240]
            if eligible:
                # Reserve every fourth request for new symbols, without starving live contexts.
                expand = self.history_turn % 4 == 0
                self.history_turn += 1
                s = min(eligible,key=lambda s:(s not in held,
                        bool(latest.get(s)) == expand,
                        self.last_history.get(s,0), -self.cohort.get(s,(0,0))[1],s))
                self.last_history[s] = now
                key = self.master[s]
                if not latest.get(s) or now-latest[s] > 6*86400:
                    today = datetime.fromtimestamp(now,timezone(timedelta(hours=5,minutes=30))).date()
                    start = today-timedelta(days=14)
                    path = f'/v3/historical-candle/{key}/minutes/5/{today}/{start}'
                else:
                    path = f'/v3/historical-candle/intraday/{key}/minutes/5'
                self.metrics['candle_calls'] += 1
                data = self.request(path,token)
                with closing(sqlite3.connect(self.home/'learning.db',timeout=5)) as db, db:
                    db.executemany('insert or ignore into bars values(?,?,?,?,?,?,?,?,?)',candles(data['candles'],s,time.time()))
        return live

    def schedule(self, now, opened):
        if self.child:
            rc = self.child.poll()
            if rc is None and now-self.child_started < 100:
                try:
                    if psutil.Process(self.child.pid).memory_info().rss <= 600*2**20:
                        return
                except psutil.NoSuchProcess:
                    return
            if rc is None:
                self.child.kill()
                rc = self.child.wait(timeout=5)
            self.job_status[self.child_kind] = dict(finished=now,exit_code=rc)
            if rc == 0 and self.child_kind == 'nse-train':
                (self.home/'last-training').touch()
            if rc == 11:  # The peer acquired the shared learner lock first.
                if self.child_kind == 'nse-evaluate':
                    self.next_eval = now+15
                else:
                    self.next_train = now+60
            elif rc not in (0,10):
                print(f'{self.child_kind} exited {rc}',flush=True)
            self.child = None
        # No parallel estimator fits; train outside the trading session, except first bootstrap if needed.
        trained = (self.home/'last-training').exists()
        if now >= self.next_train and (not opened or not trained):
            kind = 'nse-train'
            self.next_train = now+(86400 if trained else 900)
        elif opened and now >= self.next_eval:
            kind = 'nse-evaluate'
            self.next_eval = now+90
        else:
            return
        # The learner subprocess arbitrates using the shared exclusive lock.
        # A missing, failed or stale peer job must not block NSE indefinitely.
        env = {k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG','HF_HOME','PAPERTRADE_PEER_WORKER_LOCK') if k in os.environ}
        env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1',MKL_NUM_THREADS='1',HF_HUB_OFFLINE='1')
        # Share the existing learner's lock without running against its database.
        self.child = subprocess.Popen(['/usr/bin/nice','-n','12',str(self.ml_python),str(ROOT/'ml/continuous.py'),kind,str(self.home)],env=env)
        self.child_kind = kind
        self.child_started = now

    def run(self):
        token = get_analytics_token()
        if not token:
            raise RuntimeError('Read-only analytics token unavailable')
        with closing(connect(self.home)):
            pass
        while True:
            now = time.time()
            opened = is_market_open(datetime.fromtimestamp(now,timezone.utc))
            live = {}
            backoff = 0
            try:
                self.schedule(now,opened)
                if opened:
                    live = self.cycle(now,token)
                else:
                    self.book.step({},now,entries=False)
            except Exception as exc:
                self.metrics['failures'] += 1
                status = getattr(getattr(exc,'response',None),'status_code',None)
                backoff = 60 if status == 429 else 30
                print(f'NSE iteration unavailable: {type(exc).__name__} HTTP={status}',flush=True)
            report = self.book.report(live,time.time())
            report.update(directory_size_symbols=len(self.master), recent_scan_quotes=len(self.cycle_seen), last_completed_scan_quotes=self.previous_scan_quotes,
                          liquid_cohort=len(self.cohort), market_open=opened, entries_enabled=self.entries,
                          metrics=self.metrics, jobs=self.job_status, updated_at=time.time(),
                          worker_rss=psutil.Process().memory_info().rss,
                          cycle_seconds=time.time()-now)
            temporary = self.home/'status.tmp'
            temporary.write_text(json.dumps(report,allow_nan=False))
            temporary.replace(self.home/'status.json')
            time.sleep(backoff or (8 if opened else 30))


def main():
    import fcntl
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--home',type=Path,required=True)
    p.add_argument('--ml-python',type=Path,required=True)
    p.add_argument('--seed',type=Path)
    p.add_argument('--existing-worker-lock',type=Path,required=True)
    p.add_argument('--entries',action='store_true')
    args = p.parse_args()
    peer_lock = args.existing_worker_lock.resolve()
    if not peer_lock.is_file() or args.home.resolve() == peer_lock.parent:
        p.error('Use a separate NSE home and an existing peer worker lock')
    os.umask(0o077)
    args.home.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (args.home/'service.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        os.environ['PAPERTRADE_PEER_WORKER_LOCK'] = str(args.existing_worker_lock.resolve())
        if args.seed:
            seed(args.home,args.seed)
        worker = Worker(args.home,args.ml_python,args.entries)
        import signal
        def terminate(*_):
            raise SystemExit(0)
        signal.signal(signal.SIGTERM, terminate)
        try:
            worker.run()
        finally:
            if worker.child is not None and worker.child.poll() is None:
                worker.child.terminate()
            worker.client.close()


if __name__ == '__main__':
    main()
