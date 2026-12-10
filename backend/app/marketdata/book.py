"""L2 order book with Kraken v2 CRC32 checksum verification.

A failed checksum means an observation was missed or misapplied; the book is
marked invalid and must not be used for execution until a fresh snapshot.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from decimal import Decimal


def _fmt(value: Decimal, precision: int) -> str:
    text = f'{value:.{precision}f}'.replace('.', '')
    return text.lstrip('0') or '0'


def kraken_checksum(asks, bids, price_precision: int, qty_precision: int) -> int:
    """asks ascending, bids descending; each a list of (price, qty) Decimals."""
    parts = []
    for side in (asks[:10], bids[:10]):
        for price, qty in side:
            parts.append(_fmt(price, price_precision) + _fmt(qty, qty_precision))
    return zlib.crc32(''.join(parts).encode()) & 0xFFFFFFFF


@dataclass
class OrderBook:
    symbol: str
    depth: int
    price_precision: int | None = None
    qty_precision: int | None = None
    bids: dict = field(default_factory=dict)
    asks: dict = field(default_factory=dict)
    valid: bool = False
    exchange_ts: float | None = None
    received_ts: float | None = None
    updates: int = 0
    checksum_failures: int = 0

    def sorted_asks(self):
        return sorted(self.asks.items())

    def sorted_bids(self):
        return sorted(self.bids.items(), reverse=True)

    def _apply(self, side: dict, levels, ascending: bool):
        for lvl in levels:
            price, qty = Decimal(str(lvl['price'])), Decimal(str(lvl['qty']))
            if qty == 0:
                side.pop(price, None)
            else:
                side[price] = qty
        keep = sorted(side, reverse=not ascending)[:self.depth]
        for p in list(side):
            if p not in keep:
                del side[p]

    def snapshot(self, msg: dict, received: float, exchange_ts: float | None):
        self.bids.clear()
        self.asks.clear()
        self._apply(self.bids, msg.get('bids', []), ascending=False)
        self._apply(self.asks, msg.get('asks', []), ascending=True)
        self.received_ts, self.exchange_ts = received, exchange_ts or received
        self.valid = self.verify(msg.get('checksum'))
        return self.valid

    def update(self, msg: dict, received: float, exchange_ts: float | None):
        if not self.valid:
            return False
        self._apply(self.bids, msg.get('bids', []), ascending=False)
        self._apply(self.asks, msg.get('asks', []), ascending=True)
        self.received_ts = received
        if exchange_ts:
            self.exchange_ts = exchange_ts
        self.updates += 1
        self.valid = self.verify(msg.get('checksum'))
        return self.valid

    def verify(self, expected) -> bool:
        if expected is None or self.price_precision is None or self.qty_precision is None:
            return expected is None and bool(self.bids and self.asks)
        ok = kraken_checksum(self.sorted_asks(), self.sorted_bids(), self.price_precision, self.qty_precision) == int(expected)
        if not ok:
            self.checksum_failures += 1
        crossed = self.bids and self.asks and max(self.bids) >= min(self.asks)
        return ok and not crossed

    def view(self, levels: int = 10) -> dict:
        return dict(symbol=self.symbol, valid=self.valid, exchange_ts=self.exchange_ts, received_ts=self.received_ts,
                    bids=[[float(p), float(q)] for p, q in self.sorted_bids()[:levels]],
                    asks=[[float(p), float(q)] for p, q in self.sorted_asks()[:levels]],
                    checksum_failures=self.checksum_failures)
