"""Compare fixed exit rules with hold on official candles (not historical BBO)."""
import argparse
from itertools import batched
import json
from math import floor

from nse_profit_protection import (D, STEP, baseline, day, historical_books, quote_prices,
                                   session, summary, tape, transaction)


def report(ledger, archive, collector, actions, target_day, until=None):
    cash, capital, qty, last, marks = baseline(ledger)
    rows = tape((archive,collector),qty)
    covered = actions['covered']
    if not qty.keys() <= covered.keys():
        raise ValueError('Missing corporate-action snapshot coverage')
    exclusions = {e['date'] for s in qty for e in covered[s]['events']}
    clean = {t:b for t,b in rows.items() if day(t) not in exclusions}
    by_day = {}
    for t,bars in clean.items():
        if day(t) < target_day and t < last and qty.keys() <= bars.keys() and session(t):
            by_day.setdefault(day(t),[]).append(t)
    folds = []
    for dates in batched(sorted(by_day),10):
        if len(dates) != 10:
            break
        # Fixed rules: no fitted parameters or threshold selection by fold.
        start,end = by_day[dates[0]][0],by_day[dates[-1]][-1]+STEP
        # Use equal sleeve budgets based on aggregate operational exposure in this
        # retrospective fixed-basket design. Size at the first open, not its close.
        probe = rows[start]
        shares = {s:floor((capital-cash)/len(qty)/probe[s].o) for s in qty}
        if not all(shares.values()):
            continue
        cash0 = capital-sum(n*probe[s].o for s,n in shares.items())
        folds.append(dict(start=dates[0],end=dates[-1],sessions=len(dates),
                          results=summary(historical_books(clean,cash0,shares,start,end,10))))
    peak = max((m for m in marks if day(m[0])==target_day),key=lambda x:x[1])
    first = next(t for t,b in rows.items() if t>=last and qty.keys() <= b.keys())
    later = [(t,b) for t,b in rows.items() if t>=peak[0]+5 and day(t)==target_day
             and session(t) and qty.keys() <= b.keys()]
    if not later:
        raise ValueError('No official basket opening prices after the journal peak')
    t,bars = later[0]
    oracle = D(str(cash))
    costs = D(0)
    for s,n in qty.items():
        bid,_ = quote_prices(bars[s].o*(1-.0005),bars[s].o*(1+.0005))
        received,charge = transaction(n,bid,'SELL')
        oracle += received
        costs += charge
    endpoint = max((m for m in marks if m[0]>peak[0] and (until is None or m[0]<=until)), key=lambda m:m[0])
    cases = {}
    for spread in (4,10,20):
        books = historical_books(rows,cash,qty,first,endpoint[0],spread)
        cases[spread] = dict(summary=summary(books),events={p:b.events for p,b in books.items()})
    return dict(peak=peak,observed_endpoint=endpoint,capital=capital,first=first,
                peak_known_only_scenario=dict(next_open=t,equity=float(oracle),fees=float(costs)),
                episode=cases,folds=folds,excluded_dates=sorted(exclusions))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('ledger','archive','collector','actions','target_day'):
        p.add_argument(arg)
    p.add_argument('--until',type=int,help='Latest eligible journal mark, UNIX seconds')
    a = p.parse_args()
    with open(a.actions) as f:
        actions = json.load(f)
    print(json.dumps(report(a.ledger,a.archive,a.collector,actions,a.target_day,a.until),allow_nan=False))
