from decimal import Decimal

from app.intel.marketwide import Scanner, cash_instruments, spot_instruments
from app.intel.shadow import ShadowBook
from app.intel.signal import evaluate


def test_cash_scope_and_isin_deduplication():
    x = dict(segment='NSE_EQ', instrument_type='EQ', trading_symbol='TEST',
             isin='INE123', instrument_key='NSE_EQ|INE123')
    assert cash_instruments([x, dict(x, trading_symbol='DUP'), dict(x, segment='NSE_FO')]) == {
        'TEST.NS': 'NSE_EQ|INE123'}


def test_spot_filters_status_spread_and_turnover():
    pairs = {x: dict(status='online', quote='ZUSD', wsname=f'{x}/USD') for x in ('XBT', 'XDG', 'WIDE', 'THIN')}
    quotes = {x: dict(b=['100'], a=[ask], p=['100', '100'], v=['0', vol])
              for x, ask, vol in [('XBT', '100.1', '20000'), ('XDG', '100.1', '15000'), ('WIDE', '101', '20000'), ('THIN', '100', '5')]}
    assert spot_instruments(pairs, quotes) == {'BTC/USD': 2_000_000, 'DOGE/USD': 1_500_000}


def test_freshness_depth_and_rank_gate():
    s = Scanner()
    t = 1_800_000_000
    for i in range(31):
        price = 100 + i
        s.ingest('crypto', 'BTC/USD', t + i * 60, price, 2e6, price-.01, price+.01, 100, now=t+i*60)
    now = t + 1800
    s.ingest('crypto', 'FAKE/USD', now-90, 100, 2e6, 99.99, 100.01, 100, now=now)
    s.ingest('crypto', 'THIN/USD', now, 100, 2e6, 99.99, 100.01, 1, now=now)
    s.screen('crypto', now=now)
    state = s.status()['crypto']
    assert s.fresh_marks('crypto', now)['BTC/USD'] == (129.99, now)
    assert 'BTC/USD' not in s.fresh_marks('crypto', now+61)
    assert state['observed_symbols'] == 2
    assert state['latest']['evaluated']['momentum'] == 1
    assert state['totals']['evaluated:momentum'] == 1
    assert state['totals']['ranked:momentum'] == 1
    assert state['totals']['screen_observations'] == 2
    assert s.screened_at['crypto'] == {'BTC/USD': now, 'THIN/USD': now}
    assert state['latest']['rankings']['momentum'][0]['buffered_net'] > 0
    assert state['latest']['rejected']['spread_or_depth'] == 1
    assert state['totals']['stale_or_invalid'] == 1
    s.screen('crypto', now=now+61)
    assert s.status()['crypto']['latest']['screened'] == 0


def test_corrected_take_profit_is_positive_after_both_fees(tmp_path):
    book = ShadowBook(str(tmp_path / 'shadow.db'))
    name = 'marketwide-crypto-v1-momentum'
    book.create(name, 'crypto', '1000')
    t = 1_800_000_000
    sig = evaluate('momentum', range(100, 130), 'BTC/USD', 'crypto', 'scalping', t)
    assert book.buy(name, sig, 100, 'buy', profile='scalping', now=t) == 'filled'
    pos = book.open_positions(name)['BTC/USD']
    assert pos['take'] > pos['entry'] * Decimal('1.008')
    assert book.check_exits(name, {'BTC/USD': pos['take']}, 'scalping', t+1, price_ts={'BTC/USD':t+1}) == [('BTC/USD', 'filled')]
    fill = book.fills(name)[0]
    assert fill['reason'] == 'take_profit'
    assert Decimal(fill['pnl']) >= (pos['qty'] * pos['entry'] + pos['fee']) * Decimal('.008') - Decimal('.000001')
