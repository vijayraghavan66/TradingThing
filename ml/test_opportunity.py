from dataclasses import replace

from opportunity import Opportunity, rank
from universe import crypto_universe, nse_universe


def test_rank_deducts_spread_and_fees_once_with_explicit_reasons():
    base = Opportunity('BTC/USD', .03, .001, .001, 99, 100, .004, .004, .0005, 50, 100, 60)
    eligible, skipped = rank([base, replace(base, symbol='ETH/USD', horizon_s=120),
                              replace(base, symbol='SOL/USD', forecast=.005),
                              replace(base, symbol='XRP/USD', available_notional=20),
                              replace(base, symbol='LTC/USD', correlation=.9),
                              replace(base, symbol='DOT/USD', bid=float('nan'))])
    assert [x['symbol'] for x in eligible] == ['BTC/USD', 'ETH/USD']
    expected = 99*.9995*.996*1.03/(100*1.0005*1.004)-1
    assert abs(eligible[0]['expected_net'] - expected) < 1e-12
    assert [x['reason'] for x in skipped] == ['below_cost_and_risk_buffer', 'insufficient_liquidity',
                                               'correlation_limit', 'invalid_input']


def test_metadata_excludes_derivatives_and_wide_spreads():
    equity = dict(segment='NSE_EQ', instrument_type='EQ', trading_symbol='ABC', isin='INE123', instrument_key='NSE_EQ|INE123')
    assert [r['symbol'] for r in nse_universe([equity, dict(equity, segment='NSE_FO')], [{'ISIN Code': 'INE123'}])] == ['ABC.NS']
    info = dict(status='online', quote='ZUSD', wsname='XBT/USD')
    tight = dict(b=['99.9'], a=['100'], p=['100','100'], v=['20000','20000'])
    assert [r['symbol'] for r in crypto_universe({'a':info,'b':dict(info,wsname='ETH/USD')},
                                               {'a':tight,'b':dict(tight,b=['95'])})] == ['BTC/USD']
