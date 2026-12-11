import pytest

import medium_duration as study


def candles(n=700, step=14400):
    rows = []
    for i in range(n):
        price = 100+i*.2
        rows.append([i*step,price,price+.1,price-.1,price,price,100,10])
    return dict(source='fixture',as_of=n*step,intervals={'240':{'X/USD':rows}})


def test_costs_delayed_entry_nonoverlap_and_purged_diagnostics(monkeypatch):
    monkeypatch.setattr(study, 'HORIZONS', ((240,1440),))
    result = study.study(candles())
    row, = result['results']
    assert result['execution_enabled'] is False and result['actual_trades'] == 0
    assert result['break_even_gross_bp'] > 100
    assert row['first_entry'] == (42+2)*14400
    assert row['all_labels'] <= (700-42)//8
    assert row['purged'] >= 1
    later = row['cases']['always']['later']
    assert later['labels'] > 0
    assert later['mean_stressed_net_bp'] < later['mean_net_bp']
    assert study.net_return(100,100,.001) < -.009


def test_gaps_duplicates_and_incomplete_bars_are_not_synthetic_prices(monkeypatch):
    monkeypatch.setattr(study, 'HORIZONS', ((240,1440),))
    archive = candles()
    archive['intervals']['240']['X/USD'] = archive['intervals']['240']['X/USD'][::2]
    assert study.study(archive)['results'][0]['verdict'] == 'insufficient_contiguous_data'
    archive = candles()
    archive['intervals']['240']['X/USD'][3][0] = 0
    with pytest.raises(ValueError,match='Unordered/duplicate'):
        study.study(archive)
    archive = candles()
    archive['as_of'] -= 1
    with pytest.raises(ValueError,match='Invalid/incomplete'):
        study.study(archive)
