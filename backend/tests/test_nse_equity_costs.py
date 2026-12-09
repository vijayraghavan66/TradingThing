from decimal import Decimal as D

import pytest

from app.intel.nse_equity_costs import delivery_order, intraday_round_trip
from app.intel.paper_market import NSE, UNIT


def test_zentec_reconciles_without_rewriting_delivery_booking():
    buy, sell = D('8280.16'), D('8256.24')
    assert NSE.fee(buy * UNIT, 'BUY') == 33_440_000
    assert NSE.fee(sell * UNIT, 'SELL') == 55_770_000
    assert delivery_order(buy, 'BUY', contract_stt=True) == D('33.16')
    assert delivery_order(sell, 'SELL', contract_stt=True) == D('55.51')
    assert intraday_round_trip(buy, sell) == D('22.38')
    assert sell - buy - D('89.21') == D('-113.13')


def test_intraday_brokerage_cap_and_invalid_inputs():
    assert intraday_round_trip(D('100000'), D('100000')) == D('82.69')
    assert delivery_order(D(1), 'BUY') > 0  # fixed brokerage; not a penny-stock exemption
    assert delivery_order(D(0), 'SELL') == 0
    with pytest.raises(ValueError):
        intraday_round_trip(D(0), D(1))
    with pytest.raises(ValueError):
        delivery_order(D('NaN'), 'SELL')
