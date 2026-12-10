"""Read-only fixed Kraken horizon sensitivity; candle proxies, not executable labels."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

STEP = 300
DAY = 86400
# Adverse 10 bp per side proxy (spread plus slippage), plus the incumbent fee.
COST = .001
FEE = .004
PAIRS = ('BTC/USD', 'ETH/USD', 'SOL/USD')


def net(buy, sell):
    return sell*(1-COST)*(1-FEE)/(buy*(1+COST)*(1+FEE))-1


def study(db, as_of):
    inputs = {}
    for pair in PAIRS:
        inputs[pair] = {t:(o,c) for t,o,c in db.execute('''select ts,o,c from bars where market='crypto'
            and symbol=? and source='kraken_ohlc' and ts%300=0 and ts+300<=? and o>0 and c>0''',(pair,as_of))}
    days = sorted({t//DAY*DAY for ts in inputs.values() for t in ts})
    # No missing bars or partial dates; all policies see identical market days.
    days = [d for d in days if all(all(t in ts for t in range(d,d+DAY,STEP)) for ts in inputs.values())]
    result = []
    for hold in (6,24,72):
        for day in days:
            equity = dict(always=1.,momentum=1.,reversal=1.)
            trades = dict.fromkeys(equity,0)
            for t in range(day+6*STEP,day+DAY-(hold+1)*STEP,hold*STEP):
                basket = dict.fromkeys(equity,0.)
                for ts in inputs.values():
                    move = ts[t][1]/ts[t-6*STEP][1]-1
                    # Signal close at t+STEP, then a whole bar before entry.
                    r = net(ts[t+2*STEP][0],ts[t+(hold+1)*STEP][1])
                    for name, take in (('always',True),('momentum',move>.01),('reversal',move<-.01)):
                        if take:
                            basket[name] += r/len(inputs)
                            trades[name] += 1
                for name in equity:
                    equity[name] *= 1+basket[name]
            result.append(dict(day=datetime.fromtimestamp(day,timezone.utc).date().isoformat(),minutes=hold*5,
                               net={k:v-1 for k,v in equity.items()},trades=trades,cash=0.,
                               passive=sum(net(ts[day][0],ts[day+DAY-STEP][1]) for ts in inputs.values())/len(inputs)))
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database',type=Path)
    a = p.parse_args()
    with closing(sqlite3.connect(a.database.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        db.execute('begin')
        print(json.dumps(study(db,datetime.now(timezone.utc).timestamp()),allow_nan=False))
