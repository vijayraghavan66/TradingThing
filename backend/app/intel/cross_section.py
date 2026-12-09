"""Cross-sectional NSE paper challenger. No broker order transport."""
from argparse import ArgumentParser
from collections import defaultdict
from contextlib import closing
import fcntl
import json
import math
import os
from pathlib import Path
import sqlite3
import statistics
import time

import httpx

from app.core.keychain import get_analytics_token
from app.intel.ensemble_paper import MODEL as CONSENSUS, Quotes
from app.intel.learning import connect
from app.intel.model_paper import MAX_PUBLICATION_AGE, MIN_REMAINING, ModelPaper
from app.intel.paper_market import NSE, UNIT
from app.intel.quote_schedule import QuoteSchedule

MODEL = 'cross-sectional'
VERSION = 'nse-relative-strength-v1'
STEP = 300
MIN_NAMES = 20
TOP_K = 5


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=4)


def history_features(closes):
    if len(closes) != 13 or not all(math.isfinite(p) and p > 0 for p in closes):
        return None
    returns = [math.log(b)-math.log(a) for a,b in zip(closes,closes[1:])]
    return sum(returns), max(statistics.stdev(returns)*math.sqrt(len(returns)), .001), returns


def rank(context, held=()):
    """Rank by conservative forecast and volatility-adjusted peer strength.

    The same-origin eligible cohort is the peer proxy, not an official index.
    A rank is never translated into a return or used to override costs.
    """
    if len(context) < MIN_NAMES:
        return []
    median = statistics.median(row[1] for row in context.values())
    ordered = sorted(((symbol, expected / vol + .25*(relative-median)/vol, expected)
                      for symbol,(expected,relative,vol,_) in context.items()),
                     key=lambda item: (-item[1], item[0]))
    held = set(held)
    selected = [context[s][3] for s in sorted(held & context.keys())]
    result = []
    slots = 0
    for symbol,score,expected in ordered:
        reason = 'not_positive' if expected <= 0 else 'held' if symbol in held else 'outside_top_k'
        if expected > 0 and symbol not in held and slots < TOP_K:
            series = context[symbol][3]
            if any(vol_corr(series, other) >= .8 for other in selected):
                reason = 'correlated'
            else:
                selected.append(series)
                slots += 1
                reason = 'shortlisted'
        result.append((symbol, score, reason))
    return result


def vol_corr(left, right):
    try:
        return statistics.correlation(left,right)
    except statistics.StatisticsError:
        return 1.0  # no diversification credit for a degenerate sample


def initialize(db):
    db.executescript('''create table if not exists paper_publications(id integer primary key autoincrement,
        model text not null, version text not null, symbol text not null, feature_ts integer not null,
        published real not null, expires real not null, anchor real not null, expected real not null,
        unique(version,symbol,feature_ts));
        create table if not exists ranking(at real, origin integer, horizon integer, symbol text, score real,
          decision text not null, source_version text not null, primary key(origin,horizon,symbol));
        create table if not exists nav(at integer primary key, equity integer, deployed integer not null);
    ''')


def publish(ensemble, bars, target, now, started, held, *, session_open=True):
    source = ensemble.execute('''select version,symbol,feature_ts,published,expires,anchor,expected
        from paper_publications where model=? and published between ? and ? and expires>=?
        order by feature_ts, id desc limit 1024''',
        (CONSENSUS, max(started, now-MAX_PUBLICATION_AGE+15),now,now+MIN_REMAINING+15)).fetchall() if session_open else []
    groups = defaultdict(dict)
    for row in source:
        version,symbol,origin,published,expiry,anchor,expected = row
        horizon = expiry-origin-STEP
        if (symbol.endswith('.NS') and all(map(math.isfinite,(published,expiry,anchor,expected)))
                and 0 < anchor and -1 < expected and STEP <= horizon <= 3600
                and STEP <= published-origin <= 1200):
            groups[origin, int(horizon)].setdefault(symbol,row)
    audited = 0
    newest = {}
    with target:
        # A per-origin snapshot is frozen once it has enough peers. Small batches can accumulate
        # within the upstream freshness window; they are not treated as full market snapshots.
        for (origin,horizon), members in sorted(groups.items(), reverse=True):
            if target.execute('select 1 from ranking where origin=? and horizon=? limit 1',(origin,horizon)).fetchone():
                continue
            if len(members) < MIN_NAMES:
                continue
            context = {}
            for symbol in members:
                rows = bars.execute('''select ts,c from bars where market='nse' and symbol=?
                    and source='upstox_v3' and ts between ? and ? order by ts''',
                    (symbol,origin-12*STEP,origin)).fetchall()
                if [r[0] for r in rows] != list(range(origin-12*STEP,origin+1,STEP)):
                    continue
                if not math.isclose(rows[-1][1],members[symbol][5],rel_tol=1e-9):
                    continue
                features = history_features([r[1] for r in rows])
                if features:
                    context[symbol] = (members[symbol][6], *features)
            ranked = rank(context, held)
            for symbol,score,reason in ranked:
                prior,s,ts,pub,expiry,anchor,expected = members[symbol]
                target.execute('insert into ranking values(?,?,?,?,?,?,?)', (now,origin,horizon,s,score,reason,prior))
                audited += 1
                if reason == 'shortlisted' or (s in held and expected < 0):
                    newest.setdefault(s,(prior,s,ts,pub,expiry,anchor,expected))
        # A weak or incomplete peer batch must not suppress a valid exit signal.
        for members in groups.values():
            for symbol, row in members.items():
                if symbol in held and row[6] < 0 and (symbol not in newest or row[2] > newest[symbol][2]):
                    newest[symbol] = row
        for prior,s,ts,pub,expiry,anchor,expected in newest.values():
            version = f'{VERSION}:{prior}'
            target.execute('insert or ignore into versions values(?,?,?,?,?)',
                           (version,MODEL,'nse',int(now),json.dumps({'source_version':prior})))
            target.execute('insert or ignore into predictions values(?,?,?,?,?,?,?,?,null)',
                           (version,'nse',s,ts,int(expiry)-STEP,expected,'BUY' if expected>0 else 'SELL',
                            'cross-sectional selection; unadjusted consensus return'))
            target.execute('insert or ignore into paper_publications values(null,?,?,?,?,?,?,?,?)',
                           (MODEL,version,s,ts,pub,expiry,anchor,expected))
        # Candle settlement is copied only from the exact source version, symbol and origin.
        for version,symbol,ts,expiry,prior in target.execute('''select p.version,p.symbol,p.ts,p.target,
            json_extract(v.metadata,'$.source_version') from predictions p join versions v using(version)
            where p.actual is null and p.target between ? and ? order by p.target desc limit 256''',
            (now-7*86400,now-STEP)).fetchall():
            outcome = ensemble.execute('''select actual from predictions where version=? and symbol=? and ts=?
                and target=? and market='nse' ''',(prior,symbol,ts,expiry)).fetchone()
            if outcome and outcome[0] is not None and math.isfinite(outcome[0]):
                target.execute('update predictions set actual=? where version=? and symbol=? and ts=?',
                               (outcome[0],version,symbol,ts))
    return audited


def performance(db, target):
    pnls = [p for p, in db.execute("select pnl from fills where side='SELL' order by id")]
    wins = sum(p for p in pnls if p>0)
    losses = -sum(p for p in pnls if p<0)
    peak = NSE.capital
    drawdown = None
    for equity, in target.execute('select equity from nav where equity is not null order by at'):
        peak = max(peak,equity)
        if peak > 0:
            drawdown = max(drawdown or 0,(peak-equity)/peak)
    samples,utilization = target.execute('select count(*),avg(deployed*1.0/?) from nav',(NSE.capital,)).fetchone()
    return dict(closes=len(pnls), realized_inr=sum(pnls)/UNIT,
                profit_factor=wins/losses if losses else None,
                expectancy_inr=sum(pnls)/len(pnls)/UNIT if pnls else None,
                sampled_drawdown=drawdown, mean_sampled_capital_utilization=utilization,
                session_nav_samples=samples, cash_return=0)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--bars',type=Path,required=True)
    parser.add_argument('--ensemble',type=Path,required=True)
    parser.add_argument('--home',type=Path,required=True)
    parser.add_argument('--entries',action='store_true')
    args = parser.parse_args()
    sources = {args.bars.resolve(), args.ensemble.resolve()}
    if len(sources) != 2 or not all(p.is_file() and p.parent != args.home.resolve() for p in sources):
        parser.error('Two existing upstream stores and a separate experiment directory required')
    os.umask(0o077)
    args.home.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (args.home/'service.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with closing(readonly(args.ensemble)) as ensemble, closing(readonly(args.bars)) as bars, \
                closing(connect(args.home)) as target, httpx.Client(timeout=5,trust_env=False) as client:
            initialize(target)
            book = ModelPaper(args.home/'portfolio.sqlite3',args.home/'learning.db',NSE,models=(MODEL,))
            started = time.time()
            feed = Quotes(client)
            schedule = QuoteSchedule()
            while True:
                now = time.time()
                opened = NSE.session_open(now)
                live, error, ranked, delay = {}, None, 0, (8 if opened else 60)
                try:
                    held = book.held()
                    ranked = publish(ensemble,bars,target,now,started,held,session_open=opened)
                    if opened:
                        candidates = {s for s, in target.execute('select distinct symbol from paper_publications where published>=?',
                                                               (now-MAX_PUBLICATION_AGE,))}
                        token = get_analytics_token() if candidates or held else None
                        if token:
                            feed.refresh(now)
                            for batch in schedule.plan(held,candidates):
                                live.update(feed.quote_batch(batch,token))
                        elif held or candidates:
                            error = 'analytics_token_unavailable'
                except (httpx.HTTPError, sqlite3.Error, ValueError, KeyError) as exc:
                    error = type(exc).__name__
                    response = getattr(exc,'response',None)
                    if response is not None and response.status_code == 429:
                        delay = 60
                mark = time.time()
                book.step(live,mark,entries=args.entries and opened)
                report = book.report(live,mark)
                if opened:
                    b = report['books'][0]
                    with target:
                        target.execute('insert or ignore into nav values(?,?,?)',
                                       (int(mark)//60*60,b['equity'],sum(p['cost'] for p in b['positions'])))
                with closing(book.connect()) as ledger:
                    metrics = performance(ledger,target)
                report.update(updated_at=mark,session_open=opened,entries_enabled=args.entries,
                              ranked_this_cycle=ranked,fresh_quotes=len(live),error=error,performance=metrics)
                tmp = args.home/'status.tmp'
                tmp.write_text(json.dumps(report,allow_nan=False))
                tmp.replace(args.home/'status.json')
                time.sleep(delay)


if __name__ == '__main__':
    main()
