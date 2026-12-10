"""Decision-time feature and executable-label journal; no trading ledger or broker writes."""
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_CEILING
import json
import math
import sqlite3
import time

from app.intel.model_paper import DELAY, quote_at, sale
from app.intel.paper_market import UNIT

STEP = 300
HORIZON = 1800
ENTRY_WINDOW = 30
EXIT_WINDOW = 90
CONTEXT_AGE = 90
PEER_MINIMUM = 5


@dataclass(frozen=True)
class Bar:
    ts: int
    h: float
    l: float
    c: float
    v: float


class Features:
    """Bounded per-symbol state; do not repeat rolling calculations on quote updates."""

    def __init__(self, *, minimum=25, session=None):
        if not 13 <= minimum <= 25:
            raise ValueError('Feature window must support 12-bar returns')
        self.minimum, self.session = minimum, session
        self.bars = deque(maxlen=25)
        self.value = None
        self.ready_at = 0

    def append(self, bar, seen):
        if (bar.ts % STEP or bar.ts + STEP > seen or
                not all(map(math.isfinite, (bar.h, bar.l, bar.c, bar.v))) or
                not 0 < bar.l <= bar.c <= bar.h or bar.v < 0):
            return False
        if self.bars and bar.ts <= self.bars[-1].ts:
            return False
        if self.bars and (bar.ts != self.bars[-1].ts + STEP or
                          self.session and self.session(bar.ts) != self.session(self.bars[-1].ts)):
            self.bars.clear()
        self.bars.append(bar)
        self.value = None
        self.ready_at = seen
        if len(self.bars) >= self.minimum:
            bars = list(self.bars)
            ret = [b.c / a.c - 1 for a, b in zip(bars, bars[1:])]
            rms = [math.sqrt(sum(x*x for x in ret[-n:])/n) for n in (6, len(ret))]
            self.value = {**{f'ret{n}': bar.c/bars[-1-n].c-1 for n in (1, 3, 6, 12)},
                          'vol_short': rms[0], 'vol_long': rms[1],
                          'vol_ratio': rms[0]/max(rms[1], 1e-8),
                          'bar_range': (bar.h-bar.l)/bar.c,
                          'relative_volume': math.log1p(bar.v)-sum(math.log1p(b.v) for b in bars[:-1])/len(ret)}
        return True


def median(xs):
    ordered = sorted(xs)
    n = len(ordered)
    return (ordered[(n-1)//2] + ordered[n//2]) / 2


def features_at(state, peers, quote, now):
    if not state.value or not quote_at(quote, now):
        return None
    bar = state.bars[-1]
    # Never treat a late-arriving or unclosed context as decision-time training data.
    if not 0 <= now - (bar.ts + STEP) <= CONTEXT_AGE or quote.epoch < bar.ts + STEP:
        return None
    cohort = [p.value['ret3'] for p in peers if p is not state and p.value and
              p.bars[-1].ts == bar.ts and p.ready_at <= now]
    drift = median(cohort) if len(cohort) >= PEER_MINIMUM else 0.
    dispersion = median([abs(x-drift) for x in cohort]) if len(cohort) >= PEER_MINIMUM else 0.
    mid = (quote.ask+quote.bid)/2
    return {**state.value, 'peer_drift': drift, 'peer_dispersion': dispersion,
            'relative_strength': state.value['ret3']-drift if len(cohort) >= PEER_MINIMUM else 0.,
            'peer_available': float(len(cohort) >= PEER_MINIMUM),
            'quote_move': mid/bar.c-1, 'quote_spread': (quote.ask-quote.bid)/mid,
            'quote_depth': math.log1p(quote.depth), 'quote_turnover': math.log1p(max(0, quote.turnover)),
            'quote_age': now-quote.epoch}


class Journal:
    def __init__(self, path, market, protocol='decision-time-v1'):
        self.path, self.market = path, market
        with closing(self.connect()) as db, db:
            db.execute('pragma journal_mode=wal')
            db.executescript('''
                create table if not exists identity(market text primary key, protocol text not null);
                create table if not exists samples(
                    id integer primary key, symbol text not null, bar integer not null,
                    first_seen real not null, decision real not null, decision_quote real not null,
                    features text not null, incumbent text not null, forecast real, forecast_version text,
                    state text not null default 'entry',
                    entry_at real, entry_quote real, entry_bid real, entry_ask real, entry_depth real,
                    entry_turnover real,
                    quantity text, buy_gross integer, buy_fee integer,
                    exit_at real, exit_quote real, exit_bid real, exit_ask real, exit_depth real,
                    proceeds integer, sell_fee integer, net real,
                    unique(symbol,bar));
                create index if not exists actionable on samples(state,decision) where state in ('entry','exit');
            ''')
            db.execute('insert or ignore into identity values (?,?)', (market.name, protocol))
            if [tuple(r) for r in db.execute('select * from identity')] != [(market.name,protocol)]:
                raise ValueError('Decision-time journal identity mismatch')

    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        return db

    def record(self, db, symbol, state, q, now, x, incumbent, prediction):
        value, version = prediction if prediction is not None else (None, None)
        return db.execute('''insert or ignore into samples(symbol,bar,first_seen,decision,decision_quote,
                          features,incumbent,forecast,forecast_version) values(?,?,?,?,?,?,?,?,?)''',
                          (symbol,state.bars[-1].ts,state.ready_at,now,q.epoch,
                           json.dumps(x,allow_nan=False),json.dumps(incumbent,allow_nan=False),value,version)).rowcount

    def advance(self, db, quotes, now, *, metrics=None):
        market = self.market
        rows = db.execute("select * from samples where state in ('entry','exit') order by decision").fetchall()
        for row in rows:
            entry = row['state'] == 'entry'
            due = row['decision'] + DELAY if entry else row['entry_at'] + HORIZON
            if now < due:
                continue
            if now > due + (ENTRY_WINDOW if entry else EXIT_WINDOW):
                db.execute('update samples set state=? where id=?',
                           ('entry_missing' if entry else 'exit_missing', row['id']))
                continue
            q = quotes.get(row['symbol'])
            if (not quote_at(q, now) or q.epoch < due or not market.session_open(now)
                    or not market.session_open(q.epoch)):
                continue
            if entry:
                px = market.price(D(str(q.ask)), 'BUY')
                qty = market.buy_size(px)
                gross = int((qty*px*UNIT).to_integral_value(rounding=ROUND_CEILING))
                fee = int(market.fee(gross, 'BUY'))
                usable = (qty > 0 and 0 < gross+fee <= market.lot and q.depth >= market.lot/UNIT
                          and q.ask <= q.bid*(1+market.max_spread) and q.turnover >= market.min_turnover
                          and market.entry_session(now, now+HORIZON))
                if usable and metrics is not None:
                    metrics['entry_delay_s'].append(now-row['decision'])
                db.execute('''update samples set state=?,entry_at=?,entry_quote=?,entry_bid=?,entry_ask=?,
                              entry_depth=?,entry_turnover=?,quantity=?,buy_gross=?,buy_fee=? where id=?''',
                           ('exit' if usable else 'entry_unexecutable',now,q.epoch,q.bid,q.ask,q.depth,q.turnover,
                            str(qty),gross,fee,row['id']))
            else:
                qty = D(row['quantity'])
                if q.depth < qty*D(str(q.bid)):
                    continue
                proceeds, _, fee = sale(qty,q.bid,market,buy_gross=row['buy_gross'],opened=row['entry_at'],now=now)
                cost = row['buy_gross'] + row['buy_fee']
                if metrics is not None:
                    metrics['exit_delay_s'].append(now-due)
                db.execute('''update samples set state='settled',exit_at=?,exit_quote=?,exit_bid=?,exit_ask=?,
                              exit_depth=?,proceeds=?,sell_fee=?,net=? where id=?''',
                           (now,q.epoch,q.bid,q.ask,q.depth,proceeds,fee,(proceeds-cost)/cost,row['id']))
