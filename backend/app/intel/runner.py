"""Live, isolated strategy runner. No operational executor or database imports."""
import asyncio
from collections import defaultdict, deque
from decimal import Decimal
from app.engine.quote_safety import exchange_epoch
from math import isfinite
import time

from app.core.market_calendar import is_market_open
from app.core.logging import get_logger
from app.intel.signal import evaluate

logger = get_logger(__name__)
INTERVAL = {'scalping': 10, 'intraday': 60, 'swing': 3600}
STRATEGIES = ('momentum', 'mean_reversion', 'breakout', 'ema_rsi')


class ShadowRunner:
    def __init__(self, book, market, stream, symbols):
        self.book, self.market, self.stream, self.symbols = book, market, stream, symbols
        self.bars = defaultdict(lambda: deque(maxlen=60))
        self.active = {}
        self.marks = {}
        self.last_epoch = {}
        self.last_signals = {}
        self.events = 0
        self.profiles = {}

    def step(self, event, now=None):
        now = time.time() if now is None else now
        symbol = event['symbol']
        try:
            price = float(event['last_price'])
            if event.get('exchange_timestamp_provided') is False:
                return
            epoch = exchange_epoch(event['timestamp'])
            if epoch is None:
                return
            if (not isfinite(price) or price <= 0 or not -2 <= now - epoch <= 60
                or not -2 <= now - event['ingest_wall_ms'] / 1000 <= 60
                or epoch < self.last_epoch.get(symbol, 0)):
                return
        except (KeyError, TypeError, ValueError):
            return
        if self.market == 'nse' and not is_market_open():
            return
        bid, ask = event.get('bid'), event.get('ask')
        if self.market == 'crypto' and not (bid and ask and 0 < bid <= ask and isfinite(ask)):
            return
        self.last_epoch[symbol] = epoch
        self.marks[symbol] = (bid or price, epoch)
        self.events += 1
        for name, profile, strategy, enabled in self.book.configurations(self.market):
            if name.startswith('marketwide-'):
                continue  # Only the broad scanner owns these books.
            exits = self.book.check_exits(name, {symbol: bid or price}, profile, now, 60, {symbol: epoch})
            for exit_symbol, outcome in exits:
                self.book.record_decision(name, dict(symbol=exit_symbol, created_at=now, action='SELL', strategy='risk', outcome=outcome))
            if not enabled or exits:
                continue
            # Archive the original challengers without abandoning their open positions.
            # Versioned broad-market challengers have a separate runner and books.
            if name in {f'shadow-{self.market}-{s}' for s in ('momentum', 'mean_reversion', 'breakout')} and profile == 'scalping':
                continue
            # Close a sampled price bucket only when the next real bucket arrives.
            # No synthetic fills or forward-filled gaps across sessions.
            key = (name, symbol)
            if self.profiles.get(key) != (profile, strategy):
                self.active.pop(key, None)
                self.bars.pop(key, None)
                self.profiles[key] = (profile, strategy)
            bucket = int(epoch) // INTERVAL[profile]
            last = self.active.get(key)
            self.active[key] = (bucket, price)
            if not last or bucket <= last[0]:
                continue
            closes = self.bars[key]
            if bucket != last[0] + 1 and self.market == 'crypto':
                closes.clear()
            closes.append(last[1])
            signal = evaluate(strategy, tuple(closes), symbol, self.market, profile, now)
            if signal.action == 'SELL':
                outcome = self.book.sell(name, symbol, bid or price, f'{name}:{symbol}:{bucket}:sell', strategy, now)
            elif signal.action == 'BUY':
                if bid and ask and (ask / bid - 1) + signal.est_cost >= signal.expected_return:
                    outcome = 'rejected:spread_and_cost'
                else:
                    outcome = self.book.buy(name, signal, ask or price, f'{name}:{symbol}:{bucket}:buy', max_pos=2, alloc=Decimal('0.05'), profile=profile, now=now)
            else:
                outcome = 'hold'
            self.last_signals[key] = dict(signal.to_dict(), outcome=outcome)
            self.book.record_decision(name, self.last_signals[key])

    async def run(self):
        async for event in self.stream.subscribe(self.symbols):
            if event.get('heartbeat'):
                continue
            try:
                await asyncio.to_thread(self.step, event)
            except Exception:
                logger.exception('Shadow evaluation failed for %s', self.market)
