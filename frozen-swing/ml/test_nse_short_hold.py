from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from nse_short_hold import centered_scores, prepare, replay, rotation_allowed, select


def scenario():
    names = ['AXISBANK.NS', 'ITC.NS', 'INFY.NS', 'MARUTI.NS', 'DIVISLAB.NS']
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(100)]
    frame = pd.DataFrame({s: 100 * 1.02 ** np.arange(100) for s in names}, index=days)
    prices = {k: frame.copy() for k in ('o', 'c')}
    features = dict(names=names, sectors=[str(i) for i in range(5)],
                    momentum5=np.full((100, 5), .10), vol=np.tile([.01, .02, .03, .04, .05], (100, 1)),
                    persistent=np.full((100, 5), True), correlations=np.tile(np.eye(5), (100, 1, 1)),
                    signals={m: np.tile([5, 4, 3, 2, 1], (100, 1))
                             for m in ('persistence', 'sector_neutral', 'correlation', 'rotation')})
    actions = {s: {'events': []} for s in names}
    return prices, features, actions


@pytest.mark.parametrize('hold', [1, 3, 5])
def test_holding_limits_daily_evaluation_and_closed_cash_accounting(hold):
    p, f, actions = scenario()
    daily = replay(p, f, 64, 85, 30, 'persistence', hold, 1, actions)
    weekly = replay(p, f, 64, 85, 30, 'persistence', hold, 5, actions)
    assert daily['daily_evaluations'] == weekly['daily_evaluations'] == 22
    assert 0 < daily['max_hold_sessions'] <= hold
    assert daily['entries'] == daily['exits'] == len(daily['trades'])
    assert daily['pnl'] == pytest.approx(sum(t['pnl'] for t in daily['trades']))
    assert daily['pnl'] == pytest.approx(daily['net'] * 100_000)
    assert daily['entries'] >= weekly['entries']


def test_cost_gate_does_not_force_entries_and_stressed_costs_reduce_net():
    p, f, actions = scenario()
    base = replay(p, f, 64, 85, 30, 'persistence', 3, 1, actions)
    stress = replay(p, f, 64, 85, 60, 'persistence', 3, 1, actions)
    assert stress['fees'] > 0 and stress['net'] < base['net']
    f['momentum5'][:] = .001
    cash = replay(p, f, 64, 85, 30, 'persistence', 3, 1, actions)
    assert cash['entries'] == 0 and cash['net'] == 0
    assert cash['mean_invested_sector_hhi'] is None
    assert cash['rejections']['projected_move_below_cost_buffer'] > 0


def test_sector_centering_and_correlation_cap_with_capped_risk_allocation():
    raw = np.array([[4., 2., 3., 1.]])
    centered = centered_scores(raw, ['bank', 'bank', 'it', 'it'])
    assert centered.tolist() == [[1., -1., 1., -1.]]
    corr = np.eye(4)
    corr[0, 2] = corr[2, 0] = .95
    selected, rejected = select([0, 1, 2, 3], ['bank', 'bank', 'it', 'energy'], corr, 'correlation')
    assert selected == [0, 3]
    assert rejected['sector_cap'] == rejected['correlation_cap_or_missing_history'] == 1
    p, f, actions = scenario()
    result = replay(p, f, 64, 85, 30, 'correlation', 3, 1, actions)
    assert all(t['entry_fraction'] <= .25 for t in result['trades'])


def test_rotation_requires_cost_covering_advantage_and_features_use_only_past():
    assert not rotation_allowed(.006, .005, 100, 100, Decimal(20_000), 100, 30)
    assert rotation_allowed(.10, .005, 100, 100, Decimal(20_000), 100, 30)
    p, _, actions = scenario()
    p.update(h=p['c'] * 1.01, l=p['c'] * .99, v=p['c'] * 0 + 10000)
    original = prepare(p, actions)
    for key in ('o', 'c', 'h', 'l'):
        p[key].iloc[80:] *= 5
    changed = prepare(p, actions)
    for model in original['signals']:
        np.testing.assert_allclose(original['signals'][model][:80], changed['signals'][model][:80])
    np.testing.assert_allclose(original['correlations'][:80], changed['correlations'][:80])


def test_rotation_compares_incumbent_and_replacement_over_same_horizon():
    p, f, actions = scenario()
    replacement = 'SBIN.NS'
    for frame in p.values():
        frame[replacement] = frame.iloc[:, 0]
    f['names'].append(replacement)
    f['sectors'].append('5')
    f['momentum5'] = np.tile([.10, .10, .10, .10, .10, .09], (100, 1))
    f['persistent'] = np.full((100, 6), True)
    f['correlations'] = np.tile(np.eye(6), (100, 1, 1))
    f['signals']['rotation'] = np.tile([6, 5, 4, 3, 2, 1], (100, 1))
    f['signals']['rotation'][65:, 5] = 7
    actions[replacement] = {'events': []}
    result = replay(p, f, 64, 85, 30, 'rotation', 3, 1, actions)
    assert result['rejections']['rotation_advantage_below_incremental_cost'] > 0
    assert 'rank_rotation' not in result['exit_reasons']
