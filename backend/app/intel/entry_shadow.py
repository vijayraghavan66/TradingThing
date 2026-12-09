"""Prospective entry-policy comparison. No accounts, positions, or order dispatch."""
from contextlib import closing
from decimal import Decimal as D, ROUND_CEILING
import json
import math
from pathlib import Path
import sqlite3
from statistics import median

from app.intel.model_paper import (BUFFER, DELAY, MAX_FEATURE_AGE, MAX_PUBLICATION_AGE,
                                    MIN_REMAINING, quote_at, sale)
from app.intel.paper_market import UNIT

POLICIES = ('legacy_target', 'repricing_cap', 'refresh_on_adverse', 'momentum_relative')
STEP = 300
ADVERSE = D('.0025')
REFRESH_WINDOW = 600
EXIT_WINDOW = 90
MIN_PEERS = 5
PROTOCOL = 'entry-shadow-v1'


def readonly(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    db.execute('pragma query_only=on')
    return db


def forecast_block(f, market, now):
    if (not f['symbol'].endswith(market.suffix) or
            not all(math.isfinite(f[k]) for k in ('anchor', 'expected', 'published', 'expires')) or
            f['anchor'] <= 0 or f['expected'] <= -1 or f['feature_ts'] % STEP or f['expires'] <= f['feature_ts'] + STEP):
        return 'invalid_forecast'
    if (not 0 <= now - f['published'] <= MAX_PUBLICATION_AGE or
            not STEP <= f['published'] - f['feature_ts'] <= MAX_FEATURE_AGE or
            f['expires'] - now < MIN_REMAINING):
        return 'stale_forecast'
    if not market.entry_session(now, f['expires']):
        return 'session_closed_or_horizon_crosses_close'
    return None


def entry_metrics(market, f, q, now):
    bid, ask = D(str(q.bid)), D(str(q.ask))
    anchor, expected = D(str(f['anchor'])), D(str(f['expected']))
    px = market.price(ask, 'BUY')
    qty = market.buy_size(px)
    gross = int((qty * px * UNIT).to_integral_value(rounding=ROUND_CEILING))
    fee = int(market.fee(gross, 'BUY'))
    cost = gross + fee

    def net(base):
        if not qty or not cost:
            return D(-1)
        proceeds, _, _ = sale(qty, base * (1 + expected) * bid / ask, market,
                              buy_gross=gross, opened=now, now=f['expires'])
        return D(proceeds) / cost - 1

    blocked = (not qty or q.ask > q.bid * (1 + market.max_spread) or
               q.depth < market.lot / UNIT or getattr(q, 'turnover', 0) < market.min_turnover or cost > market.lot)
    return (qty, gross, fee, (bid + ask) / (2 * anchor) - 1,
            net(anchor), net(min(anchor, ask)), blocked)


def momentum_context(source, market, now, symbols):
    """Causal 15-minute close-to-close strength, same exact completed-bar grid."""
    end = int(now) // STEP * STEP - STEP
    wanted = list(range(end - 3 * STEP, end + STEP, STEP))
    rows = {}
    with closing(readonly(source)) as db:
        for s, t, c in db.execute('select symbol,ts,c from bars where market=? and ts between ? and ? order by ts',
                                   (market, wanted[0], end)):
            rows.setdefault(s, []).append((t, c))
    returns = {s: bars[-1][1] / bars[0][1] - 1 for s, bars in rows.items()
               if [t for t, _ in bars] == wanted and all(math.isfinite(c) and c > 0 for _, c in bars)}
    peer = {}
    if len(returns) >= MIN_PEERS + 1:
        for s in symbols & returns.keys():
            others = [v for k, v in returns.items() if k != s]
            peer[s] = dict(bar_close=end + STEP, peers=len(others), momentum=returns[s],
                           relative=returns[s] - median(others))
    return peer


class Shadow:
    def __init__(self, path, source, market, *, bars_market, now):
        self.path, self.source, self.market = Path(path), Path(source), market
        self.bars_market = bars_market
        if self.path.resolve() == self.source.resolve():
            raise ValueError('Shadow journal must be separate from its source')
        with closing(readonly(source)) as upstream:
            cursor = upstream.execute('select coalesce(max(id),0) from paper_publications').fetchone()[0]
        with closing(self.connect()) as db, db:
            db.execute('pragma journal_mode=wal')
            db.executescript('''
            create table if not exists run(singleton integer primary key check(singleton=1), protocol text, source text,
                  market text, started real, cursor integer);
            create table if not exists opportunity(id integer primary key, model text, version text, symbol text,
                  feature_ts integer, published real, expires real, anchor real, expected real, seen real,
                  phase text not null default 'entry', refresh_after real, original_probe integer);
            create index if not exists shadow_active on opportunity(phase,id) where phase!='done';
            create index if not exists shadow_symbol on opportunity(symbol,model,version,id);
            create table if not exists probe(id integer primary key, opportunity integer not null references opportunity(id),
                  forecast integer not null references opportunity(id), symbol text, observed real, quote_at real,
                  bid real, ask real, depth real, turnover real, quantity text, buy_gross integer, buy_fee integer,
                  due real, state text, exit_at real, exit_quote_at real, exit_bid real, exit_ask real, exit_depth real,
                  sell_fee integer, net integer, net_return real, unique(opportunity,forecast));
            create index if not exists probe_pending on probe(due) where state='pending';
            create table if not exists decision(opportunity integer references opportunity(id), policy text, decided real,
                  accepted integer, reason text, projected_net real, probe integer references probe(id), detail text,
                  primary key(opportunity,policy));
            ''')
            identity = (PROTOCOL, str(self.source.resolve()), self.market.name)
            db.execute('insert or ignore into run values(1,?,?,?,?,?)', (*identity, now, cursor))
            if tuple(db.execute('select protocol,source,market from run').fetchone()) != identity:
                raise ValueError('Shadow journal identity mismatch')

    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        db.execute('pragma foreign_keys=on')
        return db

    def ingest(self, now):
        with closing(self.connect()) as db, db, closing(readonly(self.source)) as upstream:
            cursor = db.execute('select cursor from run').fetchone()[0]
            batch = upstream.execute('''select id,model,version,symbol,feature_ts,published,expires,anchor,expected
                    from paper_publications where id>? order by id limit 512''', (cursor,)).fetchall()
            if batch:
                db.executemany('insert into opportunity(id,model,version,symbol,feature_ts,published,expires,anchor,expected,seen) '
                               'values(?,?,?,?,?,?,?,?,?,?)', ((*f, now) for f in batch))
                db.execute('update run set cursor=?', (batch[-1]['id'],))

    def symbols(self, now):
        with closing(self.connect()) as db:
            exits = {r[0] for r in db.execute("select distinct symbol from probe where state='pending' and due<=?", (now,))}
            entries = {r[0] for r in db.execute("select distinct symbol from opportunity where phase!='done'")}
        return exits, entries

    def step(self, quotes, now):
        with closing(self.connect()) as db:
            candidates = db.execute("select * from opportunity where phase!='done' order by id limit 1024").fetchall()
        context = momentum_context(self.source, self.bars_market, now,
                                   {f['symbol'] for f in candidates if f['phase'] == 'entry' and f['symbol'] in quotes}) if quotes and candidates else {}
        with closing(self.connect()) as db, db:
            for f in candidates:
                q = quotes.get(f['symbol'])
                if f['phase'] == 'entry':
                    self.initial(db, f, q, now, context.get(f['symbol']))
                else:
                    self.refresh(db, f, q, now)
            self.settle(db, quotes, now)

    @staticmethod
    def decide(db, f, policy, now, reason, net=None, probe=None, **detail):
        db.execute('insert into decision values(?,?,?,?,?,?,?,?)',
                   (f['id'], policy, now, int(reason == 'eligible'), reason,
                    None if net is None else float(net), probe, json.dumps(detail, allow_nan=False)))

    @staticmethod
    def phase(db, f, phase, *, after=None, probe=None):
        db.execute('update opportunity set phase=?,refresh_after=?,original_probe=? where id=?',
                   (phase, after, probe, f['id']))

    def usable(self, q, now, after):
        return quote_at(q, now) and q.epoch >= after and self.market.session_open(q.epoch) and self.market.session_open(now)

    @staticmethod
    def probe(db, base, f, q, now, qty, gross, fee, blocked):
        return db.execute('''insert into probe(opportunity,forecast,symbol,observed,quote_at,bid,ask,depth,turnover,
                quantity,buy_gross,buy_fee,due,state) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                          (base['id'], f['id'], f['symbol'], now, q.epoch, q.bid, q.ask, q.depth,
                           getattr(q,'turnover',0), str(qty), gross, fee, f['expires']+DELAY,
                           'entry_unexecutable' if blocked else 'pending')).lastrowid

    @staticmethod
    def reason(f, net, blocked):
        if f['expected'] < 0:
            return 'negative_forecast'
        if blocked:
            return 'spread_depth_turnover_or_size'
        return 'eligible' if f['expected'] > 0 and net > BUFFER else 'edge_below_cost_and_buffer'

    def initial(self, db, f, q, now, context):
        due = f['seen'] + DELAY
        block = forecast_block(f, self.market, now)
        if block:
            for policy in POLICIES:
                self.decide(db, f, policy, now, block)
            self.phase(db, f, 'done')
            return
        if now < due or not self.usable(q, now, due):
            return
        qty, gross, fee, drift, legacy, capped, blocked = entry_metrics(self.market, f, q, now)
        probe = self.probe(db, f, f, q, now, qty, gross, fee, blocked)
        common = dict(anchor_drift=float(drift))
        old_reason, cap_reason = (self.reason(f, net, blocked) for net in (legacy, capped))
        self.decide(db, f, POLICIES[0], now, old_reason, legacy, probe, **common)
        self.decide(db, f, POLICIES[1], now, cap_reason, capped, probe, **common)
        revised = cap_reason
        if revised == 'eligible':
            revised = ('momentum_context_missing' if not context else 'momentum_not_confirmed'
                       if min(context['momentum'], context['relative']) <= 0 else 'eligible')
        self.decide(db, f, POLICIES[3], now, revised, capped, probe, **common, context=context)
        if not blocked and f['expected'] > 0 and drift <= -ADVERSE:
            self.phase(db, f, 'refresh', after=now, probe=probe)
        else:
            self.decide(db, f, POLICIES[2], now, cap_reason, capped, probe, **common, reforecast=False)
            self.phase(db, f, 'done')

    def refresh(self, db, f, q, now):
        if now >= min(f['refresh_after'] + REFRESH_WINDOW, f['expires'] - MIN_REMAINING):
            self.decide(db, f, POLICIES[2], now, 'fresh_reforecast_unavailable', probe=f['original_probe'])
            self.phase(db, f, 'done')
            return
        newer = db.execute('''select * from opportunity where symbol=? and model=? and version=? and id>?
                   and feature_ts>? and feature_ts+?>? and published>=feature_ts+? and expires-feature_ts=?
                   order by feature_ts desc,published desc,id desc limit 1''',
                           (f['symbol'], f['model'], f['version'], f['id'], f['feature_ts'], STEP,
                            f['refresh_after'], STEP, f['expires']-f['feature_ts'])).fetchone()
        if newer is None or forecast_block(newer, self.market, now) or not self.usable(q, now, newer['seen'] + DELAY):
            return
        # A newer publication alone is not evidence of new price information.
        # Require its anchor to reconcile to the actual completed source bar.
        with closing(readonly(self.source)) as upstream:
            bar = upstream.execute('select c from bars where market=? and symbol=? and ts=?',
                                   (self.bars_market, newer['symbol'], newer['feature_ts'])).fetchone()
        if not bar or not math.isclose(bar['c'], newer['anchor'], rel_tol=1e-9):
            return
        qty, gross, fee, drift, _, capped, blocked = entry_metrics(self.market, newer, q, now)
        probe = self.probe(db, f, newer, q, now, qty, gross, fee, blocked)
        reason = ('reforecast_already_adverse' if drift <= -ADVERSE and not blocked and newer['expected'] > 0
                  else self.reason(newer, capped, blocked))
        self.decide(db, f, POLICIES[2], now, reason, capped, probe, reforecast=True,
                    original_probe=f['original_probe'], new_forecast=newer['id'], anchor_drift=float(drift))
        self.phase(db, f, 'done')

    def settle(self, db, quotes, now):
        for p in db.execute("select * from probe where state='pending' and due<=? order by due", (now,)).fetchall():
            q = quotes.get(p['symbol'])
            if now > p['due'] + EXIT_WINDOW:
                db.execute("update probe set state='exit_quote_missing' where id=?", (p['id'],))
                continue
            if not self.usable(q, now, p['due']) or D(str(q.depth)) < D(p['quantity']) * D(str(q.bid)):
                continue
            proceeds, _, fee = sale(D(p['quantity']), q.bid, self.market, buy_gross=p['buy_gross'],
                                    opened=p['observed'], now=now)
            cost = p['buy_gross'] + p['buy_fee']
            db.execute("""update probe set state='settled',exit_at=?,exit_quote_at=?,exit_bid=?,exit_ask=?,
                       exit_depth=?,sell_fee=?,net=?,net_return=? where id=?""",
                       (now,q.epoch,q.bid,q.ask,q.depth,fee,proceeds-cost,proceeds/cost-1,p['id']))

    def summary(self):
        with closing(self.connect()) as db:
            result = {}
            for p in POLICIES:
                result[p] = [dict(r) for r in db.execute('''select d.accepted,d.reason,coalesce(q.state,'no_probe') outcome,
                       count(*) n,avg(q.net_return) observed_net_return from decision d left join probe q on q.id=d.probe
                       where d.policy=? group by d.accepted,d.reason,q.state''', (p,))]
            # Conditional outcome comparison: retain the denominator and exclude
            # missing outcomes rather than silently counting them as cash returns.
            paired = {}
            for p in POLICIES[1:]:
                paired[p] = dict(db.execute('''select count(*) matches,
                    count(case when lp.state='settled' and rp.state='settled' then 1 end) observed,
                    avg(case when lp.state='settled' and rp.state='settled' then
                        r.accepted*rp.net_return-l.accepted*lp.net_return end) mean_delta_vs_legacy,
                    sum(case when l.accepted!=r.accepted then 1 else 0 end) acceptance_disagreements
                    from decision l join decision r on r.opportunity=l.opportunity
                    left join probe lp on lp.id=l.probe left join probe rp on rp.id=r.probe
                    where l.policy=? and r.policy=?''', (POLICIES[0], p)).fetchone())
            return dict(protocol=PROTOCOL, market=self.market.name, policies=result, paired=paired,
                        opportunities=db.execute('select count(*) from opportunity').fetchone()[0],
                        matched=db.execute('select count(*) from (select opportunity from decision group by opportunity having count(*)=4)').fetchone()[0])
