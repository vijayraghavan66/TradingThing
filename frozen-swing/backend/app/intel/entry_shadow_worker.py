"""Standalone, paper-only launch agent for prospective entry observations."""
import argparse
from contextlib import closing
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import time

import httpx
from websockets.sync.client import connect
from websockets.exceptions import WebSocketException

from app.engine.quote_safety import exchange_epoch
from app.intel.entry_shadow import Shadow, readonly
from app.intel.marketwide import spot_instruments
from app.intel.kraken_coverage import request
from app.intel.nse_model_worker import Worker
from app.intel.paper_market import KRAKEN, NSE, NSE_INTRADAY
from app.intel.quote_schedule import QuoteSchedule


@dataclass(frozen=True)
class BBO:
    epoch: float
    bid: float
    ask: float
    depth: float
    turnover: float


class NSEQuotes:
    # Reuse the incumbent quote parser and instrument metadata, not its executor.
    refresh, request, quote_batch = Worker.refresh, Worker.request, Worker.quote_batch

    def __init__(self, client):
        self.client, self.master, self.universe_at = client, {}, 0
        self.metrics = {'bulk_calls': 0}
        self.schedule = QuoteSchedule(batch_size=200, max_batches=2)

    def poll(self, shadows, now):
        from app.core.keychain import get_analytics_token
        if not NSE.session_open(now):
            return {}
        held, entries = set(), set()
        for shadow in shadows:
            exits, candidates = shadow.symbols(now)
            held.update(exits)
            entries.update(candidates)
        if not held and not entries:
            return {}
        token = get_analytics_token()
        if not token:
            raise ValueError('Analytics credential unavailable')
        self.refresh(now)
        result = {}
        # Unlike actual holdings, a research overflow is served by fair rotation.
        if len(held) > 400:
            held, entries = set(), held
        for batch in self.schedule.plan(held, entries):
            try:
                result.update(self.quote_batch(batch, token))
            except httpx.HTTPError as exc:
                print(f'NSE quote batch deferred: {type(exc).__name__}', flush=True)
                break
        return result


def parse_ticker(row):
    try:
        epoch = exchange_epoch(row['timestamp'])
        bid, ask, bid_qty, ask_qty = (float(row[k]) for k in ('bid','ask','bid_qty','ask_qty'))
        return BBO(epoch, bid, ask, min(bid * bid_qty, ask * ask_qty), 0) if epoch is not None else None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def kraken_symbols(shadow, client):
    active = set(spot_instruments(request(client, 'AssetPairs'), request(client, 'Ticker')))
    with closing(readonly(shadow.source)) as db:
        active.update(r[0] for r in db.execute('select distinct symbol from paper_publications where published>=?', (time.time()-7200,)))
    for s in shadow.symbols(time.time()):
        active.update(s)
    return sorted(s for s in active if s.endswith('/USD'))


def write_status(home, shadows, *, fresh, error=None):
    tmp = home / 'status.tmp'
    tmp.write_text(json.dumps(dict(at=time.time(), fresh_quotes=fresh, error=error,
                                  journals=[s.summary() for s in shadows]), allow_nan=False))
    tmp.replace(home / 'status.json')


def run_nse(home, shadows, client):
    feed = NSEQuotes(client)
    while True:
        now = time.time()
        for s in shadows:
            s.ingest(now)
        error = None
        try:
            quotes = feed.poll(shadows, now)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            quotes, error = {}, type(exc).__name__
        for s in shadows:
            s.step(quotes, time.time())
        write_status(home, shadows, fresh=len(quotes), error=error)
        time.sleep(5 if NSE.session_open(now) else 30)


def run_kraken(home, shadow, client):
    from app.intel.model_paper import quote_at
    while True:
        try:
            symbols = kraken_symbols(shadow, client)
            if not symbols:
                raise ValueError('No Kraken subscriptions')
            with connect('wss://ws.kraken.com/v2', open_timeout=10, max_queue=32) as ws:
                ws.send(json.dumps(dict(method='subscribe', params=dict(channel='ticker', symbol=symbols, event_trigger='bbo'))))
                latest, next_run = {}, 0
                until = time.monotonic() + 3600
                allowed = set(symbols)
                while time.monotonic() < until:
                    try:
                        message = json.loads(ws.recv(timeout=2))
                    except TimeoutError:
                        message = {}
                    if message.get('channel') == 'ticker':
                        for row in message.get('data', []):
                            if row.get('symbol') in allowed and (q := parse_ticker(row)):
                                if row['symbol'] not in latest or q.epoch >= latest[row['symbol']].epoch:
                                    latest[row['symbol']] = q
                    now = time.time()
                    if time.monotonic() >= next_run:
                        shadow.ingest(now)
                        fresh = {symbol:q for symbol,q in latest.items() if quote_at(q,now)}
                        shadow.step(fresh, now)
                        write_status(home, [shadow], fresh=len(fresh))
                        next_run = time.monotonic() + 5
        except (OSError, httpx.HTTPError, WebSocketException, ValueError, KeyError) as exc:
            now = time.time()
            shadow.ingest(now)
            shadow.step({}, now)
            write_status(home, [shadow], fresh=0, error=type(exc).__name__)
            time.sleep(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--home', type=Path, required=True)
    parser.add_argument('--market', choices=('nse','crypto'), required=True)
    args = parser.parse_args()
    os.umask(0o077)
    args.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.home / 'worker.lock').open('a') as lock, httpx.Client(timeout=8, trust_env=False) as client:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        markets = [NSE, NSE_INTRADAY] if args.market == 'nse' else [KRAKEN]
        journals = [Shadow(args.home / (m.name+'.sqlite3'), args.source, m, bars_market=args.market, now=time.time()) for m in markets]
        if args.market == 'nse':
            run_nse(args.home, journals, client)
        else:
            run_kraken(args.home, journals[0], client)


if __name__ == '__main__':
    main()
