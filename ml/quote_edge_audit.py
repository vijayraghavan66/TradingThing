"""Shadow-check a conservative entry gate on recorded paper quote decisions."""
import argparse
from collections import Counter
from contextlib import closing
from decimal import Decimal as D, ROUND_CEILING
import json
from pathlib import Path
import sqlite3

from app.intel.model_paper import BUFFER, sale
from app.intel.paper_market import KRAKEN, NSE, NSE_INTRADAY, UNIT

MARKETS = {m.name: m for m in (KRAKEN, NSE, NSE_INTRADAY)}


def projection(market, bid, ask, anchor, expected, opened, expires):
    price = market.price(ask, 'BUY')
    qty = market.buy_size(price)
    if not qty:
        return None, None
    gross = int((qty * price * UNIT).to_integral_value(rounding=ROUND_CEILING))
    cost = gross + market.fee(gross, 'BUY')

    def net(base):
        target_bid = base * (1 + expected) * bid / ask
        projected, _, _ = sale(qty, target_bid, market, buy_gross=gross, opened=opened, now=expires)
        return D(projected) / cost - 1

    return net(anchor), net(min(anchor, ask))


def audit(db, market):
    db.row_factory = sqlite3.Row
    db.execute('pragma query_only=on')
    counts = Counter()
    realized_blocked = 0
    for row in db.execute('''select e.action,e.at,e.reason,e.detail,f.anchor,f.expected,f.expires,s.pnl
            from events e join forecasts f on f.id=e.forecast
            left join fills s on s.forecast=f.id and s.side='SELL' and e.action='BUY'
            where e.action in ('BUY','HOLD') and json_type(e.detail,'$.net') in ('real','integer')'''):
        counts['recorded_checks'] += 1
        quote = json.loads(row['detail'], parse_float=D)
        old, new = projection(market, D(quote['bid']), D(quote['ask']), D(str(row['anchor'])),
                              D(str(row['expected'])), row['at'], row['expires'])
        if old is None or abs(old - quote['net']) > D('0.000001'):
            counts['unmatched_projection'] += 1
            continue
        if row['reason'] == 'spread_or_depth':
            counts['spread_or_depth_rejected'] += 1
            continue
        counts['comparable_checks'] += 1
        if old > BUFFER and new <= BUFFER:
            counts['edge_gate_would_block'] += 1
            if row['action'] == 'BUY':
                counts['recorded_buys_would_block'] += 1
                if row['pnl'] is not None:
                    counts['completed_buys_would_block'] += 1
                    realized_blocked += row['pnl']
        elif old <= BUFFER:
            counts['already_below_buffer'] += 1
    return dict(market=market.name, checks=dict(counts), blocked_closed_trade_realized=realized_blocked / UNIT)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('ledger', type=Path)
    p.add_argument('--market', required=True, choices=MARKETS)
    a = p.parse_args()
    with closing(sqlite3.connect(a.ledger.resolve().as_uri()+'?mode=ro', uri=True, timeout=4)) as db:
        print(json.dumps(audit(db, MARKETS[a.market]), allow_nan=False))


if __name__ == '__main__':
    main()
