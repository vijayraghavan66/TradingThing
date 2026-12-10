"""Observe fixed NSE exit rules using completed official bars and later live BBO.

The only writable state is the private shadow journal. No order transport.
"""
import argparse
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import time

import httpx

from app.core.keychain import get_analytics_token
from app.intel.entry_shadow_worker import NSEQuotes
from app.intel.nse_model_worker import candles
from nse_profit_protection import (D, STEP, Bar, Experiment, POLICIES, baseline,
                                   compare_marks, histories, ro, session, summary)

PROTOCOL = 'nse-protection-v1'


def restore(data, cash, qty):
    books = {p:Experiment(p,cash,qty) for p in POLICIES}
    if data is None:
        return books
    for name, b in books.items():
        state = data['books'][name].copy()
        state['cash'] = D(state['cash'])
        state['partial'] = set(state['partial'])
        b.__dict__.update(state)
    return books


def publish(path, data, books):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w') as out:
        json.dump(dict(data, results=summary(books), books={p:dict(vars(b),cash=str(b.cash),partial=sorted(b.partial))
                                                           for p,b in books.items()}),out,allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)


def context(db, qty, now, recovered):
    rows = {t: bars.copy() for t,bars in recovered.items() if now-14*STEP <= t <= now-STEP}
    for s in qty:
        for t,*fields in db.execute('''select ts,o,h,l,c,v from bars where market='nse' and source='upstox_v3'
                and symbol=? and ts between ? and ?''', (s,int(now)-14*STEP,int(now)-STEP)):
            bar = Bar(*fields)
            if t%STEP==0 and 0 < bar.l <= min(bar.o,bar.c) <= max(bar.o,bar.c) <= bar.h and bar.v > 0:
                rows.setdefault(t,{})[s] = bar
    t = max((t for t in rows if qty.keys() <= rows[t].keys() and 0 <= now-(t+STEP) <= 90
             and session(t)==session(now)),default=0)
    return t,histories(rows,t,qty)


def run(a):
    os.umask(0o077)
    a.home.mkdir(parents=True,exist_ok=True)
    state = a.home/'state.json'
    with (a.home/'observer.lock').open('a') as lock, closing(ro(a.collector)) as db, httpx.Client(timeout=8,trust_env=False) as http:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cash,_,qty,last,_ = baseline(a.ledger)
        seed = dict(cash=cash,qty=qty,last=last)
        data = json.loads(state.read_text()) if state.exists() else None
        if data and (data['protocol']!=PROTOCOL or data['seed']!=seed):
            raise ValueError('Benchmark or protocol changed; do not overwrite this cohort')
        books = restore(data,cash,qty)
        meta = {k:data[k] for k in ('started','bar','contexts','quote_batches')} if data else dict(
            started=time.time(),bar=0,contexts=0,quote_batches=0)
        meta['observations'] = data.get('observations',[]) if data else []
        feed = NSEQuotes(http)
        recovered = {}
        next_history = 0
        while True:
            now = time.time()
            error = None
            try:
                if session(now):
                    recovered = {at: bars for at,bars in recovered.items() if at >= now-15*STEP}
                    t,hs = context(db,qty,now,recovered)
                    boundary = int(now)//STEP*STEP
                    if t < boundary-STEP and 15 <= now-boundary <= 75 and now >= next_history:
                        next_history = now+30
                        token = get_analytics_token()
                        if not token:
                            raise ValueError('Analytics token unavailable')
                        feed.refresh(now)
                        for s in qty:
                            key = feed.master.get(s,'')
                            if not key.startswith('NSE_EQ|INE'):
                                continue
                            raw = feed.request(f'/v3/historical-candle/intraday/{key}/minutes/5',token)
                            for _,_,at,o,h,l,c,v,_ in candles(raw['candles'],s,now):
                                if at >= now-15*STEP and v > 0:
                                    recovered.setdefault(at,{})[s] = Bar(o,h,l,c,v)
                        now = time.time()
                        t,hs = context(db,qty,now,recovered)
                    for b in books.values():
                        b.execute(now,{})  # Expire old actions even if the provider is unavailable.
                    if any(b.pending for b in books.values()):
                        # No fallback to candles for prospective execution. Poll only for pending actions.
                        symbols = sorted({s for b in books.values() if b.pending for s in b.pending[1].keys() | b.pending[2].keys()})
                        token = get_analytics_token()
                        if not token:
                            raise ValueError('Analytics token unavailable')
                        feed.refresh(now)
                        quotes = {s:(q.epoch,q.bid,q.ask,q.depth) for s,q in feed.quote_batch(symbols,token).items()}
                        meta['quote_batches'] += 1
                        for b in books.values():
                            b.execute(time.time(),quotes)
                    if hs and t > meta['bar'] and t+STEP >= meta['started']:
                        decision = time.time()
                        for b in books.values():
                            b.signal(decision,hs)
                        compare_marks(books)
                        meta['bar'] = t
                        meta['contexts'] += 1
                        meta['observations'].append(dict(bar=t,decision=decision,
                            marks={s:bars[-1].c for s,bars in hs.items()},
                            books={p:dict(equity=b.last_equity,pending=b.pending) for p,b in books.items()}))
                else:
                    for b in books.values():
                        b.execute(now,{})
            except (httpx.HTTPError,ValueError,KeyError) as exc:
                error = type(exc).__name__
                for b in books.values():
                    b.execute(time.time(),{})
            publish(state,dict(meta,protocol=PROTOCOL,seed=seed,updated=time.time(),error=error),books)
            if a.once:
                return
            time.sleep(5 if any(b.pending for b in books.values()) else 12 if session(now) else 60)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('ledger','collector','home'):
        parser.add_argument(field,type=Path)
    parser.add_argument('--once',action='store_true')
    run(parser.parse_args())
