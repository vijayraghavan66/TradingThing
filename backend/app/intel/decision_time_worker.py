"""Read-only decision-time research sidecar. It never publishes to an executor."""
import argparse
from collections import deque
from contextlib import closing
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import time

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from app.intel.decision_time import Bar, Features, HORIZON, Journal, STEP, features_at
from app.intel.entry_shadow import readonly
from app.intel.entry_shadow_worker import NSEQuotes, parse_ticker
from app.intel.kraken_coverage import request
from app.intel.marketwide import spot_instruments
from app.intel.model_paper import DELAY
from app.intel.paper_market import KRAKEN, NSE_INTRADAY

POLL = 2


def summarize(values):
    if not values:
        return None
    values = sorted(values)
    from math import ceil
    return {'n': len(values), 'p50': values[ceil(.50*len(values))-1], 'p95': values[ceil(.95*len(values))-1]}


class Worker:
    def __init__(self, source, home, market, *, nse_stream=False):
        self.source, self.home, self.market = source, home, market
        path = home/'decision-time.sqlite3'
        if path.resolve() == source.resolve():
            raise ValueError('Research journal and source must differ')
        self.protocol = 'nse-stream-session-v1' if nse_stream else 'decision-time-v1'
        self.journal = Journal(path, market, self.protocol)
        self.states, self.quotes, self.recorded = {}, {}, {}
        self.feed = None
        self.metrics = {k: deque(maxlen=2048) for k in ('bar_arrival_s', 'stream_close_to_seen_s', 'bar_read_ms', 'feature_ms',
                         'feature_to_decision_s', 'incumbent_lookup_ms', 'model_ms', 'journal_commit_ms', 'incumbent_lag_s',
                         'decision_bar_age_s', 'decision_quote_age_s', 'entry_delay_s', 'exit_delay_s',
                         'frame_age_s', 'reconcile_ms')}
        self.last_status = 0
        self.model = None
        self.model_stamp = None
        self.model_error = None
        self.stream_closes = 0

    def bar(self, symbol, bar, now, *, origin='store'):
        if symbol not in self.states:
            if self.protocol == 'nse-stream-session-v1':
                from app.intel.nse_decision_stream import session
                self.states[symbol] = Features(minimum=13, session=session)
            else:
                self.states[symbol] = Features()
        state = self.states[symbol]
        start = time.perf_counter()
        accepted = state.append(bar, now)
        if origin == 'stream':
            self.stream_closes += 1
            self.metrics['stream_close_to_seen_s'].append(now-bar.ts-STEP)
        if accepted and origin != 'rebuild' and now-bar.ts-STEP <= 600:
            self.metrics['feature_ms'].append((time.perf_counter()-start)*1000)
            if origin != 'stream':
                self.metrics['bar_arrival_s'].append(now-bar.ts-STEP)

    def seed_or_poll(self, source, roster, market):
        start = time.perf_counter()
        for symbol in roster:
            state = self.states.get(symbol)
            latest = state.bars[-1].ts if state and state.bars else int(time.time())-2*86400
            rows = source.execute('''select ts,h,l,c,v from bars where market=? and symbol=? and ts>?
                                  order by ts desc limit 25''', (market,symbol,latest)).fetchall()
            now = time.time()
            for r in reversed(rows):
                self.bar(symbol, Bar(*r), now)
        self.metrics['bar_read_ms'].append((time.perf_counter()-start)*1000)

    def score(self, x, now):
        if not self.model or self.model['fit_label_end'] >= now:
            return None
        start = time.perf_counter()
        model = self.model
        score = model['intercept'] + sum(w*(x[k]-a)/s for k,a,s,w in
                                       zip(model['columns'],model['mean'],model['scale'],model['weights']))
        self.metrics['model_ms'].append((time.perf_counter()-start)*1000)
        return score, model['version']

    def refresh_model(self):
        path = self.home/'candidate.json'
        try:
            stamp = path.stat().st_mtime_ns
            if self.model_stamp == stamp:
                return
            raw = path.read_bytes()
            model = json.loads(raw)
            if model['market'] != self.market.name or model['protocol'] != self.protocol:
                raise ValueError('Candidate market or protocol mismatch')
            model['version'] = hashlib.sha256(raw).hexdigest()[:16]
            columns = model['columns']
            allowed = {'ret1','ret3','ret6','ret12','vol_short','vol_long','vol_ratio','bar_range',
                       'relative_volume','peer_drift','peer_dispersion','relative_strength','peer_available',
                       'quote_move','quote_spread','quote_depth','quote_turnover','quote_age'}
            from math import isfinite
            if (not columns or not set(columns) <= allowed or len(set(columns)) != len(columns)
                    or not all(len(model[k]) == len(columns) and all(map(isfinite,model[k]))
                               for k in ('mean','scale','weights'))
                    or min(model['scale']) <= 0 or not isfinite(model['intercept'])
                    or not isfinite(model['fit_label_end'])):
                raise ValueError('Invalid candidate coefficients')
            self.model, self.model_stamp, self.model_error = model, stamp, None
        except FileNotFoundError:
            self.model, self.model_stamp, self.model_error = None, None, None
        except (OSError, ValueError, KeyError, TypeError):
            self.model, self.model_stamp, self.model_error = None, None, 'candidate_invalid'

    def tick(self, source, db, now):
        self.refresh_model()
        peers = tuple(self.states.values())
        candidates = []
        incumbent_by_symbol = None
        for symbol, q in self.quotes.items():
            state = self.states.get(symbol)
            if not state or not state.bars or self.recorded.get(symbol) == state.bars[-1].ts:
                continue
            if not self.market.entry_session(now, now+HORIZON+35):
                continue
            x = features_at(state, peers, q, now)
            if x is None:
                continue
            start = time.perf_counter()
            # Preserve the same-clock comparator. Never look up later publications to fill this field.
            if incumbent_by_symbol is None:
                incumbent_by_symbol = {}
                # IDs are monotone; bound reader work even as incumbent history grows.
                rows = source.execute('''select * from (select model,version,symbol,feature_ts,published,expires,
                    anchor,expected from paper_publications order by id desc limit 4096)
                    where published<=? and published>=? and expires>? order by published desc''', (now,now-90,now))
                for r in rows:
                    incumbent_by_symbol.setdefault(r['symbol'], {}).setdefault(r['model'],dict(r))
                self.metrics['incumbent_lookup_ms'].append((time.perf_counter()-start)*1000)
            incumbent = incumbent_by_symbol.get(symbol, {})
            candidates.append((symbol,state,q,x,incumbent,self.score(x,now)))
        start = time.perf_counter()
        with db:
            self.journal.advance(db,self.quotes,now, metrics=self.metrics if self.feed is not None else None)
            for symbol,state,q,x,incumbent,prediction in candidates:
                if self.journal.record(db,symbol,state,q,now,x,incumbent,prediction):
                    self.metrics['feature_to_decision_s'].append(now-state.ready_at)
                    self.metrics['decision_bar_age_s'].append(now-state.bars[-1].ts-STEP)
                    self.metrics['decision_quote_age_s'].append(now-q.epoch)
                    for old in incumbent.values():
                        self.metrics['incumbent_lag_s'].append(old['published']-old['feature_ts']-STEP)
        for symbol,state,*_ in candidates:
            self.recorded[symbol] = state.bars[-1].ts
        if candidates:
            self.metrics['journal_commit_ms'].append((time.perf_counter()-start)*1000)
        if now-self.last_status >= 15:
            self.last_status = now
            self.status(db, now)

    def status(self, db, now, error=None):
        from app.intel.model_paper import quote_at
        info = {'at': now, 'market': self.market.name, 'error': error,
                'fresh_quotes': sum(quote_at(q,now) for q in self.quotes.values()),
                'stream_closes': self.stream_closes, 'protocol': self.protocol, 'feed': self.feed,
                'ready_contexts': sum(s.value is not None for s in self.states.values()),
                'fresh_contexts': sum(s.value is not None and 0 <= now-s.bars[-1].ts-STEP <= 90
                                      for s in self.states.values()),
                'states': dict(db.execute('select state,count(*) from samples group by state')),
                'scored': db.execute('select count(*) from samples where forecast is not null').fetchone()[0],
                'model_error': self.model_error, 'metrics': {k:summarize(v) for k,v in self.metrics.items()}}
        tmp = self.home/'status.tmp'
        tmp.write_text(json.dumps(info,allow_nan=False))
        tmp.replace(self.home/'status.json')


def parse_ohlc(row):
    try:
        if row['interval'] != 5:
            return None
        ts = datetime.fromisoformat(row['interval_begin']).timestamp()
        if ts != int(ts) or int(ts) % STEP:
            return None
        return Bar(int(ts), *(float(row[k]) for k in ('high','low','close','volume')))
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def completed_on_update(active, symbol, bar):
    old = active.get(symbol)
    if old is None or bar.ts >= old.ts:
        active[symbol] = bar
    # The next exchange interval confirms completion; a snapshot alone cannot.
    return old if old and bar.ts > old.ts else None


def run_kraken(w, source, db, http, limit):
    while True:
        try:
            symbols = list(spot_instruments(request(http,'AssetPairs'),request(http,'Ticker')))[:limit]
            allowed = set(symbols)
            if not symbols:
                raise ValueError('No eligible Kraken instruments')
            w.seed_or_poll(source, symbols, 'crypto')
            with connect('wss://ws.kraken.com/v2', open_timeout=10, max_queue=32) as ws:
                for channel, options in [('ticker', {'event_trigger':'bbo'}), ('ohlc', {'interval':5})]:
                    ws.send(json.dumps({'method':'subscribe','params':{'channel':channel,'symbol':symbols,**options}}))
                active, next_tick = {}, 0
                until = time.monotonic()+3600
                while time.monotonic() < until:
                    try:
                        msg = json.loads(ws.recv(timeout=POLL))
                    except TimeoutError:
                        msg = {}
                    now = time.time()
                    channel = msg.get('channel')
                    if msg.get('method') == 'subscribe' and msg.get('success') is False:
                        raise ValueError('Kraken subscription rejected')
                    for r in msg.get('data', []) if channel in ('ticker','ohlc') else []:
                        symbol = r.get('symbol')
                        if symbol not in allowed:
                            continue
                        if channel == 'ticker' and (q := parse_ticker(r)):
                            if symbol not in w.quotes or q.epoch >= w.quotes[symbol].epoch:
                                w.quotes[symbol] = q
                        elif channel == 'ohlc' and (bar := parse_ohlc(r)):
                            old = completed_on_update(active, symbol, bar)
                            if old and old.ts+STEP <= now:
                                w.bar(symbol,old,now,origin='stream' if msg.get('type') == 'update' else 'store')
                    if time.monotonic() >= next_tick:
                        w.tick(source,db,now)
                        next_tick = time.monotonic()+POLL
        except (OSError,httpx.HTTPError,WebSocketException,ValueError,KeyError) as exc:
            w.status(db,time.time(),type(exc).__name__)
            time.sleep(15)


def run_nse(w, source, db, http, limit):
    from app.core.keychain import get_analytics_token
    feed = NSEQuotes(http)
    roster, refreshed = [], 0
    while True:
        now = time.time()
        try:
            if w.market.session_open(now):
                if now-refreshed > 60:
                    roster = [r[0] for r in source.execute('''select symbol,max(ts) as latest from bars
                        where market='nse' and ts>? group by symbol order by latest desc,symbol limit ?''',
                        (int(now)-3*86400,limit))]
                    refreshed = now
                w.seed_or_poll(source,roster,'nse')
                possible = {s for s,state in w.states.items() if state.value and now-state.bars[-1].ts-STEP <= 90
                            and w.recorded.get(s) != state.bars[-1].ts}
                pending = {r[0] for r in db.execute('''select distinct symbol from samples
                    where (state='entry' and decision+?<=?) or (state='exit' and entry_at+?<=?)''',
                    (DELAY,now,HORIZON,now))}
                if possible or pending:
                    token = get_analytics_token()
                    if not token:
                        raise ValueError('Read-only analytics credential unavailable')
                    feed.refresh(now)
                    w.quotes = {}
                    for batch in feed.schedule.plan(pending, possible):
                        w.quotes.update(feed.quote_batch(batch,token))
            w.tick(source,db,time.time())
            time.sleep(5 if w.market.session_open(now) else 30)
        except (OSError,httpx.HTTPError,ValueError,KeyError) as exc:
            w.status(db,time.time(),type(exc).__name__)
            time.sleep(30)


def run_nse_stream(w, source, db, http, limit):
    from google.protobuf.message import DecodeError
    from app.core.keychain import get_analytics_token
    from app.intel.nse_decision_stream import Aggregation, frame, session, socket, subscribe

    feed = NSEQuotes(http)
    failures = 0
    w.feed = dict(connections=0, frames=0, gaps=0, reconciled=0, mismatches=0)
    while True:
        now = time.time()
        w.quotes.clear()
        if not w.market.session_open(now):
            w.tick(source, db, now)
            time.sleep(15)
            continue
        try:
            token = get_analytics_token()
            if not token:
                raise ValueError('Read-only analytics credential unavailable')
            feed.refresh(now)
            names = [r[0] for r in db.execute("select distinct symbol from samples where state in ('entry','exit') order by symbol")]
            names += [r[0] for r in source.execute("""select symbol from bars where market='nse'
                and source='upstox_v3' and ts>? group by symbol order by max(ts) desc,symbol limit ?""", (now-86400*3,limit))]
            keys = {feed.master[s]:s for s in dict.fromkeys(names) if s in feed.master}
            keys = dict(list(keys.items())[:limit])
            if not keys:
                raise ValueError('No eligible NSE stream symbols')
            w.states.clear()  # An unobserved interval is never bridged by the socket.
            streamed = {s: {} for s in keys.values()}
            agg = Aggregation()
            next_tick = next_reconcile = last_data = 0

            def reconcile(seen):
                started = time.perf_counter()
                for s, local in streamed.items():
                    official = {r[0]: Bar(*r) for r in source.execute("""select ts,h,l,c,v from bars
                        where market='nse' and source='upstox_v3' and symbol=? and ts>=? and ts<=?
                        order by ts desc limit 25""", (s,seen-STEP*27,seen-STEP)) if session(r[0]) == session(seen)}
                    for ts in list(local):
                        if ts in official:
                            w.feed['reconciled'] += 1
                            w.feed['mismatches'] += int(local.pop(ts) != official[ts])
                        elif ts < seen-STEP*27:
                            local.pop(ts)
                    merged = official | local
                    prior = w.states.get(s)
                    if prior is not None and not any(t not in {b.ts for b in prior.bars} or
                            merged[t] != next((b for b in prior.bars if b.ts == t), None)
                            for t in sorted(merged)[-25:]):
                        continue
                    w.states.pop(s,None)
                    for t in sorted(merged)[-25:]:
                        w.bar(s,merged[t],seen,origin='rebuild')
                    if prior and s in w.states and prior.bars[-1].ts == w.states[s].bars[-1].ts:
                        w.states[s].ready_at = prior.ready_at
                w.metrics['reconcile_ms'].append((time.perf_counter()-started)*1000)

            reconcile(now)
            with socket(http,token,keys) as ws:
                subscribe(ws,keys)
                w.feed['connections'] += 1
                last_data = time.monotonic()
                until = last_data+3600
                while time.monotonic() < until and w.market.session_open(time.time()):
                    try:
                        raw = ws.recv(timeout=1)
                    except TimeoutError:
                        raw = None
                    seen = time.time()
                    closes = False
                    for key, q, bar in frame(raw,seen) if raw is not None else ():
                        if key not in keys:
                            continue
                        last_data = time.monotonic()
                        failures = 0
                        w.feed['frames'] += 1
                        s = keys[key]
                        if q is not None:
                            w.quotes[s] = q
                            w.metrics['frame_age_s'].append(seen-q.epoch)
                        else:
                            w.quotes.pop(s,None)
                        if bar is not None and (closed := agg.update(s,bar)) is not None:
                            streamed[s][closed.ts] = closed
                            w.bar(s,closed,seen,origin='stream')
                            closes = True
                    w.feed['gaps'] += agg.gaps
                    agg.gaps = 0
                    if time.monotonic()-last_data > 30:
                        raise TimeoutError('No fresh NSE live updates')
                    if time.monotonic() >= next_reconcile:
                        reconcile(seen)
                        next_reconcile = time.monotonic()+15
                    if closes or time.monotonic() >= next_tick:
                        w.tick(source,db,time.time())
                        next_tick = time.monotonic()+POLL
        except (OSError,httpx.HTTPError,WebSocketException,DecodeError,ValueError,KeyError) as exc:
            w.quotes.clear()
            status = exc.response.status_code if isinstance(exc,httpx.HTTPStatusError) else None
            failures += 1
            w.status(db,time.time(),f'HTTP {status}' if status else type(exc).__name__)
            time.sleep(min(600,(120 if status in (401,403,429) else 10)*2**min(failures-1,6)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--home', type=Path, required=True)
    p.add_argument('--market', choices=('nse','crypto'), required=True)
    p.add_argument('--limit', type=int, default=40)
    p.add_argument('--nse-stream', action='store_true', help='use a separate journal home for the stream feature protocol')
    a = p.parse_args()
    if a.nse_stream and a.market != 'nse':
        p.error('--nse-stream requires --market nse')
    if not 1 <= a.limit <= 100:
        p.error('limit must be between 1 and 100')
    os.umask(0o077)
    a.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (a.home/'worker.lock').open('a') as lock, closing(readonly(a.source)) as source, \
            httpx.Client(timeout=8,trust_env=False) as http:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        w = Worker(a.source,a.home,KRAKEN if a.market == 'crypto' else NSE_INTRADAY,nse_stream=a.nse_stream)
        with closing(w.journal.connect()) as db:
            w.status(db,time.time())
            runner = run_kraken if a.market == 'crypto' else run_nse_stream if a.nse_stream else run_nse
            runner(w,source,db,http,a.limit)


if __name__ == '__main__':
    main()
