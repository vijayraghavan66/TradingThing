"""Diagnostic, not a reproduction of the rotation strategy or a promotion test."""
import argparse
from contextlib import closing
from datetime import datetime, time
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from app.core.market_calendar import next_session_start
from nse_product_replay import after_cost

IST = ZoneInfo('Asia/Kolkata')
STEP = 300


def study(db, before):
    inputs = {s: {t:(o,c) for t,o,c in db.execute('''select ts,o,c from bars
               where market='nse' and symbol=? and source='upstox_v3' and o>0 and c>0''',(s,))}
              for s in ('ANGELONE.NS','NIFTYBEES.NS')}
    stock, passive = inputs.values()
    sessions, selected = set(), {}
    for t, (_,c) in sorted(stock.items()):
        stamp = datetime.fromtimestamp(t,IST)
        day = stamp.date().isoformat()
        if not time(14) <= stamp.time() <= time(14,55) or day >= before:
            continue
        next_open = next_session_start(stamp.replace(hour=16,minute=0))
        if next_open is None:
            continue
        end = int(next_open.timestamp())
        entry = t+2*STEP
        if t-STEP not in stock or entry not in stock or end not in stock:
            continue
        sessions.add(day)
        if day in selected or c/stock[t-STEP][1]-1 > -.01:
            continue
        selected[day] = {'stock': after_cost(stock[entry][0],stock[end][0],'delivery'),
                         'passive': after_cost(passive[entry][0],passive[end][0],'delivery')
                         if entry in passive and end in passive else None, 'cash': 0}
    return {'sessions':len(sessions),'selected':selected}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database',type=Path)
    p.add_argument('--before',required=True,help='Exclude this date and later (YYYY-MM-DD)')
    a = p.parse_args()
    with closing(sqlite3.connect(a.database.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        db.execute('begin')
        print(json.dumps(study(db,a.before),allow_nan=False))
