"""Completed provider candles for the broad scanner. No gap filling or mark generation."""
from contextlib import closing
from math import isfinite
from pathlib import Path
import sqlite3

from app.engine.quote_safety import exchange_epoch

STEP = {'crypto': 60, 'nse': 60}
WINDOW = 30
KEEP = 48


def completed(rows, market, now):
    step = STEP[market]
    result = {}
    for row in rows:
        try:
            ts = exchange_epoch(row[0])
            o, h, l, c = map(float, row[1:5])
            v = float(row[6 if market == 'crypto' else 5])
            if (ts is not None and ts % step == 0 and ts + step <= now
                    and ts >= now - KEEP * step and all(map(isfinite, (o, h, l, c, v)))
                    and 0 < l <= min(o, c) <= max(o, c) <= h and v >= 0):
                result[int(ts)] = c
        except (TypeError, ValueError, IndexError, OverflowError):
            continue
    return result


class CandleCache:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        with closing(self._connect()) as db, db:
            db.execute('pragma journal_mode=wal')
            db.execute('''create table if not exists closes (
                market text, instrument text, ts integer, close real,
                primary key(market, instrument, ts)) without rowid''')

    def _connect(self):
        return sqlite3.connect(self.path, timeout=3)

    def load(self, market, instrument, now):
        step = STEP[market]
        with closing(self._connect()) as db:
            return dict(db.execute('select ts,close from closes where market=? and instrument=? and ts between ? and ?',
                                   (market, instrument, now - KEEP * step, now - step)))

    def store(self, market, instrument, bars, now):
        with closing(self._connect()) as db, db:
            db.executemany('insert or replace into closes values(?,?,?,?)',
                           ((market, instrument, t, c) for t, c in bars.items()))
            db.execute('delete from closes where market=? and instrument=? and ts<?',
                       (market, instrument, now - KEEP * STEP[market]))

    def prune(self, now):
        with closing(self._connect()) as db, db:
            db.execute('delete from closes where ts<?', (now - 2 * 86400,))


def feature_window(provider, sampled, market, observation_epoch):
    """Require an exact, completed grid before the live quote's bucket.

    Prefer authoritative closes. A sampled close is usable only in its own
    observed bucket; neither a reconnect nor a gap creates any new prices.
    """
    step = STEP[market]
    end = int(observation_epoch // step) * step
    closes, official = [], 0
    for ts in range(end - WINDOW * step, end, step):
        if ts in provider:
            closes.append(provider[ts])
            official += 1
        elif ts in sampled:
            closes.append(sampled[ts])
        else:
            return (), 0
    return tuple(closes), official
