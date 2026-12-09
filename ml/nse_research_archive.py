"""Serial Upstox research backfill into a dedicated, private SQLite archive."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import gzip
import json
import os
from pathlib import Path
import sqlite3
import time
from urllib.parse import quote

import httpx
from app.core.keychain import get_analytics_token
from app.intel.nse_model_worker import BASE, MASTER, candles, instruments

IST = ZoneInfo('Asia/Kolkata')


def collect(db, client, token, symbols, start, stop):
    response = client.get(MASTER)
    response.raise_for_status()
    keys = instruments(json.loads(gzip.decompress(response.content)))
    # Restrict this equity fee study to ordinary equity candidates selected by the caller.
    if set(symbols) - keys.keys() or any(not keys[s].startswith('NSE_EQ|INE') for s in symbols):
        raise ValueError('Roster must contain verified NSE equity identifiers')
    db.execute('''create table if not exists bars(market text,symbol text,ts integer,o real,h real,
                  l real,c real,v real,source text,primary key(market,symbol,ts))''')
    db.execute('create table if not exists collected(instrument text, start text, end text, primary key(instrument,start,end))')
    db.commit()
    first = start
    # Fetch the newest windows first so interrupted downloads remain analyzable.
    windows = []
    while first <= stop:
        end = min(stop, first + timedelta(days=27))
        windows.append((first, end))
        first = end + timedelta(days=1)
    for first, end in reversed(windows):
        rows_in_window = 0
        for symbol in symbols:
            key = keys[symbol]
            identity = (key, first.isoformat(), end.isoformat())
            if db.execute('select 1 from collected where instrument=? and start=? and end=?', identity).fetchone():
                continue
            path = f'/v3/historical-candle/{quote(key, safe="")}/minutes/5/{end}/{first}'
            for attempt in range(3):
                response = client.get(BASE + path, headers={'Authorization': 'Bearer ' + token})
                if response.status_code != 429:
                    break
                time.sleep(30 * (attempt + 1))
            response.raise_for_status()
            payload = response.json()
            if payload.get('status') != 'success':
                raise ValueError('Provider did not confirm history request')
            rows = [r for r in candles(payload['data']['candles'], symbol, time.time())
                    if first <= datetime.fromtimestamp(r[2], IST).date() <= end]
            with db:
                db.executemany('insert or ignore into bars values(?,?,?,?,?,?,?,?,?)', rows)
                if rows:
                    db.execute('insert into collected values(?,?,?)', identity)
            rows_in_window += len(rows)
            time.sleep(2.5)
        print(f'{first} to {end}: {rows_in_window} accepted rows from new requests', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('archive', type=Path)
    p.add_argument('roster', type=Path)
    p.add_argument('--start', type=date.fromisoformat, required=True)
    p.add_argument('--stop', type=date.fromisoformat, required=True)
    a = p.parse_args()
    if a.archive.name != 'nse-rank-research.sqlite3' or not a.archive.parent.is_dir():
        p.error('Use nse-rank-research.sqlite3 in a dedicated research directory')
    symbols = tuple(dict.fromkeys(json.loads(a.roster.read_text())))
    if not 1 <= len(symbols) <= 100 or a.stop < a.start:
        p.error('Invalid roster or dates')
    os.umask(0o077)
    token = get_analytics_token()
    if not token:
        p.error('Upstox Analytics credential unavailable')
    try:
        with closing(sqlite3.connect(a.archive, timeout=5)) as db, httpx.Client(timeout=12, trust_env=False) as client:
            collect(db, client, token, symbols, a.start, a.stop)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        p.exit(1, f'Archive paused: {type(exc).__name__}, status={status}; completed windows retained.\n')


if __name__ == '__main__':
    main()
