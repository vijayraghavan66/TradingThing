"""Read a model paper ledger; distinguish recent inference, ranked checks and fills."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time


def snapshot(db, since, now):
    db.row_factory = sqlite3.Row
    db.execute('pragma query_only=on')
    db.execute('begin')  # consistent view while the live worker commits
    try:
        forecasts = [dict(r) for r in db.execute('''
            select model,count(distinct symbol) as all_symbols,
                   count(distinct case when published between ? and ? then symbol end) as recent_symbols,
                   count(*) as forecasts,count(actual) as settled
            from forecasts group by model order by model''', (since, now))]
        decisions = [dict(r) for r in db.execute('''
            select model,action,reason,count(*) as occurrences from events
            where at between ? and ? and action not in ('FORECAST','SETTLED')
            group by model,action,reason order by model,action,reason''', (since, now))]
        ranks = [dict(r) for r in db.execute('''
            with checks as (
                select e.id,e.at,e.model,f.symbol,f.version,e.action,e.reason,
                       json_extract(e.detail,'$.net') as projected_net,
                       row_number() over(partition by e.model,f.symbol order by e.at desc,e.id desc) as rn
                from events e join forecasts f on f.id=e.forecast
                where e.at between ? and ? and e.action in ('BUY','HOLD')
                and json_type(e.detail,'$.net') in ('integer','real')
            ) select model,symbol,version,at,action,reason,projected_net from checks
              where rn=1 order by projected_net desc,model,symbol limit 10''', (since, now))]
        accounting = [dict(r) for r in db.execute('''
            select b.model,b.cash,count(case when f.side='BUY' then 1 end) as entries,
                   count(case when f.side='SELL' then 1 end) as closes,
                   coalesce(sum(f.pnl),0) as realized,coalesce(sum(f.fee),0) as fees
            from books b left join fills f on b.model=f.model group by b.model order by b.model''')]
        return dict(as_of=now, window_start=since, forecasts=forecasts, recent_decisions=decisions,
                    ranked_recorded_cost_checks=ranks, cumulative_accounting_microunits=accounting)
    finally:
        db.rollback()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('ledger', type=Path)
    p.add_argument('--window', type=int, default=900, help='Recent window in seconds')
    args = p.parse_args()
    if args.window < 1:
        p.error('window must be positive')
    end = time.time()
    with closing(sqlite3.connect(args.ledger.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        print(json.dumps(snapshot(db, end-args.window, end), allow_nan=False))


if __name__ == '__main__':
    main()
