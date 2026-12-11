"""Forward-only multi-market paper simulation. No order/executor dependency."""
from contextlib import closing
from decimal import Decimal, ROUND_CEILING
import json
import math
import sqlite3
from pathlib import Path
import time

from app.intel.paper_market import KRAKEN, UNIT

MODELS = ('lightgbm', 'catboost', 'kronos-mlx')
CAPITAL = KRAKEN.capital
DELAY = 5
MAX_QUOTE_AGE = 15
MAX_PUBLICATION_AGE = 90
MAX_FEATURE_AGE = 1200
MIN_REMAINING = 120
BUFFER = Decimal('.001')
STOP = Decimal('.03')
D = Decimal


def quote_at(q, now):
    return (q is not None and all(map(math.isfinite, (q.epoch,q.bid,q.ask,q.depth)))
            and 0 <= now-q.epoch <= MAX_QUOTE_AGE and 0 < q.bid <= q.ask and q.depth > 0)


def sale(qty, bid, market, *, buy_gross=None, opened=None, now=None):
    price = market.price(D(str(bid)), 'SELL')
    gross = int(qty * price * UNIT)
    fee = int(market.sell_fee(gross, buy_gross=buy_gross, opened=opened, now=now))
    return gross-fee, price, fee


class ModelPaper:
    def __init__(self, path, source, market=KRAKEN, *, models=MODELS):
        self.models = tuple(models)
        if not self.models or len(set(self.models)) != len(self.models):
            raise ValueError('Expected a nonempty, unique model roster')
        self.path = Path(path)
        self.source = Path(source)
        self.market = market
        if self.path.resolve() == self.source.resolve():
            raise ValueError('Paper ledger must be separate from its prediction source')
        with closing(self.connect()) as db, db:
            db.execute('pragma journal_mode=wal')
            db.execute('create table if not exists ledger_market(name text not null)')
            db.execute('begin immediate')
            registered = db.execute('select name from ledger_market').fetchone()
            legacy = db.execute("select 1 from sqlite_master where name='books'").fetchone()
            if ((registered and registered[0] != market.name) or
                    (not registered and legacy and market.name != 'crypto')):
                raise ValueError('Paper ledger market mismatch')
            if not registered:
                db.execute('insert into ledger_market values(?)', (market.name,))
            db.executescript('''
            create table if not exists books(model text primary key,cash integer not null,created real not null);
            create table if not exists forecasts(id integer primary key, model text not null, version text not null,
                symbol text not null, feature_ts integer not null, published real not null, expires real not null,
                anchor real not null, expected real not null, state text not null, due real, actual real);
            create index if not exists active_forecasts on forecasts(state,due);
            create index if not exists forecast_symbol on forecasts(model,symbol,feature_ts);
            create table if not exists positions(model text,symbol text,forecast integer not null unique,
                quantity text not null,cost integer not null,expires real not null,exit_due real,exit_reason text,
                primary key(model,symbol));
            create table if not exists events(id integer primary key,model text not null,forecast integer not null,
                at real not null, action text not null,reason text not null,detail text not null);
            create index if not exists forecast_events on events(forecast,action,reason);
            create table if not exists fills(id integer primary key,model text not null,forecast integer not null,
                side text not null,at real not null,price text not null,quantity text not null,
                fee integer not null,cash_delta integer not null,pnl integer,unique(forecast,side));
            create index if not exists model_fills on fills(model,side);
            create index if not exists unsettled_forecasts on forecasts(feature_ts) where actual is null;
            ''')
            existing = {row[0] for row in db.execute('select model from books')}
            if existing - set(self.models):
                raise ValueError('Paper ledger model roster mismatch')
            db.executemany('insert or ignore into books values(?,?,?)', ((m,market.capital,time.time()) for m in self.models))

    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def event(db, f, now, action, reason, **detail):
        db.execute('insert into events(model,forecast,at,action,reason,detail) values(?,?,?,?,?,?)',
                   (f['model'],f['id'],now,action,reason,json.dumps(detail,allow_nan=False)))

    @staticmethod
    def state(db, f, state, due=None):
        db.execute('update forecasts set state=?, due=? where id=?', (state,due,f['id']))

    def held(self):
        with closing(self.connect()) as db:
            return {r[0] for r in db.execute('select distinct symbol from positions')}

    def step(self, quotes, now, *, entries=True):
        source_uri = self.source.resolve().as_uri() + '?mode=ro'
        with closing(self.connect()) as db, db:
            has_source = self.source.is_file()
            if has_source:
                db.execute('attach database ? as learning', (source_uri,))
            db.execute('begin immediate')
            if has_source:
                exists = db.execute("select 1 from learning.sqlite_master where name='paper_publications'").fetchone()
                if exists:
                    self.receive(db, now)
            self.exit_positions(db, quotes, now)
            for f in db.execute("select * from forecasts where state='pending' order by expected desc,id").fetchall():
                if entries:
                    self.entry(db, f, quotes.get(f['symbol']), now)
                else:
                    self.reject(db,f,now,'entries_disabled')

    def receive(self, db, now):
        cursor = db.execute('select coalesce(max(id),0) from forecasts').fetchone()[0]
        for r in db.execute('''select id,model,version,symbol,feature_ts,published,expires,anchor,expected
            from learning.paper_publications where id>? order by id limit 1024''', (cursor,)).fetchall():
            db.execute("insert into forecasts values(?,?,?,?,?,?,?,?,?,'pending',?,null)", (*r,now+DELAY))
            self.event(db,r,now,'FORECAST','published')
            if (r['model'] not in self.models or not r['symbol'].endswith(self.market.suffix)
                    or not all(map(math.isfinite,(r['published'],r['expires'],r['anchor'],r['expected'])))
                    or r['anchor'] <= 0 or r['expected'] <= -1):
                self.reject(db,r,now,'invalid_forecast')
            elif (not 0 <= now-r['published'] <= MAX_PUBLICATION_AGE
                  or not 300 <= r['published']-r['feature_ts'] <= MAX_FEATURE_AGE
                  or r['expires']-now < MIN_REMAINING):
                self.reject(db,r,now,'stale_forecast')
            elif db.execute('''select 1 from forecasts where id<? and model=? and symbol=? and feature_ts>?
                                and state!='rejected' limit 1''', (r['id'],r['model'],r['symbol'],r['feature_ts'])).fetchone():
                self.reject(db,r,now,'out_of_order_forecast')
            else:
                for older in db.execute('''select * from forecasts where id<? and model=? and symbol=?
                        and state='pending' and feature_ts<=?''', (r['id'],r['model'],r['symbol'],r['feature_ts'])).fetchall():
                    self.reject(db,older,now,'superseded_forecast')
                if r['expected'] >= 0:
                    continue
                if self.queue_exit(db,r['model'],r['symbol'],now,'negative_forecast',r['id']):
                    self.event(db,r,now,'SELL','negative_forecast_exit_queued')
                    self.state(db,r,'exit_signal')
                else:
                    self.reject(db,r,now,'negative_forecast_no_available_position')
        # Keep the publisher's candle-close outcome distinct from executable P&L.
        settled = db.execute('''select f.*,p.actual as observed from forecasts f
            join learning.predictions p on p.version=f.version and p.symbol=f.symbol and p.ts=f.feature_ts
            where f.actual is null and p.actual is not null limit 128''').fetchall()
        for f in settled:
            if math.isfinite(f['observed']):
                db.execute('update forecasts set actual=? where id=?', (f['observed'],f['id']))
                self.event(db,f,now,'SETTLED','candle_return',actual=f['observed'])

    def reject(self, db, f, now, reason, **detail):
        self.state(db,f,'rejected')
        self.event(db,f,now,'HOLD',reason,**detail)

    def entry(self, db, f, q, now):
        if now < f['due']:
            return
        if now-f['published'] > MAX_PUBLICATION_AGE or f['expires']-now < MIN_REMAINING:
            self.reject(db,f,now,'fresh_delayed_quote_unavailable')
            return
        if not self.market.entry_session(now, f['expires']):
            self.reject(db,f,now,'session_closed_or_horizon_crosses_close')
            return
        if not self.executable(q,now) or q.epoch < f['due']:
            return
        price = self.market.price(D(str(q.ask)), 'BUY')
        qty = self.market.buy_size(price)
        gross = int((qty*price*UNIT).to_integral_value(rounding=ROUND_CEILING))
        fee = int(self.market.fee(gross, 'BUY'))
        cost = gross+fee
        target_bid = D(str(f['anchor']))*(1+D(str(f['expected'])))*D(str(q.bid))/D(str(q.ask))
        projected = sale(qty, target_bid, self.market, buy_gross=gross, opened=now, now=f['expires'])[0] if qty else 0
        net = D(projected)/cost-1 if cost else D(-1)
        detail = dict(net=float(net),bid=q.bid,ask=q.ask,depth=q.depth,quote_at=q.epoch)
        if (q.ask > q.bid*(1+self.market.max_spread) or q.depth < self.market.lot/UNIT
                or not qty or getattr(q, 'turnover', 0) < self.market.min_turnover):
            self.reject(db,f,now,'spread_or_depth',**detail)
            return
        if f['expected'] <= 0 or net <= BUFFER:
            self.reject(db,f,now,'edge_below_cost_and_buffer',**detail)
            return
        positions = db.execute('select symbol,expires from positions where model=?',(f['model'],)).fetchall()
        if self.market.square_off_at(now) is not None and any(
                self.market.square_off_at(p['expires']) != self.market.square_off_at(now) for p in positions):
            self.reject(db,f,now,'unresolved_prior_session_exit',**detail)
            return
        if len(positions) >= self.market.max_pos or any(p[0] == f['symbol'] for p in positions):
            self.reject(db,f,now,'position_limit_or_duplicate',**detail)
            return
        cash = db.execute('select cash from books where model=?',(f['model'],)).fetchone()[0]
        pnl = db.execute('select coalesce(sum(pnl),0) from fills where model=? and side=\'SELL\'',(f['model'],)).fetchone()[0]
        if pnl <= -self.market.loss_limit or cost > min(cash,self.market.lot):
            self.reject(db,f,now,'loss_or_cash_limit',**detail)
            return
        db.execute('update books set cash=cash-? where model=?',(cost,f['model']))
        db.execute('insert into positions values(?,?,?,?,?,?,null,null)',
                   (f['model'],f['symbol'],f['id'],str(qty),cost,f['expires']))
        self.fill(db,f,now,'BUY',price,qty,fee,-cost,None,'cost_clearing_forecast',**detail)
        self.state(db,f,'filled')

    def queue_exit(self, db, model, symbol, now, reason, trigger=None):
        p = db.execute('select * from positions where model=? and symbol=? and exit_due is null',(model,symbol)).fetchone()
        if p is None:
            return False
        db.execute('update positions set exit_due=?,exit_reason=? where model=? and symbol=?',
                   (now+DELAY,reason,model,symbol))
        self.event(db,dict(model=model,id=p['forecast']),now,'EXIT_PENDING',reason,trigger_forecast=trigger)
        return True

    def executable(self, quote, now):
        return (quote_at(quote, now) and self.market.session_open(now)
                and self.market.session_open(quote.epoch) and self.market.price(D(str(quote.bid)), 'SELL') > 0)

    @staticmethod
    def position_query():
        return ("select p.*, b.at as opened, b.fee as entry_fee from positions p "
                "join fills b on b.forecast=p.forecast and b.side='BUY'")

    def liquidation(self, position, quote, now):
        return sale(D(position['quantity']), quote.bid, self.market,
                    buy_gross=position['cost']-position['entry_fee'], opened=position['opened'], now=now)

    def exit_positions(self, db, quotes, now):
        for p in db.execute(self.position_query()).fetchall():
            q = quotes.get(p['symbol'])
            valid = self.executable(q,now)
            qty = D(p['quantity'])
            f = dict(model=p['model'],id=p['forecast'])
            if valid:
                proceeds,price,fee = self.liquidation(p,q,now)
            if p['exit_due'] is None:
                cutoff = self.market.square_off_at(p['opened'])
                reason = ('session_square_off' if cutoff is not None and now >= cutoff else
                          'horizon' if now >= p['expires'] else
                          'net_stop' if valid and D(proceeds) <= p['cost']*(1-STOP) else None)
                if reason:
                    self.queue_exit(db,p['model'],p['symbol'],now,reason)
                continue
            if now < p['exit_due']:
                continue
            blocked = ('no_fresh_delayed_exit_quote' if not valid or q.epoch < p['exit_due'] else
                       'insufficient_exit_depth' if D(str(q.depth)) < qty*D(str(q.bid)) else None)
            if blocked:
                # Record each distinct blocker once per position, not once per poll.
                if not db.execute("select 1 from events where forecast=? and action='EXIT_BLOCKED' and reason=?",
                                  (f['id'],blocked)).fetchone():
                    self.event(db,f,now,'EXIT_BLOCKED',blocked)
                continue
            db.execute('update books set cash=cash+? where model=?',(proceeds,p['model']))
            db.execute('delete from positions where model=? and symbol=?',(p['model'],p['symbol']))
            self.fill(db,f,now,'SELL',price,qty,fee,proceeds,proceeds-p['cost'],p['exit_reason'],
                      bid=q.bid,ask=q.ask,depth=q.depth,quote_at=q.epoch)
            self.state(db,f,'closed')

    def fill(self, db, f, now, side, price, qty, fee, delta, pnl, reason, **detail):
        db.execute('insert into fills(model,forecast,side,at,price,quantity,fee,cash_delta,pnl) values(?,?,?,?,?,?,?,?,?)',
                   (f['model'],f['id'],side,now,str(price),str(qty),fee,delta,pnl))
        self.event(db,f,now,side,reason,price=str(price),quantity=str(qty),fee=fee,cash_delta=delta,pnl=pnl,**detail)

    def report(self, quotes, now, after=None):
        with closing(self.connect()) as db, db:
            db.execute('begin')
            result = []
            for b in db.execute('select * from books order by model'):
                positions = []
                for p in db.execute(self.position_query()+' where p.model=?',(b['model'],)):
                    q = quotes.get(p['symbol'])
                    qty = D(p['quantity'])
                    mark = (self.liquidation(p,q,now)[0] if self.executable(q,now) and D(str(q.depth)) >= qty*D(str(q.bid)) else None)
                    positions.append({**{k: p[k] for k in p.keys() if k not in ('entry_fee', 'opened')},
                                      'net_liquidation_value': mark})
                equity = None if any(p['net_liquidation_value'] is None for p in positions) else b['cash']+sum(p['net_liquidation_value'] for p in positions)
                result.append(dict(b,initial_capital=self.market.capital,equity=equity,positions=positions,
                    realized=db.execute('select coalesce(sum(pnl),0) from fills where model=?',(b['model'],)).fetchone()[0],
                    fees=db.execute('select coalesce(sum(fee),0) from fills where model=?',(b['model'],)).fetchone()[0]))
            versions = [dict(r) for r in db.execute('''select f.model,f.version,f.expires-f.feature_ts-300 horizon_seconds,count(*) forecasts,count(f.actual) settled,
                avg(abs(f.actual-f.expected)) mae,count(b.id) entries,count(s.id) exits,
                coalesce(sum(s.pnl),0) net_realized,coalesce(sum(b.fee),0)+coalesce(sum(s.fee),0) fees
                from forecasts f left join fills b on b.forecast=f.id and b.side='BUY'
                left join fills s on s.forecast=f.id and s.side='SELL' group by f.model,f.version,horizon_seconds
                order by max(f.published) desc limit 100''')]
            sql = '''select e.*,f.version,f.symbol,f.feature_ts,f.published,f.expires,f.anchor,f.expected
                     from events e join forecasts f on f.id=e.forecast'''
            rows = (db.execute(sql+' order by e.id desc limit 100').fetchall() if after is None else
                    db.execute(sql+' where e.id>? order by e.id limit 100',(after,)).fetchall())
            return dict(paper_only=True,money_unit=self.market.money_unit,market=self.market.name,books=result,versions=versions,
                        events=[dict(r,detail=json.loads(r['detail'])) for r in rows])
