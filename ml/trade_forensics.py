"""Attribute completed model-paper trades from a consistent read-only ledger snapshot."""
import argparse
from collections import defaultdict
from contextlib import closing
from decimal import Decimal as D
import json
from pathlib import Path
import sqlite3

UNIT = D(1_000_000)


def audit(db):
    db.row_factory = sqlite3.Row
    db.execute('pragma query_only=on')
    db.execute('begin')
    try:
        trades = []
        for r in db.execute('''select s.forecast,f.symbol,s.model,f.version,f.anchor,f.expected,f.actual,
                f.published,f.expires,b.at as bought,s.at as sold,b.quantity,s.quantity as sell_quantity,
                b.price as buy,s.price as sell,b.fee as buy_fee,s.fee as sell_fee,s.pnl,
                b.cash_delta as debit,s.cash_delta as credit
                from fills s join fills b on b.forecast=s.forecast and b.side='BUY'
                join forecasts f on f.id=s.forecast where s.side='SELL' order by s.id'''):
            qty, buy, sell = map(D, (r['quantity'], r['buy'], r['sell']))
            fees = D(r['buy_fee'] + r['sell_fee']) / UNIT
            net = D(r['pnl']) / UNIT
            gross = D(r['credit'] + r['debit']) / UNIT + fees
            if r['pnl'] != r['credit'] + r['debit'] or qty != D(r['sell_quantity']):
                raise ValueError(f'Unreconciled forecast {r[0]}')
            quotes = {}
            for event in db.execute("select action,reason,detail from events where forecast=? and action in ('BUY','SELL') order by id", (r[0],)):
                detail = json.loads(event['detail'], parse_float=D)
                if 'price' in detail and 'bid' in detail and 'ask' in detail:
                    quotes[event['action']] = (detail, event['reason'])
            row = dict(forecast=r[0], symbol=r['symbol'], model=r['model'], version=r['version'],
                       expected=r['expected'], realized_horizon_return=r['actual'], anchor=r['anchor'],
                       buy=float(buy), sell=float(sell), quantity=float(qty),
                       entry_delay_seconds=r['bought']-r['published'], hold_seconds=r['sold']-r['bought'],
                       exit_vs_expiry_seconds=r['sold']-r['expires'], fill_return=float(sell/buy-1),
                       gross=float(gross), fees=float(fees), net=float(net),
                       projected_net_return=None, exit_reason=None, mid_move=None, spread=None,
                       slippage=None, entry_mid_vs_anchor_return=None, money_rounding=None,
                       quote_friction_proxy=None)
            if quotes.keys() >= {'BUY', 'SELL'}:
                b, s = quotes['BUY'][0], quotes['SELL'][0]
                bid1, ask1, bid2, ask2 = (D(str(q[k])) for q in (b, s) for k in ('bid','ask'))
                m1, m2 = (bid1+ask1)/2, (bid2+ask2)/2
                move = (m2-m1)*qty
                spread = ((ask1-m1)+(m2-bid2))*qty
                slip = ((buy-ask1)+(bid2-sell))*qty
                row.update(mid_move=float(move), spread=float(spread), slippage=float(slip),
                           entry_mid_vs_anchor_return=float(m1/D(str(r['anchor']))-1),
                           money_rounding=float(gross-(move-spread-slip)), exit_reason=quotes['SELL'][1],
                           projected_net_return=float(b['net']) if 'net' in b else None,
                           # A diagnostic, not a fill replay: cap the net projection by
                           # gross model edge minus the current observed friction proxy.
                           quote_friction_proxy=float((ask1-bid1+(buy-ask1)+(bid2-sell))/m1
                                                      + fees/(buy*qty)))
            trades.append(row)
        if len(trades) != db.execute("select count(*) from fills where side='SELL'").fetchone()[0]:
            raise ValueError('At least one sale is missing its linked purchase or forecast')
        return trades
    finally:
        db.rollback()


def totals(trades):
    groups = defaultdict(list)
    for t in trades:
        groups[t['exit_reason'] or 'unlogged'].append(t)
    return {reason: dict(closes=len(rows), settled=sum(t['realized_horizon_return'] is not None for t in rows),
                         **{k: round(sum(t[k] for t in rows), 6) if all(t[k] is not None for t in rows) else None
                            for k in ('net','gross','fees','mid_move','spread','slippage')})
            for reason, rows in groups.items()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('ledgers', type=Path, nargs='+')
    args = p.parse_args()
    reports = []
    for path in args.ledgers:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=4)) as db:
            trades = audit(db)
            reports.append(dict(ledger=path.name, closes=len(trades), attribution=totals(trades), trades=trades))
    print(json.dumps(reports, allow_nan=False))


if __name__ == '__main__':
    main()
