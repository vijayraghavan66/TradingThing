"""An additive NSE ensemble book; never writes to a constituent's store or ledger."""
from argparse import ArgumentParser
from contextlib import closing
import fcntl
import json
import math
import os
from pathlib import Path
import sqlite3
import time

import httpx

from app.core.keychain import get_analytics_token
from app.intel.learning import connect
from app.intel.model_paper import MAX_PUBLICATION_AGE, ModelPaper
from app.intel.nse_model_worker import Worker
from app.intel.paper_market import NSE
from app.intel.quote_schedule import QuoteSchedule

MODEL = 'tree-consensus'
METHOD = 'nse-tree-consensus-v1'


def publish(source, target, now):
    """Use exact-origin pairs only; no inference from unmatched or stale members."""
    rows = source.execute('''select a.symbol,a.feature_ts,a.expires,a.anchor,a.expected,b.expected,
                                    a.version,b.version,max(a.published,b.published)
            from paper_publications a join paper_publications b
              on a.symbol=b.symbol and a.feature_ts=b.feature_ts and a.expires=b.expires and a.anchor=b.anchor
            where a.model='lightgbm' and b.model='catboost' and a.published between ? and ?
              and b.published between ? and ? and a.expires>? order by a.id,b.id''',
            (now-45, now, now-45, now, now)).fetchall()
    with target:
        for symbol, ts, expires, anchor, left, right, lv, rv, published in rows:
            if not all(map(math.isfinite, (left, right, anchor))) or min(left, right) <= -1 or anchor <= 0:
                continue
            # Conservative long consensus: a dissenting return never opens a long.
            value = min(left, right)
            version = f'{METHOD}:{lv}:{rv}'
            target.execute('insert or ignore into versions values(?,?,?,?,?)',
                           (version, MODEL, 'nse', int(now), json.dumps({'components': [lv, rv]})))
            target.execute('insert or ignore into predictions values(?,?,?,?,?,?,?,?,null)',
                           (version, 'nse', symbol, ts, int(expires)-300, value,
                            'BUY' if value > .013 else 'SELL' if value < 0 else 'HOLD', 'weaker member return'))
            target.execute('''insert or ignore into paper_publications(model,version,symbol,feature_ts,published,expires,anchor,expected)
                              values(?,?,?,?,?,?,?,?)''', (MODEL, version, symbol, ts, published, expires, anchor, value))
        # Settlement uses the exact component outcome for the same instrument and horizon.
        for version,symbol,ts,component in target.execute('''select p.version,p.symbol,p.ts,json_extract(v.metadata,'$.components[0]')
               from predictions p join versions v using(version) where p.actual is null
               and p.target between ? and ? order by p.target limit 2048''', (now-7*86400, now-300)).fetchall():
            outcome = source.execute('select actual from predictions where version=? and symbol=? and ts=?',
                                     (component,symbol,ts)).fetchone()
            if outcome and outcome[0] is not None:
                target.execute('update predictions set actual=? where version=? and symbol=? and ts=?',
                               (outcome[0],version,symbol,ts))


class Quotes:
    request = Worker.request
    refresh = Worker.refresh
    quote_batch = Worker.quote_batch

    def __init__(self, client):
        self.client = client
        self.master = {}
        self.universe_at = 0
        self.metrics = {'bulk_calls': 0}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--home', type=Path, required=True)
    parser.add_argument('--entries', action='store_true')
    args = parser.parse_args()
    if not args.source.is_file() or args.source.resolve().parent == args.home.resolve():
        parser.error('Specify an existing NSE learning store and a separate ensemble home')
    token = get_analytics_token()
    if not token:
        raise RuntimeError('Read-only market data unavailable')
    os.umask(0o077)
    args.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.home/'service.lock').open('a') as lock, httpx.Client(timeout=4, trust_env=False) as client:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(connect(args.home)) as target, closing(sqlite3.connect(args.source.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)) as source:
            target.execute('''create table if not exists paper_publications(id integer primary key autoincrement,
              model text not null, version text not null, symbol text not null, feature_ts integer not null,
              published real not null, expires real not null, anchor real not null, expected real not null,
              unique(version,symbol,feature_ts))''')
            book = ModelPaper(args.home/'ensemble.sqlite3', args.home/'learning.db', NSE, models=(MODEL,))
            feed = Quotes(client)
            schedule = QuoteSchedule()
            while True:
                now = time.time()
                opened = NSE.session_open(now)
                live = {}
                requested = 0
                backoff = 0
                error = None
                try:
                    publish(source,target,now)
                    candidates = {s for s, in target.execute('select distinct symbol from paper_publications where published>=?', (now-MAX_PUBLICATION_AGE,))}
                    held = book.held()
                    if opened and (candidates or held):
                        feed.refresh(now)
                        for batch in schedule.plan(held,candidates):
                            live.update(feed.quote_batch(batch,token))
                            requested += len(batch)
                except (httpx.HTTPError, sqlite3.Error, ValueError, KeyError) as exc:
                    error = type(exc).__name__
                    response = getattr(exc, 'response', None)
                    backoff = 60 if response is not None and response.status_code == 429 else 15
                book.step(live,time.time(),entries=args.entries and opened)
                report = book.report(live,time.time())
                report.update(updated_at=time.time(), requested=requested, fresh_quotes=len(live), error=error,
                              cycle_seconds=time.time()-now, bulk_calls=feed.metrics['bulk_calls'])
                tmp = args.home/'status.tmp'
                tmp.write_text(json.dumps(report, allow_nan=False))
                tmp.replace(args.home/'status.json')
                time.sleep(backoff or (8 if opened else 60))


if __name__ == '__main__':
    main()
