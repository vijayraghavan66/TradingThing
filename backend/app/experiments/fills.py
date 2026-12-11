"""Execution simulation: queue-aware maker fills and depth-walking taker fills.

Rules (conservative):
* A resting limit joins the BACK of the displayed queue at its price.
* Only aggressor trades on the opposite side can fill it. Trades AT our price
  first consume the queue ahead; only the excess fills us. Trades THROUGH our
  price fill the remainder (bounded by the traded quantity).
* Merely touching the price never fills.
* Taker orders walk the visible book; insufficient depth => rejected.
* Fees: Kraken Pro spot, lowest-volume tier (maker 0.25%, taker 0.40%).
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

MAKER_FEE = 0.0025
TAKER_FEE = 0.0040


@dataclass
class RestingOrder:
    symbol: str
    side: str            # 'buy' | 'sell'
    price: float
    qty: float
    queue_ahead: float
    placed_ts: float
    expires_ts: float
    purpose: str         # 'entry' | 'exit'
    filled: float = 0.0
    cost: float = 0.0    # quote currency spent/received (pre-fee)
    last_fill_ts: float | None = None

    @property
    def remaining(self):
        return max(self.qty - self.filled, 0.0)

    def to_dict(self):
        return asdict(self)


def apply_trade(order: RestingOrder, trade: dict) -> float:
    """Apply one public trade print; returns quantity newly filled."""
    if (trade['symbol'] != order.symbol or not order.placed_ts < trade.get('received_ts', 0) < order.expires_ts
            or order.remaining <= 0):
        return 0.0
    aggressor_hits_us = (order.side == 'buy' and trade['side'] == 'sell') or (order.side == 'sell' and trade['side'] == 'buy')
    if not aggressor_hits_us:
        return 0.0
    px, q = trade['price'], trade['qty']
    through = px < order.price if order.side == 'buy' else px > order.price
    at = px == order.price
    if not (through or at):
        return 0.0
    if at:
        consumed = min(order.queue_ahead, q)
        order.queue_ahead -= consumed
        q -= consumed
    fill = min(order.remaining, q)
    if fill > 0:
        order.filled += fill
        order.cost += fill * order.price
        order.last_fill_ts = trade['received_ts']
    return fill


def taker_fill(book: dict, side: str, qty: float):
    """Walk the book. Returns (vwap, filled_qty) or None when depth is insufficient."""
    levels = book['asks'] if side == 'buy' else book['bids']
    left, notional = qty, 0.0
    for price, size in levels:
        take = min(left, size)
        notional += take * price
        left -= take
        if left <= 1e-12:
            return notional / qty, qty
    return None
