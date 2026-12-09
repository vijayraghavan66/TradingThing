"""Isolated NSE equity intraday forward books; read-only upstream forecasts."""
from argparse import ArgumentParser
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import time

import httpx

from app.core.keychain import get_analytics_token
from app.intel.ensemble_paper import MODEL, Quotes
from app.intel.model_paper import MODELS, MAX_PUBLICATION_AGE, ModelPaper
from app.intel.paper_market import NSE_INTRADAY
from app.intel.quote_schedule import QuoteSchedule

ROSTER = (*MODELS, MODEL)


def connect_source(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=3)


def connect_inbox(path):
    db = sqlite3.connect(path, timeout=3)
    db.execute('pragma journal_mode=wal')
    db.executescript('''create table if not exists paper_publications(
        id integer primary key, model text, version text, symbol text, feature_ts integer,
        published real, expires real, anchor real, expected real, unique(model,version,symbol,feature_ts));
        create table if not exists predictions(model text, version text, symbol text, ts integer, actual real,
        primary key(model,version,symbol,ts));
        create table if not exists sources(name text primary key, cursor integer not null);
        create index if not exists publications_time on paper_publications(published);''')
    return db


def sync(inbox, source, name, models, equity):
    """A durable cursor starts at the upstream tail; never replay old forecasts."""
    with inbox:
        previous = inbox.execute('select cursor from sources where name=?', (name,)).fetchone()
        if not previous:
            cursor = source.execute('select coalesce(max(id),0) from paper_publications').fetchone()[0]
            inbox.execute('insert into sources values(?,?)', (name, cursor))
            return
        rows = source.execute('''select id,model,version,symbol,feature_ts,published,expires,anchor,expected
                              from paper_publications where id>? order by id limit 2048''', previous).fetchall()
        for row in rows:
            _, model, version, symbol, ts, *_ = row
            if model not in models or symbol not in equity:
                continue
            inbox.execute('insert or ignore into paper_publications values(null,?,?,?,?,?,?,?,?)', row[1:])
            inbox.execute('insert or ignore into predictions values(?,?,?,?,null)', (model, version, symbol, ts))
        if rows:
            inbox.execute('update sources set cursor=? where name=?', (rows[-1][0], name))
        marks = ','.join('?' for _ in models)
        pending = inbox.execute(f'''select model,version,symbol,ts from predictions
                       where model in ({marks}) and actual is null and ts>?''', (*models, time.time()-7*86400))
        for model, version, symbol, ts in pending.fetchall():
            result = source.execute('select actual from predictions where version=? and symbol=? and ts=?',
                                    (version, symbol, ts)).fetchone()
            if result and result[0] is not None:
                inbox.execute('update predictions set actual=? where model=? and version=? and symbol=? and ts=?',
                              (*result, model, version, symbol, ts))


def serve(home, source, ensemble, entries, rotation_entries=False):
    from app.intel.rotation_forward import RotationForward
    token = get_analytics_token()
    if not token:
        raise RuntimeError('Read-only market data unavailable')
    inbox_path = home/'inbox.sqlite3'
    with (home/'service.lock').open('a') as lock, httpx.Client(timeout=4, trust_env=False) as client:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(connect_inbox(inbox_path)) as inbox, closing(connect_source(source)) as base, closing(connect_source(ensemble)) as consensus:
            book = ModelPaper(home/'intraday.sqlite3', inbox_path, NSE_INTRADAY, models=ROSTER)
            feed, schedule = Quotes(client), QuoteSchedule()
            rotation = RotationForward(home, source)
            while True:
                now = time.time()
                opened = NSE_INTRADAY.session_open(now)
                held = book.held() | rotation.held()
                rotation_candidates = set()
                live, errors = {}, []
                wait = 8 if opened else 30
                try:
                    feed.refresh(now)
                    # Equity tax convention is not verified for ETFs. Never admit them here.
                    equity = {s for s, key in feed.master.items() if key.startswith('NSE_EQ|INE')}
                    if equity:
                        sync(inbox, base, 'base', MODELS, equity)
                        sync(inbox, consensus, 'consensus', (MODEL,), equity)
                        if opened:
                            rotation_candidates = rotation.prepare(inbox, now)
                except (httpx.HTTPError, ValueError, KeyError, sqlite3.Error) as exc:
                    errors.append(type(exc).__name__)
                    if getattr(getattr(exc, 'response', None), 'status_code', None) == 429:
                        wait = 60
                if opened and wait != 60:
                    candidates = {s for s, in inbox.execute('select distinct symbol from paper_publications where published>=?', (now-MAX_PUBLICATION_AGE,))}
                    try:
                        for batch in schedule.plan(held,candidates | rotation_candidates):
                            live.update(feed.quote_batch(batch, token))
                    except (httpx.HTTPError, ValueError, KeyError) as exc:
                        errors.append(type(exc).__name__)
                        if getattr(getattr(exc, 'response', None), 'status_code', None) == 429:
                            wait = 60
                book.step(live, time.time(), entries=entries and opened)
                try:
                    rotation.step(live, time.time(), rotation_entries)
                except (ValueError, sqlite3.Error) as exc:
                    errors.append('rotation:' + type(exc).__name__)
                report = book.report(live, time.time())
                report.update(updated_at=time.time(), cycle_seconds=time.time()-now, errors=errors,
                              fresh_quotes=len(live), held_quotes=len(held & live.keys()), bulk_calls=feed.metrics['bulk_calls'])
                tmp = home/'status.tmp'
                tmp.write_text(json.dumps(report, allow_nan=False))
                tmp.replace(home/'status.json')
                time.sleep(wait)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--ensemble', type=Path, required=True)
    parser.add_argument('--home', type=Path, required=True)
    parser.add_argument('--entries', action='store_true')
    parser.add_argument('--rotation-entries', action='store_true')
    args = parser.parse_args()
    inputs = (args.source.resolve(), args.ensemble.resolve())
    if inputs[0] == inputs[1] or not all(p.is_file() and p.parent != args.home.resolve() for p in inputs):
        parser.error('Require two distinct upstream stores and a separate intraday home')
    os.umask(0o077)
    args.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    serve(args.home, *inputs, args.entries, args.rotation_entries)


if __name__ == '__main__':
    main()
