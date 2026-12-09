import pytest

from app.intel.kraken_coverage import completed_rows, roster


def test_roster_excludes_incumbent_and_ineligible_symbols():
    pairs = {key: dict(wsname=symbol, status=status, quote='ZUSD') for key, symbol, status in (
        ('X', 'XBT/USD', 'online'), ('A', 'AVAX/USD', 'online'), ('B', 'BAD/USD', 'cancel_only'),
        ('C', 'THIN/USD', 'online'))}
    tickers = {k: dict(b=['99.9'], a=['100'], p=['100', '100'], v=['100000', '100000']) for k in pairs}
    tickers['C']['v'][1] = '1'
    assert roster(pairs, tickers) == {'AVAX/USD': 'A'}


def test_only_completed_ohlc_without_interpolation():
    payload = {'AVAXUSD': [[300, 100, 102, 99, 101, 100, 3, 2],
                          [600, 100, 99, 98, 101, 100, 3, 2],
                          [900, 100, 102, 99, 101, 100, 3, 2]], 'last': 900}
    assert list(completed_rows(payload, 'AVAX/USD', 1000)) == [
        ('crypto', 'AVAX/USD', 300, 100., 102., 99., 101., 3., 'kraken_ohlc')]
    with pytest.raises(ValueError, match='Ambiguous'):
        list(completed_rows(dict(payload, BTCUSD=[]), 'AVAX/USD', 1000))
