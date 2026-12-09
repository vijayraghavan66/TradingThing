"""Feed genuine public OHLC into the existing learner; never write a paper ledger."""
import argparse
from contextlib import closing
import fcntl
import json
import math
from pathlib import Path
import sqlite3
import time

import httpx

from app.intel.marketwide import KRAKEN, spot_instruments
from app.data.kraken_provider import KRAKEN_SYMBOLS

STEP = 300


def roster(pairs, tickers):
    selected = spot_instruments(pairs, tickers)
    routes = {}
    for key, meta in pairs.items():
        symbol = meta.get('wsname', '')
        symbol = {'XBT/USD': 'BTC/USD', 'XDG/USD': 'DOGE/USD'}.get(symbol, symbol)
        if symbol in selected and meta.get('quote') == 'ZUSD' and meta.get('status') == 'online' and not meta.get('darkpool'):
            routes.setdefault(symbol, key)
    return {s: routes[s] for s in selected if s in routes and s not in KRAKEN_SYMBOLS}


def completed_rows(payload, symbol, now):
    series = [rows for key, rows in payload.items() if key != 'last']
    if len(series) != 1 or not isinstance(series[0], list):
        raise ValueError('Ambiguous Kraken OHLC response')
    for row in series[0]:
        try:
            ts = int(row[0])
            o, h, low, c, v = map(float, (row[1], row[2], row[3], row[4], row[6]))
            if (ts > 0 and ts % STEP == 0 and ts + STEP <= now
                    and all(map(math.isfinite, (o, h, low, c, v))) and 0 < low <= min(o,c) <= max(o,c) <= h and v >= 0):
                yield ('crypto', symbol, ts, o, h, low, c, v, 'kraken_ohlc')
        except (TypeError, ValueError, IndexError, OverflowError):
            continue


def request(client, endpoint, **params):
    response = client.get(KRAKEN + endpoint, params=params)
    response.raise_for_status()
    envelope = response.json()
    if envelope.get('error') or not isinstance(envelope.get('result'), dict):
        raise ValueError('Kraken public data unavailable')
    return envelope['result']


def collect(db, client, status, limit):
    pairs = {}
    refresh = 0
    error_count = 0
    last = {}
    while True:
        now = time.time()
        next_sleep = 6
        try:
            if now >= refresh:
                pairs = dict(list(roster(request(client, 'AssetPairs'), request(client, 'Ticker')).items())[:limit])
                refresh = now + 3600
            active = sorted(pairs, key=lambda s: (last.get(s, 0), s))
            if active and now - last.get(active[0], 0) >= STEP:
                s = active[0]
                cursor = db.execute("select max(ts) from bars where market='crypto' and symbol=?", (s,)).fetchone()[0]
                payload = request(client, 'OHLC', pair=pairs[s], interval=5, since=cursor or int(now)-60*3600)
                with db:
                    db.executemany('insert or ignore into bars values(?,?,?,?,?,?,?,?,?)', completed_rows(payload, s, time.time()))
                last[s] = time.time()
        except (httpx.HTTPError, sqlite3.OperationalError, ValueError, KeyError) as exc:
            error_count += 1
            next_sleep = 60
            print(f'Kraken coverage deferred: {type(exc).__name__}', flush=True)
        tmp = status.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(updated_at=time.time(), selected=len(pairs), polled=len(set(last) & pairs.keys()), errors=error_count)))
        tmp.replace(status)
        time.sleep(next_sleep)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=32, choices=range(1, 33), metavar='1..32')
    args = parser.parse_args()
    source = args.home / 'learning.db'
    if not source.is_file() or not (args.home / 'worker.lock').is_file():
        parser.error('Use the existing Kraken learning directory')
    import os
    os.umask(0o077)
    with (args.home / 'kraken-coverage.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=rw', uri=True, timeout=5)) as db, httpx.Client(timeout=8, trust_env=False) as client:
            if db.execute("select 1 from bars where market='crypto' limit 1").fetchone() is None:
                parser.error('No existing Kraken learning data')
            collect(db, client, args.home / 'kraken-coverage.json', args.limit)


if __name__ == '__main__':
    main()
