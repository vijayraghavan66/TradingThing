"""Market-specific rules for the isolated forecast simulator, never a broker adapter."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_DOWN, ROUND_UP
from typing import Callable

from app.intel.nse_equity_costs import delivery_order, intraday_order

UNIT = 1_000_000


def always_open(epoch):
    return True


def nse_open(epoch):
    from app.core.market_calendar import is_market_open
    return is_market_open(datetime.fromtimestamp(epoch, timezone.utc))


@dataclass(frozen=True)
class PaperMarket:
    name: str
    money_unit: str
    suffix: str
    capital: int
    lot: int
    loss_limit: int
    max_pos: int
    slip: D
    quantity_step: D
    max_spread: float
    min_turnover: float = 0
    session_open: Callable[[float], bool] = always_open

    def square_off_at(self, epoch):
        return None

    def sell_fee(self, gross, *, buy_gross=None, opened=None, now=None):
        return self.fee(gross, 'SELL')

    def entry_session(self, now, expires):
        if self.name == 'crypto':
            return True
        # An expiry in a different session is never a valid intraday entry.
        from zoneinfo import ZoneInfo
        ist = ZoneInfo('Asia/Kolkata')
        return (0 < expires - now <= 3600 and self.session_open(now)
                and self.session_open(expires + 60)
                and datetime.fromtimestamp(now, ist).date() == datetime.fromtimestamp(expires + 60, ist).date())

    def price(self, price, side):
        adjusted = price * (1 + self.slip if side == 'BUY' else 1 - self.slip)
        if self.name != 'crypto':
            adjusted = adjusted.quantize(D('.01'), rounding=ROUND_UP if side == 'BUY' else ROUND_DOWN)
        return adjusted

    def fee(self, gross, side):
        """Return monetary microunits. NSE uses conservative delivery costs even for intraday closes."""
        if self.name == 'crypto':
            return (gross * D('.004')).to_integral_value(rounding=ROUND_UP)
        # Keep the live book's conservative delivery policy, including the
        # equity-STT proxy for ETFs until fund-specific tariffs are validated.
        return delivery_order(D(gross) / UNIT, side) * UNIT

    def buy_size(self, price):
        if self.name == 'crypto':
            return (D(self.lot - 2) / UNIT / (price * D('1.004'))).quantize(self.quantity_step, rounding=ROUND_DOWN)
        budget = D(self.lot) - self.fee(self.lot, 'BUY')
        return (budget / UNIT / price).quantize(self.quantity_step, rounding=ROUND_DOWN) if price > 0 else D(0)


KRAKEN = PaperMarket('crypto', 'USD microdollar', '/USD', 1000 * UNIT, 50 * UNIT, 30 * UNIT, 2,
                     D('.0005'), D('.00000001'), .002)
NSE = PaperMarket('nse', 'INR microrupee', '.NS', 100_000 * UNIT, 10_000 * UNIT, 3_000 * UNIT, 5,
                  D('.0005'), D(1), .002, 5_000_000, nse_open)


class IntradayMarket(PaperMarket):
    def square_off_at(self, epoch):
        from app.core.market_calendar import active_session_end
        end = active_session_end(datetime.fromtimestamp(epoch, timezone.utc))
        return end.timestamp() - 900 if end else None

    def entry_session(self, now, expires):
        cutoff = self.square_off_at(now)
        return cutoff is not None and expires + 60 <= cutoff and super().entry_session(now, expires)

    def fee(self, gross, side):
        return intraday_order(D(gross) / UNIT, side) * UNIT

    def sell_fee(self, gross, *, buy_gross=None, opened=None, now=None):
        buy = D(buy_gross) / UNIT
        sell = D(gross) / UNIT
        # A failed same-session exit is not a matched intraday transaction.
        # Reserve conservative delivery costs (including the buy fee difference)
        # and a modeled failed-square-off charge on the eventual real quote.
        if self.square_off_at(opened) != self.square_off_at(now):
            return UNIT * (delivery_order(sell, 'SELL') + delivery_order(buy, 'BUY')
                           - intraday_order(buy, 'BUY') + D(59))
        return UNIT * (intraday_order(sell, 'SELL', matched_buy=buy)
                       + (D(59) if now >= self.square_off_at(opened) + 300 else D(0)))


NSE_INTRADAY = IntradayMarket('nse-intraday', NSE.money_unit, NSE.suffix, NSE.capital, NSE.lot,
                              NSE.loss_limit, NSE.max_pos, NSE.slip, NSE.quantity_step,
                              NSE.max_spread, NSE.min_turnover, nse_open)
