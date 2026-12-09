"""Additive Upstox candle collector. No learner, publication, or ledger writes."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta
import gzip
import json
import os
from pathlib import Path
import sqlite3
import time
from zoneinfo import ZoneInfo

import fcntl
import httpx

from app.intel.nse_model_worker import BASE, MASTER, NSE, UNIT, candles, instruments, quotes
from app.core.keychain import get_analytics_token
from app.core.market_calendar import is_market_open

IST = ZoneInfo('Asia/Kolkata')
ETF = {'NIFTYBEES.NS': 'equity', 'GOLDBEES.NS': 'gold', 'SILVERBEES.NS': 'silver',
       'BANKBEES.NS': 'sector_bank', 'ITBEES.NS': 'sector_it', 'PHARMABEES.NS': 'sector_pharma'}
STEP = 300


def ranked(observations, limit):
    """Reserve research slots for representative ETFs, but only when liquid."""
    eligible = {s: q for s, q in observations.items() if q.turnover >= NSE.min_turnover
                and q.depth >= NSE.lot / UNIT and q.ask <= q.bid * (1 + NSE.max_spread)}
    priority = sorted(ETF.keys() & eligible.keys())
    priority.extend(sorted(eligible.keys() - ETF.keys(), key=lambda s: (-eligible[s].turnover, s)))
    return priority[:limit]


def store(db, rows):
    # The live worker uses the same provider, interval, schema and insert policy.
    # Never overwrite previously observed bars, prune history or initialize a new store here.
    with db:
        return db.executemany('insert or ignore into bars values(?,?,?,?,?,?,?,?,?)', rows).rowcount


class Collector:
    def __init__(self, home, client, limit, interval):
        self.home, self.client = home, client
        self.limit, self.interval = limit, interval
        self.directory, self.observed = {}, {}
        self.cohort, self.cursor = [], 0
        self.day, self.last_poll = None, {}
        self.backfilled = set()
        self.last_intraday = {}
        self.counts = dict(quotes=0, candles=0, inserted=0, empty=0, rate_limited=0, errors=0)
        self.last_ms = None
        self.cooldown = 0

    def get(self, path, token, params=None):
        reply = self.client.get(BASE + path, params=params, headers={'Authorization': 'Bearer ' + token})
        reply.raise_for_status()
        payload = reply.json()
        if payload.get('status') != 'success':
            raise ValueError('Upstox data unavailable')
        return payload['data']

    def tick(self, db, now, token):
        local = datetime.fromtimestamp(now, IST)
        if local.date() != self.day:
            reply = self.client.get(MASTER)
            reply.raise_for_status()
            self.directory = instruments(json.loads(gzip.decompress(reply.content)))
            if not self.directory:
                raise ValueError('Empty official instrument directory')
            self.day, self.cursor = local.date(), 0
            self.observed.clear()
            self.last_poll.clear()
            self.last_intraday.clear()
            cutoff = int(datetime.combine(self.day - timedelta(days=20), datetime.min.time(), IST).timestamp())
            self.backfilled = {s for s, in db.execute("select symbol from bars where market='nse' "
                                "and source='upstox_v3' group by symbol having min(ts) <= ?", (cutoff,))}
            saved = self.home / 'coverage-status.json'
            self.cohort = [s for s in json.loads(saved.read_text()).get('cohort', [])
                           if s in self.directory][:self.limit] if saved.is_file() else []
            return
        if is_market_open(local) and self.cursor < len(self.directory):
            # Complete one bounded daily liquidity sweep; no permanent quote subscription.
            symbols = list(self.directory)[self.cursor:self.cursor + 240]
            keys = {s: self.directory[s] for s in symbols}
            self.counts['quotes'] += 1
            payload = self.get('/v3/market-quote/quotes', token, {'instrument_key': ','.join(keys.values())})
            self.observed.update(quotes(payload, keys, time.time()))
            self.cursor += len(symbols)
            self.cohort = ranked(self.observed, self.limit)
            return
        opened = is_market_open(local)
        backfill = [s for s in self.cohort if s not in self.backfilled and now - self.last_poll.get(s, 0) >= STEP]
        intraday = [s for s in self.cohort if opened and now - self.last_intraday.get(s, 0) >= STEP]
        # Upstox historical responses need not contain the current session. Interleave
        # backfill with live refresh, and refresh known/seeded names even during setup.
        # Keep the 50-name live pass below the freshness window even during
        # backfill at the accelerated cadence; use spare slots off-session.
        if backfill and (not intraday or self.counts['candles'] % 5 == 0):
            symbol = min(backfill, key=lambda s: self.last_poll.get(s, 0))
            self.last_poll[symbol] = now
            key = self.directory[symbol]
            path = f'/v3/historical-candle/{key}/minutes/5/{self.day}/{self.day-timedelta(days=28)}'
            historical = True
        elif intraday:
            symbol = min(intraday, key=lambda s: self.last_intraday.get(s, 0))
            self.last_intraday[symbol] = now
            key = self.directory[symbol]
            path = f'/v3/historical-candle/intraday/{key}/minutes/5'
            historical = False
        else:
            return
        self.counts['candles'] += 1
        rows = candles(self.get(path, token)['candles'], symbol, time.time())
        if rows:
            self.counts['inserted'] += store(db, rows)
            if historical:
                self.backfilled.add(symbol)
        else:
            self.counts['empty'] += 1

    def report(self, db, now):
        summary = {}
        for s in self.cohort:
            count, latest = db.execute("select count(*),max(ts) from bars where market='nse' and symbol=? and source='upstox_v3'", (s,)).fetchone()
            summary[s] = dict(bars=count, latest=latest, asset=ETF.get(s), fresh=latest is not None and 0 <= now-latest <= 900)
        tmp = self.home / 'coverage-status.tmp'
        tmp.write_text(json.dumps(dict(updated_at=now, cohort=self.cohort, history=summary, target=self.limit,
                                      requests=self.counts, cycle_ms=self.last_ms, cooldown_until=self.cooldown)))
        tmp.replace(self.home / 'coverage-status.json')

    def run(self, db, token):
        while True:
            now = time.time()
            started = time.monotonic()
            if now >= self.cooldown:
                try:
                    self.tick(db, now, token)
                except (httpx.HTTPError, sqlite3.OperationalError, ValueError, KeyError) as exc:
                    response = getattr(exc, 'response', None)
                    status = response.status_code if response is not None else None
                    self.counts['errors'] += 1
                    delay = 300 if status == 429 else 60
                    if status == 429:
                        retry = response.headers.get('Retry-After', '')
                        if retry.isascii() and retry.isdecimal() and len(retry) < 10:
                            delay = max(delay, int(retry))
                    self.cooldown = time.time() + delay
                    self.counts['rate_limited'] += int(status == 429)
                    print(f'Coverage iteration deferred: {type(exc).__name__} HTTP={status}', flush=True)
            self.last_ms = round((time.monotonic()-started)*1000, 1)
            self.report(db, time.time())
            time.sleep(self.interval)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--home', required=True, type=Path)
    p.add_argument('--tier', type=int, choices=(50, 100, 200), default=50)
    p.add_argument('--interval', type=float, default=12)
    args = p.parse_args()
    if not 2.5 <= args.interval <= 60:
        p.error('Use 2.5–60 seconds between requests; one request per iteration')
    if not (args.home / 'service.lock').is_file() or not (args.home / 'learning.db').is_file():
        p.error('Use an existing NSE-only learning home')
    os.umask(0o077)
    token = get_analytics_token()
    if not token:
        raise RuntimeError('Upstox Analytics access unavailable')
    with (args.home / 'coverage.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with httpx.Client(timeout=8, trust_env=False) as client, closing(sqlite3.connect((args.home/'learning.db').resolve().as_uri()+'?mode=rw', uri=True,timeout=3)) as db:
            Collector(args.home, client, args.tier, args.interval).run(db, token)


if __name__ == '__main__':
    main()
