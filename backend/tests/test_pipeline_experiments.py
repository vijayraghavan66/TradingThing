from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace
import sqlite3

from app.intel.marketwide import Observations
from app.intel.model_candidates import assess, decision_rows
from app.intel.rotation import CAPITAL, LIMITS, compare, fee
from app.intel.shadow import ShadowBook
from app.intel.signal import evaluate


def signal(symbol, now, bullish=True):
    return evaluate('momentum', tuple(range(100, 130)) if bullish else (100,) * 30, symbol, 'nse', now=now)


def test_rotation_is_atomic_and_charges_full_costs(tmp_path):
    now = 1800000000
    book = ShadowBook(str(tmp_path / 'shadow.db'))
    name = 'marketwide-nse-v2-rotation-5'
    book.create(name, 'nse', CAPITAL)
    assert book.buy(name, signal('A', now), 100, 'initial', now=now) == 'filled'
    before = book.summary(name, {})
    opts = dict(now=now+1, max_pos=5, alloc=D('.2'), max_qty=100, stop_pct=.02)
    assert book.rotate_nse(name, 'A', 101, signal('B', now, False), 100, 'failed', **opts) == 'rejected:not_actionable'
    assert book.summary(name, {}) == before and len(book.fills(name)) == 1
    assert book.rotate_nse(name, 'A', 101, signal('B', now), 100, 'success', **opts) == 'rotated'
    fills = list(reversed(book.fills(name)))
    assert [f['side'] for f in fills] == ['BUY', 'SELL', 'BUY']
    for f in fills:
        assert D(f['fee']) == fee(D(f['price']) * D(f['quantity']), f['side'])
    p = book.open_positions(name)['B']
    assert book.sell(name, 'B', p['take'], 'exit', 'net_take_profit', now+2) == 'filled'
    f = book.fills(name)[0]
    assert D(f['pnl']) >= (p['qty'] * p['entry'] + p['fee']) * D('.02') - D('.000001')
    report = book.summary(name, {})
    assert report['open_positions'] == 0 and report['net_pnl'] == report['realized']


def test_capacity_lanes_compare_under_same_capital_without_dispatch(tmp_path):
    now = 1800000000
    book = ShadowBook(str(tmp_path / 'shadow.db'))
    for n in LIMITS:
        book.create(f'marketwide-nse-v2-rotation-{n}', 'nse', CAPITAL)
    closes = tuple(range(100, 130))
    r = compare(book, {'A': Observations(now, 100, 2e7, 99.99, 100, 5e4)},
                {'A': dict(estimate=.05, closes=closes, signal=signal('A', now))}, now, False)
    assert list(map(int, r)) == list(LIMITS)
    for n in LIMITS:
        lane = r[str(n)]
        assert D(lane['equity']) == CAPITAL
        assert lane['rankings'][0]['notional'] <= float(CAPITAL / n)
        assert lane['rankings'][0]['decision'] == 'observation_only'
        assert not book.fills(lane['name'])


def test_rotation_requires_current_quotes_and_reports_unmarked_equity(tmp_path):
    now = 1800000000
    book = ShadowBook(str(tmp_path / 'shadow.db'))
    for n in LIMITS:
        book.create(f'marketwide-nse-v2-rotation-{n}', 'nse', CAPITAL)
    name = 'marketwide-nse-v2-rotation-5'
    assert book.buy(name, signal('A', now), 100, 'initial', now=now) == 'filled'
    r = compare(book, {'A': Observations(now-16, 80, 2e7, 79.99, 80, 5e4)}, {}, now, True)['5']
    assert r['valuation_stale'] == ['A'] and r['equity'] is None
    assert r['exits'][0]['reason'] == 'no_fresh_sell_depth'
    assert book.open_positions(name).keys() == {'A'}


def test_rotation_compares_only_matched_horizons(tmp_path):
    now = 1800000000
    book = ShadowBook(str(tmp_path / 'shadow.db'))
    for limit in LIMITS:
        book.create(f'marketwide-nse-v2-rotation-{limit}', 'nse', CAPITAL)
    name = 'marketwide-nse-v2-rotation-5'
    held = [f'A{i}' for i in range(5)]
    for s in held:
        assert book.buy(name, signal(s, now), 100, s, now=now) == 'filled'
    rows = {s: Observations(now, 100, 2e7, 99.99, 100, 5e4) for s in held + ['B']}
    outlook = {s: dict(estimate=-.02, signal=replace(signal(s, now), horizon_s=1800)) for s in held}
    outlook['B'] = dict(estimate=.10, closes=tuple(range(100, 130)), signal=signal('B', now))
    result = compare(book, rows, outlook, now, False)['5']
    assert result['rankings'][0]['decision'] == 'no_comparable_incumbent'
    outlook['A3']['signal'] = replace(outlook['A3']['signal'], horizon_s=outlook['B']['signal'].horizon_s)
    result = compare(book, rows, outlook, now, False)['5']
    assert result['rankings'][0]['incumbent'] == 'A3'
    assert result['rankings'][0]['decision'] == 'rotation_candidate_observe_only'


def test_models_match_fresh_quotes_and_do_not_trade_unvalidated(tmp_path):
    now = 1800000000
    path = tmp_path / 'learning.db'
    db = sqlite3.connect(path)
    with db:
        db.execute('create table versions(version text, model text, metadata text)')
        db.execute('create table predictions(version text, market text, symbol text, ts integer, target integer, expected real, actual real)')
        for name in ('lightgbm', 'catboost', 'kronos-mlx'):
            db.execute('insert into versions values(?,?,?)', (name, name, '{}'))
            for i in range(35):
                db.execute('insert into predictions values(?,?,?,?,?,?,?)', (name, 'crypto', 'BTC/USD', now-10000-i*300, now-8000-i*300, .01, .02))
            db.execute('insert into predictions values(?,?,?,?,?,?,?)', (name, 'crypto', 'BTC/USD', now-600, now+1200, .02, None))
    db.close()
    forecasts = assess(path, now)
    rows = decision_rows(forecasts, {'BTC/USD': SimpleNamespace(bid=100, ask=100.01, depth=100)}, now)
    assert len(rows) == 3
    assert all(r['indicative_lower_net'] > 0 and r['action'] == 'HOLD' for r in rows)
    assert all(r['calibration_samples'] == 35 for r in rows)
    assert decision_rows(forecasts, {}, now) == []
