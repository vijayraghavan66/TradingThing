"""Upstox NSE cash-equity tariffs for paper research, not broker invoices.

Rates checked 2026-12-09 at https://upstox.com/brokerage-charges/.
Do not apply equity STT to ETF research without classifying the fund first.
"""
from decimal import Decimal as D, ROUND_HALF_UP, ROUND_UP

PAISA = D('.01')
EXCHANGE_WITH_IPFT = D('.0000307')
SEBI = D('.000001')
GST = D('.18')


def delivery_order(value, side, *, contract_stt=False, charge_dp=True):
    """One executed order; conservative paper accrual by default.

    For an isolated contract-note estimate round STT to the nearest rupee.
    Multiple executions require the broker's aggregation and DP rules.
    """
    if side not in ('BUY', 'SELL') or not value.is_finite() or value < 0:
        raise ValueError('Invalid NSE equity order')
    if not value:
        return D(0)
    dp = D(20) if side == 'SELL' and charge_dp else D(0)
    taxable = D(20) + value * (EXCHANGE_WITH_IPFT + SEBI) + dp
    stt = value * D('.001')
    stamp = value * D('.00015') if side == 'BUY' else D(0)
    if contract_stt:
        stt = stt.quantize(D(1), rounding=ROUND_HALF_UP)
    return (taxable * (1 + GST) + stt + stamp).quantize(PAISA, rounding=ROUND_UP)


def intraday_order(value, side, *, matched_buy=None):
    """Conservative per-order accrual; matched sell includes whole-rupee STT."""
    if side not in ('BUY', 'SELL') or not value.is_finite() or value < 0:
        raise ValueError('Invalid NSE intraday order')
    if not value:
        return D(0)
    taxable = min(D(20), value * D('.001')) + value * (EXCHANGE_WITH_IPFT + SEBI)
    if side == 'BUY':
        levy = value * D('.00003')
    else:
        if matched_buy is None or not matched_buy.is_finite() or matched_buy <= 0:
            raise ValueError('Intraday sale requires matched purchase turnover')
        levy = ((value + matched_buy) / 2 * D('.00025')).quantize(D(1), rounding=ROUND_HALF_UP)
    return (taxable * (1 + GST) + levy).quantize(PAISA, rounding=ROUND_UP)


def intraday_round_trip(buy_value, sell_value):
    """One fully matched round trip, same quantity; no delivery or margin.

    STT uses the average matched price, assessed on the sell quantity and
    rounded to the nearest rupee. Does not assume broker auto-square-off.
    """
    if any(not v.is_finite() or v <= 0 for v in (buy_value, sell_value)):
        raise ValueError('Invalid NSE intraday turnover')
    turnover = buy_value + sell_value
    brokerage = sum(min(D(20), v * D('.001')) for v in (buy_value, sell_value))
    taxable = brokerage + turnover * (EXCHANGE_WITH_IPFT + SEBI)
    stt = (turnover / 2 * D('.00025')).quantize(D(1), rounding=ROUND_HALF_UP)
    return (taxable * (1 + GST) + stt + buy_value * D('.00003')).quantize(PAISA, rounding=ROUND_UP)
