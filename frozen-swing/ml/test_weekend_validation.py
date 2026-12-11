from datetime import date, timedelta

import pandas as pd
import pytest

from weekend_validation import replay


def prices(value=100):
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(12)]
    return {k: pd.DataFrame({'A.NS': value}, index=days) for k in ('o', 'c')}


def test_closed_fold_conserves_money_and_stressed_costs_reduce_returns():
    p = prices()
    score = p['c'] * 0 + 1
    base = replay(p, score, 1, 10, 30)
    stress = replay(p, score, 1, 10, 60)
    assert base['entries'] == base['exits'] == 1
    assert base['mean_hold_sessions'] == 9
    assert base['pnl'] < -base['fees']
    assert stress['net'] < base['net'] < 0
    assert base['pnl'] == pytest.approx(base['net'] * 100_000)


def test_unaffordable_share_stays_cash_and_actions_are_not_silently_adjusted():
    p = prices(30_000)
    result = replay(p, p['c'] * 0 + 1, 1, 10, 30)
    assert result['entries'] == 0 and result['net'] == 0
    p = prices()
    result = replay(p, p['c'] * 0 + 1, 1, 10, 30, actions={
        'A.NS': {'events': [{'date': '2026-01-05', 'name': 'Split'}]}})
    assert result['held_action_events'] == [
        {'symbol': 'A.NS', 'day': '2026-01-05', 'action': 'Split'}]


def test_frozen_loss_gate_blocks_additional_entries_without_forcing_exit():
    p = prices()
    p['o'].loc[p['o'].index[3]:] = 50
    p['c'].loc[p['c'].index[3]:] = 50
    result = replay(p, p['c'] * 0 + 1, 1, 10, 30, cadence=2)
    assert result['loss_gated_evaluations'] > 0
    assert result['entries'] == result['exits'] == 1
    assert result['mean_hold_sessions'] == 9
