"""Market-specific rules for the isolated forecast simulator, never a broker adapter."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_DOWN, ROUND_UP
from typing import Callable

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
        # Fixed brokerage, exchange/SEBI/IPFT, GST, STT, buy stamp and sell DP.
        # Equity delivery STT is also applied to ETFs as a conservative assumption.
        value = D(gross) / UNIT
        taxable = D(20) + value * D('.0000317') + (D(20) if side == 'SELL' else 0)
        duties = value * (D('.00115') if side == 'BUY' else D('.001'))
        return (taxable * D('1.18') + duties).quantize(D('.01'), rounding=ROUND_UP) * UNIT

    def buy_size(self, price):
        if self.name == 'crypto':
            return (D(self.lot - 2) / UNIT / (price * D('1.004'))).quantize(self.quantity_step, rounding=ROUND_DOWN)
        budget = D(self.lot) - self.fee(self.lot, 'BUY')
        return (budget / UNIT / price).quantize(self.quantity_step, rounding=ROUND_DOWN) if price > 0 else D(0)


KRAKEN = PaperMarket('crypto', 'USD microdollar', '/USD', 1000 * UNIT, 50 * UNIT, 30 * UNIT, 2,
                     D('.0005'), D('.00000001'), .002)
NSE = PaperMarket('nse', 'INR microrupee', '.NS', 100_000 * UNIT, 10_000 * UNIT, 3_000 * UNIT, 5,
                  D('.0005'), D(1), .002, 5_000_000, nse_open)
