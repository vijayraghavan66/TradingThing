"""Kraken BBO recording and isolated latency-aware flash feasibility replay.

Subscribes to the public ticker and trade channels only, never orders. A BBO
liquidity check is an upper bound, not proof of a simulated fill. Outputs are
research/sensitivity results, never operational signals.
"""
import argparse
import asyncio
from collections import deque
from datetime import datetime
import json
from math import isfinite
from pathlib import Path
from statistics import mean
import time


async def capture(path, seconds, symbol):
    import websockets
    async with websockets.connect('wss://ws.kraken.com/v2', open_timeout=10, max_queue=32) as ws:
        for channel in ('ticker', 'trade'):
            params = dict(channel=channel, symbol=[symbol], snapshot=False)
            if channel == 'ticker':
                params['event_trigger'] = 'bbo'
            await ws.send(json.dumps(dict(method='subscribe', params=params)))
        end = time.monotonic() + seconds
        with path.open('x') as out:
            while (left := end - time.monotonic()) > 0:
                try:
                    message = json.loads(await asyncio.wait_for(ws.recv(), left))
                except asyncio.TimeoutError:
                    break
                if message.get('method') == 'subscribe' and message.get('success') is False:
                    raise RuntimeError(message.get('error', 'Kraken rejected subscription'))
                if message.get('channel') in ('ticker', 'trade') and message.get('type') == 'update':
                    out.write(json.dumps(dict(received=time.time(), channel=message['channel'], rows=message['data']))+'\n')


def replay(path, horizon, fee=.004, slip=.0005, latency=.25, threshold=.001):
    """One $25 slot. Use the next fresh quote after both order delays; no mark substitutes."""
    if horizon not in (5, 15, 30, 60) or not 0 <= fee < 1 or not 0 <= slip < 1 or latency <= 0 or threshold <= 0:
        raise ValueError('invalid flash replay assumptions')
    prices = deque()
    trades = deque()
    entered = pending = due = None
    closes, counts = [], dict(quotes=0, trades=0, stale_or_invalid=0, rejected_cost=0, rejected_liquidity=0)
    with path.open() as source:
        for line in source:
            event = json.loads(line)
            now = event['received']
            for row in event['rows']:
                if event['channel'] == 'trade':
                    if row.get('side') in ('buy','sell') and isfinite(qty := float(row['qty'])) and qty > 0:
                        trades.append((now, qty if row['side'] == 'buy' else -qty)); counts['trades'] += 1
                    continue
                try:
                    ts = datetime.fromisoformat(row['timestamp'].replace('Z','+00:00')).timestamp()
                    bid, ask, bid_qty, ask_qty = (float(row[k]) for k in ('bid','ask','bid_qty','ask_qty'))
                    if not -1 <= now-ts <= 2 or not all(map(isfinite, (bid, ask, bid_qty, ask_qty))) or not 0 < bid <= ask or min(bid_qty,ask_qty)<=0:
                        raise ValueError('bad quote')
                except (KeyError, TypeError, ValueError):
                    counts['stale_or_invalid'] += 1
                    continue
                counts['quotes'] += 1
                mid = (bid+ask)/2
                prices.append((now, mid))
                while prices and prices[0][0] < now-5:
                    prices.popleft()
                while trades and trades[0][0] < now-5:
                    trades.popleft()
                if entered is not None:
                    t, qty = entered
                    if now >= t+horizon+latency and qty <= bid_qty:
                        closes.append(qty*bid*(1-slip)*(1-fee)-25)
                        entered = None
                        due = now+5
                    continue
                if pending is not None and now >= pending:
                    qty = 25/(ask*(1+slip)*(1+fee))
                    if now-pending <= 2 and qty <= ask_qty:
                        entered = (now,qty)
                    else:
                        counts['rejected_liquidity'] += 1
                    pending = None
                    continue
                if pending is not None or (due is not None and now < due) or len(prices) < 2 or now-prices[0][0]<2:
                    continue
                momentum = mid/prices[0][1]-1
                if momentum <= threshold or sum(q for _,q in trades) <= 0 or bid_qty <= ask_qty:
                    continue
                friction = 1-bid*(1-slip)*(1-fee)/(ask*(1+slip)*(1+fee))
                if momentum <= friction:
                    counts['rejected_cost'] += 1
                    continue
                pending = now+latency
    return dict(horizon_s=horizon, modeled_fee_per_side=fee, modeled_slippage_per_side=slip,
                latency_s=latency, **counts, completed=len(closes), open_at_end=entered is not None,
                realized_usd=sum(closes), mean_trade_usd=mean(closes) if closes else None)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('recording', type=Path)
    p.add_argument('--capture-seconds', type=int, default=0)
    p.add_argument('--symbol', default='BTC/USD')
    args = p.parse_args()
    if not 0 <= args.capture_seconds <= 180:
        p.error('capture must be at most three minutes')
    if args.capture_seconds:
        asyncio.run(capture(args.recording, args.capture_seconds, args.symbol))
    print(json.dumps([replay(args.recording,h) for h in (5,15,30,60)], indent=2))


if __name__ == '__main__':
    main()
