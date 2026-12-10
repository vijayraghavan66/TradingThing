"""Frozen swing forward experiments. Market data in; isolated SQLite fills out."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D, ROUND_DOWN
import fcntl
import json
import math
import os
from pathlib import Path
import sqlite3
import time
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
from websockets.sync.client import connect as websocket
from websockets.exceptions import WebSocketException

from app.core.keychain import get_analytics_token
from app.core.market_calendar import _calendar
from app.intel.ensemble_paper import Quotes
from app.intel.entry_shadow_worker import parse_ticker
from app.intel.kraken_coverage import request
from app.intel.model_paper import quote_at
from app.intel.paper_market import KRAKEN, NSE, UNIT
from nse_action_screen import collect
from swing_discovery import PAIRS, load, panel, targets

IST = ZoneInfo('Asia/Kolkata')
UTC = timezone.utc
WINDOW = 900  # bounded opening execution window, not a change to signal cadence
DELAY = 5
SLIP = D('.0015')  # central replay's 30 bp round-trip adverse friction, plus actual spread
RULES = {'nse': ('trend', 20, 5, NSE), 'kraken': ('breakout', 10, 4, KRAKEN)}
ROUTES = {p: ('BTC' if p == 'XBTUSD' else p[:-3]) + '/USD' for p in PAIRS}


def sessions(market, first, last):
    while first <= last:
        if market == 'kraken':
            yield first, datetime.combine(first, datetime.min.time(), UTC).timestamp()
        else:
            bounds, _ = _calendar(first)
            if bounds is None:
                raise ValueError('calendar_unavailable')
            if bounds:
                yield first, datetime.combine(first, bounds[0][0], IST).timestamp()
        first += timedelta(days=1)


def schedule(market, start, now):
    today = datetime.fromtimestamp(now, IST if market == 'nse' else UTC).date()
    first = datetime.fromtimestamp(start, IST if market == 'nse' else UTC).date()
    ticks = [(d, t) for d, t in sessions(market, first, today) if start < t <= now]
    cadence = RULES[market][1]
    return ticks[::cadence]


def score_panel(market, frame, trade_day, roster, actions):
    # Match the replay: NSE next session; Kraken skips the immediate UTC open.
    earlier = list(sessions(market, trade_day - timedelta(days=150), trade_day - timedelta(days=1)))
    end = -1 if market == 'nse' else -2
    dates = [day for day, _ in earlier[end-65:end]] + [earlier[end][0]]
    data = frame[frame.day.isin(dates) & frame.symbol.isin(roster)]
    if len(dates) != 66 or set(data.day) != set(dates) or set(data.symbol) != set(roster):
        raise ValueError('incomplete_recent_panel')
    prices = panel(data, market)
    scores = targets(prices, market)[RULES[market][0]].iloc[-1]
    if market == 'nse':
        for symbol in roster:
            if symbol not in actions['covered']:
                raise ValueError('corporate_actions_unavailable')
            if any(dates[-63].isoformat() <= e['date'] <= trade_day.isoformat()
                   for e in actions['covered'][symbol]['events']):
                scores.loc[symbol] = float('nan')
    return sorted((s for s, n in scores.items() if math.isfinite(n)), key=lambda s: (-scores[s], s)), dates[-1]


def shortlist(ranked, held, slots):
    retained = [s for s in held if s in ranked[:slots+2]]
    return (retained + [s for s in ranked if s not in retained])[:slots]


class Book:
    def __init__(self, db, market, now):
        self.db, self.market = db, market
        self.rule, _, self.slots, self.venue = RULES[market]
        db.row_factory = sqlite3.Row
        db.executescript('''pragma journal_mode=wal;
        create table if not exists config(market primary key, started real);
        create table if not exists cash(book primary key, balance integer);
        create table if not exists position(book, symbol, qty text, cost integer, primary key(book,symbol));
        create table if not exists plans(book, due integer, created real, origin, target, state, primary key(book,due));
        create table if not exists fills(id integer primary key, book, due integer, at real, symbol, side,
            quantity text, price text, fee integer, cash_delta integer, pnl integer, quote_at real, bid real, ask real,
            depth real, unique(book,due,symbol,side));
        create table if not exists checkpoints(at integer,book,equity integer,deployed integer, primary key(at,book));''')
        with db:
            db.execute('insert or ignore into config values(?,?)', (market, now))
            self.started = db.execute('select started from config where market=?', (market,)).fetchone()[0]
            if db.execute('select count(*) from config').fetchone()[0] != 1:
                raise ValueError('wrong_market_ledger')
            db.executemany('insert or ignore into cash values(?,?)',
                           [(b, self.venue.capital) for b in self.books])

    @property
    def books(self):
        return ('strategy', 'passive') if self.market == 'nse' else ('strategy', 'passive', 'passive_btc')

    def cash(self, book):
        return self.db.execute('select balance from cash where book=?', (book,)).fetchone()[0]

    def positions(self, book):
        return {r['symbol']: r for r in self.db.execute('select * from position where book=? order by rowid', (book,))}

    def plan(self, due, now, ranked, origin, roster):
        with self.db:
            for b in self.books:
                if b != 'strategy' and self.db.execute('select 1 from plans where book=?', (b,)).fetchone():
                    continue
                chosen = (shortlist(ranked, self.positions(b), self.slots) if b == 'strategy' else
                          ['XBTUSD'] if b == 'passive_btc' else sorted(roster))
                self.db.execute('insert or ignore into plans values(?,?,?,?,?,?)',
                                (b, due, now, str(origin), json.dumps(chosen), 'active'))

    def usable(self, q, now, after=0):
        return (quote_at(q, now) and q.epoch >= after and self.venue.session_open(now)
                and self.venue.session_open(q.epoch))

    def price(self, q, buy):
        p = D(str(q.ask if buy else q.bid)) * (1 + SLIP if buy else 1 - SLIP)
        if self.market == 'nse':
            from decimal import ROUND_UP
            p = p.quantize(D('.01'), rounding=ROUND_UP if buy else ROUND_DOWN)
        return p

    def terms(self, qty, q, buy):
        px = self.price(q, buy)
        gross = int(qty * px * UNIT)
        fee = int(self.venue.fee(gross, 'BUY' if buy else 'SELL'))
        return px, gross, fee

    def trade(self, book, due, now, symbol, q, qty, old=None):
        buy = old is None
        px, gross, fee = self.terms(qty, q, buy)
        delta = -gross-fee if buy else gross-fee
        if px <= 0 or gross <= 0 or (buy and -delta > self.cash(book)):
            return False
        if D(str(q.depth)) < qty * D(str(q.ask if buy else q.bid)):
            return False  # no simulated queue priority or fabricated partial fill
        side = 'BUY' if buy else 'SELL'
        pnl = None if buy else delta-old['cost']
        self.db.execute('insert into fills values(null,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (book,due,now,symbol,side,str(qty),str(px),fee,delta,pnl,q.epoch,q.bid,q.ask,q.depth))
        if buy:
            self.db.execute('insert into position values(?,?,?,?)', (book,symbol,str(qty),-delta))
        else:
            self.db.execute('delete from position where book=? and symbol=?', (book,symbol))
        self.db.execute('update cash set balance=balance+? where book=?', (delta, book))
        return True

    def value(self, b, quotes, now):
        cash = self.cash(b)
        mark = cash
        positions = self.positions(b)
        for symbol, p in positions.items():
            q = quotes.get(symbol)
            if not self.usable(q, now) or D(str(q.depth)) < D(p['qty']) * D(str(q.bid)):
                return None
            _, gross, fee = self.terms(D(p['qty']), q, False)
            mark += gross-fee
        return mark

    def step(self, quotes, now):
        with self.db:
            for book in self.books:
                plan = self.db.execute('select * from plans where book=? order by due desc limit 1', (book,)).fetchone()
                if plan is None or plan['state'] not in ('active', 'exit_pending'):
                    continue
                due, created = plan['due'], plan['created']
                after = max(due, created) + DELAY
                target = json.loads(plan['target'])
                positions = self.positions(book)
                for symbol, p in positions.items():
                    q = quotes.get(symbol)
                    if symbol not in target and self.usable(q, now, after):
                        self.trade(book,due,now,symbol,q,D(p['qty']),p)
                positions = self.positions(book)
                outstanding = bool(set(positions)-set(target))
                if now >= due + WINDOW:
                    state = 'exit_pending' if outstanding else 'window_closed'
                elif outstanding:
                    state = 'active'
                else:
                    nav = self.value(book,quotes,now)
                    realized = self.db.execute('select coalesce(sum(pnl),0) from fills where book=?',
                                               (book,)).fetchone()[0]
                    loss_cut = (realized <= -self.venue.loss_limit or
                                (nav is not None and nav <= self.venue.capital-self.venue.loss_limit))
                    slots = self.slots if book == 'strategy' else len(target)
                    if nav is not None and not (book == 'strategy' and loss_cut):
                        # Size all legs from a single liquidation NAV snapshot. Sell proceeds stay in this book.
                        for symbol in target:
                            q = quotes.get(symbol)
                            if symbol in positions or not self.usable(q,now,after):
                                continue
                            if book == 'strategy' and (q.ask > q.bid*(1+self.venue.max_spread)
                                    or q.turnover < self.venue.min_turnover):
                                continue
                            budget = min(self.cash(book), nav//slots)
                            px = self.price(q, True)
                            if px <= 0 or budget <= 0:
                                continue
                            fee = int(self.venue.fee(budget,'BUY'))
                            qty = (D(max(0,budget-fee-1))/UNIT/px).quantize(
                                self.venue.quantity_step, rounding=ROUND_DOWN)
                            if qty > 0:
                                self.trade(book,due,now,symbol,q,qty)
                    state = 'complete' if set(target) == set(self.positions(book)) else 'active'
                self.db.execute('update plans set state=? where book=? and due=?', (state,book,due))
            if self.venue.session_open(now):
                for book in self.books:
                    b = self.value(book,quotes,now)
                    if b is not None:
                        self.db.execute('insert or ignore into checkpoints values(?,?,?,?)',
                                        (int(now)//60*60,book,b,sum(p['cost'] for p in self.positions(book).values())))

    def report(self, quotes, now):
        result = {}
        for b in self.books:
            p = [r[0] for r in self.db.execute('select pnl from fills where book=? and pnl is not null order by id',(b,))]
            counts = self.db.execute('select count(*),coalesce(sum(fee),0) from fills where book=?',(b,)).fetchone()
            peak, dd = self.venue.capital, 0
            for eq, in self.db.execute('select equity from checkpoints where book=? order by at',(b,)):
                peak = max(peak,eq)
                dd = max(dd, 1-eq/peak)
            plan = self.db.execute('select * from plans where book=? order by due desc limit 1',(b,)).fetchone()
            equity = self.value(b,quotes,now)
            avg = self.db.execute('select avg(deployed) from checkpoints where book=?',(b,)).fetchone()[0]
            result[b] = dict(equity=equity, cash=self.cash(b), positions=len(self.positions(b)), fills=counts[0],
                             fees=counts[1], closes=len(p), realized=sum(p), expectancy=(sum(p)/len(p) if p else None),
                             win_rate=(sum(n>0 for n in p)/len(p) if p else None),
                             profit_factor=(sum(n for n in p if n>0)/-sum(n for n in p if n<0) if any(n<0 for n in p) else None),
                             return_net=(equity/self.venue.capital-1 if equity is not None else None),
                             sampled_drawdown=dd, utilization=(avg/self.venue.capital if avg is not None else None),
                             plan=dict(plan) if plan else None)
        return result


def daily_history(client, market, day, roster, feed=None, token=None):
    rows = []
    for s in roster:
        if market == 'kraken':
            data = request(client,'OHLC',pair=s,interval=1440)
            raw, = (v for k,v in data.items() if k != 'last')
            for ts,o,h,l,c,_,v,_ in raw[:-1]:
                d = datetime.fromtimestamp(ts, UTC).date()
                if d < day:
                    rows.append((d,s,*map(float,(o,h,l,c,v))))
        else:
            key = feed.master[s]
            if not key.startswith('NSE_EQ|INE'):
                raise ValueError('ordinary_equity_only')
            data = feed.request(f'/v3/historical-candle/{key}/days/1/{day-timedelta(days=1)}/{day-timedelta(days=145)}',token)
            for t,o,h,l,c,v,*_ in data['candles']:
                d = datetime.fromisoformat(t).astimezone(IST).date()
                if d < day:
                    rows.append((d,s,*map(float,(o,h,l,c,v))))
        time.sleep(.24)
    return pd.DataFrame(rows,columns=['day','symbol','o','h','l','c','v'])


def maybe_plan(book, client, roster, now, feed=None):
    ticks = schedule(book.market,book.started,now)
    if not ticks:
        return None
    day,due = ticks[-1]
    if now >= due+WINDOW or book.db.execute("select 1 from plans where book='strategy' and due=?",(due,)).fetchone():
        return None
    token = None
    if feed:
        token = get_analytics_token()
        if not token:
            raise ValueError('analytics_token_unavailable')
        feed.refresh(now)
    data = daily_history(client,book.market,day,roster,feed,token)
    actions = collect(client,token,roster) if feed else None
    done = time.time()
    if done >= due+WINDOW:
        raise ValueError('signal_data_arrived_after_execution_window')
    ranked, origin = score_panel(book.market,data,day,roster,actions)
    book.plan(due,done,ranked,origin,roster)
    return len(ranked)


def provider_cooldown(exc):
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code != 429:
        return 0
    wait = exc.response.headers.get('Retry-After', '')
    return max(60, int(wait)) if wait.isascii() and wait.isdecimal() else 60


def run(book, home, roster, *, planner=maybe_plan):
    def tick(quotes, *, feed=None, planning=True, status_error=None):
        nonlocal retry, checked, quota_until
        now = time.time()
        error = status_error
        if planning and now >= max(retry, quota_until):
            retry = now + 60
            try:
                if (n := planner(book,client,roster,now,feed)) is not None:
                    checked = n
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
                wait = provider_cooldown(exc)
                if wait:
                    quota_until = time.time() + wait
                error = ('provider_rate_limited' if wait else
                         'signal_context_unavailable' if isinstance(exc, ValueError) else type(exc).__name__)
        now = time.time()
        fresh = {s:q for s,q in quotes.items() if book.usable(q,now)}
        book.step(fresh,now)
        tmp = home/'status.tmp'
        tmp.write_text(json.dumps(dict(at=now,started=book.started,market=book.market,rule=book.rule,
                                       quotes=len(fresh), eligible_at_last_rebalance=checked,error=error,
                                       next_pending=[(str(d),t) for d,t in schedule(book.market,book.started,now)[-1:]],
                                       books=book.report(fresh,now),paper_only=True),allow_nan=False))
        tmp.replace(home/'status.json')

    retry, quota_until, checked = 0, 0, None
    with httpx.Client(timeout=8,trust_env=False,follow_redirects=False) as client:
        if book.market == 'nse':
            feed = Quotes(client)
            while True:
                now = time.time()
                quotes, error = {}, None
                opened = book.venue.session_open(now)
                if opened and now < quota_until:
                    error = 'provider_rate_limited'
                if opened and now >= quota_until:
                    try:
                        token = get_analytics_token()
                        if not token:
                            raise ValueError('analytics_token_unavailable')
                        feed.refresh(now)
                        quotes = feed.quote_batch(roster,token,clock_skew=.25)
                    except (httpx.HTTPError, ValueError, KeyError) as exc:
                        wait = provider_cooldown(exc)
                        if wait:
                            quota_until = time.time() + wait
                        error = 'provider_rate_limited' if wait else type(exc).__name__
                tick(quotes,feed=feed,planning=opened,status_error=error)
                time.sleep(8 if book.venue.session_open(now) else 30)
        inverse = {ROUTES[s]:s for s in roster}
        while True:
            try:
                with websocket('wss://ws.kraken.com/v2',open_timeout=10,max_queue=32) as ws:
                    ws.send(json.dumps(dict(method='subscribe',params=dict(channel='ticker',symbol=list(inverse),event_trigger='bbo'))))
                    latest, next_tick = {}, 0
                    while True:
                        try:
                            message = json.loads(ws.recv(timeout=2))
                        except TimeoutError:
                            message = {}
                        if message.get('method') == 'subscribe' and message.get('success') is False:
                            raise ValueError('subscription_rejected')
                        if message.get('channel') == 'ticker':
                            for r in message.get('data',[]):
                                s = inverse.get(r.get('symbol'))
                                q = parse_ticker(r)
                                if s and q and (s not in latest or q.epoch >= latest[s].epoch):
                                    latest[s] = q
                        if time.monotonic() >= next_tick:
                            tick(latest)
                            next_tick = time.monotonic() + 5
            except (WebSocketException, OSError, ValueError) as exc:
                tick({},planning=False,status_error=type(exc).__name__)
                time.sleep(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('market',choices=RULES)
    parser.add_argument('--home',required=True,type=Path)
    parser.add_argument('--nse-archive',type=Path)
    args = parser.parse_args()
    if args.market == 'nse' and (args.nse_archive is None or not args.nse_archive.is_file()):
        parser.error('Verified research archive required to freeze the NSE roster')
    roster = (tuple(sorted(load(args.nse_archive,'nse').symbol.unique())) if args.market == 'nse' else PAIRS)
    if args.market == 'nse' and (len(roster) != 20 or any(not s.endswith('.NS') for s in roster)):
        parser.error('The original 20-equity research roster is required')
    os.umask(0o077)
    args.home.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (args.home/'worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        config = args.home/'roster.json'
        expected = dict(market=args.market,roster=list(roster),rule=RULES[args.market][0])
        if config.exists():
            if json.loads(config.read_text()) != expected:
                parser.error('Existing experiment configuration does not match')
        else:
            with config.open('x') as out:
                json.dump(expected,out)
        with closing(sqlite3.connect(args.home/'swing.sqlite3')) as db:
            run(Book(db,args.market,time.time()),args.home,roster)


if __name__ == '__main__':
    main()
