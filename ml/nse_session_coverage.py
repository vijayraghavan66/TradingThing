"""Audit durable intra-session inference, not candle or quote coverage."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import time

from app.core.market_calendar import IST, _calendar


def audit(db, day, now, threshold=201):
    bounds, source = _calendar(day)
    report = dict(day=day.isoformat(), calendar_source=source, threshold=threshold, sessions=[])
    for start, stop in bounds or ():
        begin = IST.localize(datetime.combine(day,start)).timestamp()
        end = IST.localize(datetime.combine(day,stop)).timestamp()
        buckets = []
        # Fixed 15-minute bins preserve each gap, including a last partial bin.
        for left in range(int(begin), int(end), 900):
            right = min(left+900,end)
            if left >= now:
                break
            rows = dict(db.execute('''select model,count(distinct symbol) from forecasts
                         where published>=? and published<? and published<=? and model in ('lightgbm','catboost','kronos-mlx')
                         group by model''',(left,right,now)))
            buckets.append(dict(start=datetime.fromtimestamp(left,IST).isoformat(timespec='minutes'),
                                complete=right<=now, coverage={m:rows.get(m,0) for m in ('lightgbm','catboost','kronos-mlx')}))
        complete = [b for b in buckets if b['complete']]
        # Tree targets are reported separately; fixed Kronos has a narrower budget.
        passed = sum(min(b['coverage']['lightgbm'],b['coverage']['catboost'])>=threshold for b in complete)
        report['sessions'].append(dict(session_complete=now>=end, completed_bins=len(complete),
                                       passing_tree_bins=passed, sustained_coverage=now>=end and bool(complete)
                                       and passed==len(complete), bins=buckets))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('ledger', type=Path)
    p.add_argument('day', type=date.fromisoformat)
    args = p.parse_args()
    now = time.time()
    if args.day > datetime.fromtimestamp(now, timezone.utc).astimezone(IST).date():
        p.error('Session is in the future')
    with closing(sqlite3.connect(args.ledger.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        db.execute('begin')
        print(json.dumps(audit(db,args.day,now)))


if __name__ == '__main__':
    main()
