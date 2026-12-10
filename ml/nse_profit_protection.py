"""Paper-only exit research. No execution adapters or writes to source databases."""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal as D
from math import isfinite
from pathlib import Path
import sqlite3
from statistics import mean
from zoneinfo import ZoneInfo

from app.core.market_calendar import active_session_end
from app.intel.nse_equity_costs import delivery_order

IST = ZoneInfo('Asia/Kolkata')
STEP = 300
# Fixed economic hypotheses, not optimized against December 8.
POLICIES = ('hold', 'watermark', 'atr', 'partial', 'momentum', 'rotation')
SLIP = D('.0005')


def day(t):
    return datetime.fromtimestamp(t, IST).date().isoformat()


def session(t):
    return active_session_end(datetime.fromtimestamp(t, timezone.utc))


def ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=3)


def baseline(path):
    with closing(ro(path)) as db:
        db.execute('begin')
        ident, cash, capital = db.execute('''select id,cash_balance,initial_capital from portfolios
                                            where is_active order by id desc limit 1''').fetchone()
        qty = defaultdict(float)
        last = 0
        for symbol, side, size, filled in db.execute('''select symbol,side,quantity,filled_at from trades
                                                       where portfolio_id=? order by filled_at,id''', (ident,)):
            if side not in ('buy', 'sell'):
                raise ValueError('Unknown fill side')
            qty[symbol] += size if side == 'buy' else -size
            stamp = datetime.fromisoformat(filled)
            last = int((stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp())
        positions = dict(db.execute('select symbol,quantity from positions where portfolio_id=?', (ident,)))
        if {s:q for s,q in qty.items() if q} != positions or not positions or any(
                n <= 0 or int(n) != n for n in positions.values()):
            raise ValueError('Operational fills and whole-share positions do not reconcile')
        marks = db.execute('''select observed_at,equity/100. from portfolio_valuations
                              where market='nse' and portfolio_id=? and observed_at>? and cash=? order by observed_at''',
                           (ident,last,round(cash*100))).fetchall()
    return cash, capital, {s:int(n) for s,n in positions.items()}, last, marks


@dataclass(frozen=True)
class Bar:
    o: float
    h: float
    l: float
    c: float
    v: float


def tape(paths, symbols):
    rows = defaultdict(dict)
    for path in paths:
        with closing(ro(path)) as db:
            for s in symbols:
                for t,*values in db.execute('''select ts,o,h,l,c,v from bars where market='nse'
                        and source='upstox_v3' and symbol=? order by ts''', (s,)):
                    o,h,l,c,v = values
                    if t % STEP == 0 and all(map(isfinite,values)) and 0 < l <= min(o,c) <= max(o,c) <= h and v > 0:
                        rows[t][s] = Bar(*values)
    return dict(sorted(rows.items()))


def quote_prices(bid, ask):
    return (D(str(bid))*(1-SLIP)).quantize(D('.01'), rounding='ROUND_FLOOR'), (
        D(str(ask))*(1+SLIP)).quantize(D('.01'), rounding='ROUND_CEILING')


def transaction(q, price, side):
    value = q * price
    fee = delivery_order(value, side)
    return (value-fee if side == 'SELL' else value+fee), fee


class Experiment:
    def __init__(self, policy, cash, qty):
        self.policy, self.cash, self.qty = policy, D(str(cash)), dict(qty)
        self.roster = dict(qty)
        self.pending = self.high = self.start = None
        self.peaks, self.events, self.partial = {}, [], set()
        self.reentry_after = 0
        self.last_equity = None
        self.max_drawdown = 0.
        self.mark_high = 0.
        self.max_lag_vs_hold = 0.

    def mark(self, prices):
        value = float(self.cash) + sum(n*prices[s] for s,n in self.qty.items())
        self.last_equity = value
        self.mark_high = max(self.mark_high,value)
        self.max_drawdown = max(self.max_drawdown,1-value/self.mark_high)
        return value

    def signal(self, t, histories):
        prices = {s:bs[-1].c for s,bs in histories.items()}
        nav = self.mark(prices)
        self.start = nav if self.start is None else self.start
        self.high = max(self.start if self.high is None else self.high,nav)
        for s in self.qty:
            self.peaks[s] = max(self.peaks.get(s,prices[s]),prices[s])
        if self.pending or self.policy == 'hold':
            return
        # Features use only already completed, contiguous same-session bars.
        returns = {s:bs[-1].c/bs[0].c-1 for s,bs in histories.items() if len(bs) == 13}
        atr = {s:mean(max(b.h-b.l,abs(b.h-a.c),abs(b.l-a.c)) for a,b in zip(bs,bs[1:]))
               for s,bs in histories.items() if len(bs) == 13}
        sells, buys = {}, {}
        gain = self.high-self.start
        if self.policy in ('watermark','partial') and gain >= .005*self.start and self.high-nav >= max(.0025*self.start,.35*gain):
            sells = {s:(n if self.policy == 'watermark' else n//2) for s,n in self.qty.items()
                     if self.policy == 'watermark' or (s not in self.partial and n >= 2)}
        if self.policy == 'atr':
            sells = {s:n for s,n in self.qty.items() if s in atr and atr[s] > 0
                     and prices[s] <= self.peaks[s]-max(3*atr[s],.01*self.peaks[s])}
        if self.policy == 'momentum':
            sells = {s:n for s,n in self.qty.items() if len(returns)==len(self.roster)
                     and returns[s] < -.0075 and returns[s] < mean(returns.values())-.003}
        if self.policy == 'rotation' and t >= self.reentry_after and len(returns)==len(self.roster):
            outranked = min(self.qty, key=lambda s:(returns[s],s)) if self.qty else None
            choices = [s for s in self.roster if s not in self.qty]
            if outranked and returns[outranked] < -.0075 and not choices:
                sells = {outranked:self.qty[outranked]}  # Risk exit; no replacement is assumed available.
            elif choices:
                target = max(choices,key=lambda s:(returns[s],s))
                edge = returns[target]-max(0.,returns.get(outranked,0.))
                if edge >= .0125:
                    # A deliberately discounted momentum proxy, not a calibrated return forecast.
                    buys = {target:(self.roster[target],edge*.5)}
                    if outranked and returns[outranked] < -.0075:
                        sells = {outranked:self.qty[outranked]}
        if sells or buys:
            self.pending = (t,sells,buys)

    def execute(self,t,quotes):
        """Quotes map symbol to (epoch,bid,ask,displayed INR). No partial baskets."""
        if not self.pending:
            return
        signal,sells,buys = self.pending
        if t < signal+5:
            return
        if t > signal+2*STEP or session(t) != session(signal) or not session(t):
            self.events.append(dict(at=t,signal=signal,result='expired'))
            self.pending = None
            return
        prices = {}
        for s in sells.keys() | buys.keys():
            if s not in quotes:
                return
            epoch,bid,ask,depth = quotes[s]
            if not all(map(isfinite,(epoch,bid,ask,depth))) or not (signal+5 <= epoch <= t and t-epoch <= 15
                       and session(epoch)==session(t) and 0 < bid <= ask <= bid*1.006 and depth > 0):
                return
            prices[s] = (*quote_prices(bid,ask),depth)
        actions = []
        for s,n in sells.items():
            p,_,depth = prices[s]
            if p <= 0 or n*p > depth:
                return
            actions.append((s,n,p,'SELL'))
        funds = self.cash+sum(transaction(n,p,side)[0] for _,n,p,side in actions)
        sell_friction = sum(n*D(str((quotes[s][1]+quotes[s][2])/2))-transaction(n,p,side)[0]
                            for s,n,p,side in actions)
        for s,(cap,edge) in buys.items():
            bid,ask,depth = prices[s]
            n = min(cap,int(funds/ask),int(D(str(depth))/ask))
            while n and transaction(n,ask,'BUY')[0] > funds:
                n -= 1
            if not n or bid <= 0:
                self.events.append(dict(at=t,signal=signal,result='unaffordable'))
                self.pending = None
                return
            cost,_ = transaction(n,ask,'BUY')
            proceeds,_ = transaction(n,bid,'SELL')
            if cost*D(str(edge)) <= cost-proceeds+sell_friction+cost*D('.002'):
                self.events.append(dict(at=t,signal=signal,result='below_cost_buffer'))
                self.pending = None
                return
            actions.append((s,n,ask,'BUY'))
        for s,n,p,side in actions:
            amount,fee = transaction(n,p,side)
            if side=='SELL':
                self.cash += amount
                self.qty[s] -= n
                self.partial.add(s)
                if not self.qty[s]:
                    del self.qty[s]
                    self.peaks.pop(s,None)
            else:
                self.cash -= amount
                self.qty[s] = n
            self.events.append(dict(at=t,signal=signal,result=side,symbol=s,qty=n,price=float(p),fee=float(fee)))
        self.pending = None
        self.reentry_after = t+3600


def histories(rows,t,symbols):
    if t not in rows or any(s not in rows[t] for s in symbols):
        return {}
    result = {s:[] for s in symbols}
    sid = session(t)
    for at in range(t,t-13*STEP,-STEP):
        if sid is None or session(at) != sid or at not in rows or any(s not in rows[at] for s in symbols):
            break
        for s in symbols:
            result[s].insert(0,rows[at][s])
    return result if all(result.values()) else {}


def historical_books(rows, cash, qty, first, end, spread_bp):
    books = {p:Experiment(p,cash,qty) for p in POLICIES}
    half = spread_bp/20000
    for t,bars in rows.items():
        if t < first or t+STEP > end or not session(t) or session(t)!=session(t+STEP-1) or any(s not in bars for s in qty):
            continue
        hs = histories(rows,t,qty)
        # Next full bar open strictly after signal. Depth is not invented: an
        # infinite market is NOT assumed; this is a capped-notional cost proxy.
        proxy = {s:(t,b.o*(1-half),b.o*(1+half),25_000.) for s,b in bars.items() if s in qty}
        for book in books.values():
            book.execute(t,proxy)
            if hs:
                book.signal(t+STEP,hs)
        if hs:
            compare_marks(books)
    return books


def compare_marks(books):
    hold = books['hold'].last_equity
    for b in books.values():
        b.max_lag_vs_hold = max(b.max_lag_vs_hold,hold-b.last_equity)


def summary(books):
    hold = books['hold'].last_equity
    return {p:dict(equity=b.last_equity,vs_hold=None if hold is None or b.last_equity is None else b.last_equity-hold,
                   drawdown_pct=100*b.max_drawdown, max_lag_vs_hold=b.max_lag_vs_hold,
                   fees=sum(e.get('fee',0) for e in b.events),
                   sells=sum(e['result']=='SELL' for e in b.events), buys=sum(e['result']=='BUY' for e in b.events),
                   blocked=sum(e['result'] not in ('SELL','BUY') for e in b.events)) for p,b in books.items()}
