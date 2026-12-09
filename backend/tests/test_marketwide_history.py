from app.intel.history import CandleCache, completed, feature_window
from app.intel.marketwide import Scanner


def test_provider_cache_restart_incomplete_gap_and_overlap(tmp_path):
    now = 1800000000
    raw = [(ts, 100, 104, 98, 102, 101, 2) for ts in range(now - 1800, now + 60, 60)]
    raw[4] = (raw[4][0], 100, 101, 98, 102, 101, 2)
    bars = completed(raw, 'crypto', now)
    gap = raw[4][0]
    assert len(bars) == 29 and now not in bars and gap not in bars
    path = tmp_path / 'history.db'
    CandleCache(path).store('crypto', 'BTC/USD', bars, now)
    stored = CandleCache(path).load('crypto', 'BTC/USD', now)
    assert stored == bars
    assert feature_window(stored, {}, 'crypto', now) == ((), 0)
    closes, official = feature_window(stored, {gap: 101, now-60: 3}, 'crypto', now)
    assert len(closes) == 30 and closes[4] == 101 and closes[-1] == 102 and official == 29
    assert feature_window(stored, {}, 'crypto', now+1800) == ((), 0)


def test_nse_bootstrap_with_fresh_quote_only():
    now = 1800000000
    s = Scanner()
    symbol = 'TEST.NS'
    s.instruments['nse'][symbol] = 'NSE_EQ|INE123'
    s.ingest('nse', symbol, now, 150, 2e7, now=now)
    assert s.history_job('nse', now) == (symbol, 'NSE_EQ|INE123')
    assert s.history_job('nse', now+1) is None
    s.history['nse'][symbol] = ('NSE_EQ|INE123', {now - 60 * (30-i): 100+i for i in range(30)})
    s.screen('nse', now=now)
    assert s.cycles['nse']['evaluated']['momentum'] == 1
    assert s.cycles['nse']['decision_details'][0]['provider_bars'] == 30
    s.screen('nse', now=now+61)
    assert not s.cycles['nse']['evaluated']


def test_incremental_observations_preserve_actual_gap():
    now = 1800000000
    s = Scanner()
    sym = 'BTC/USD'
    for offset in (0, 60, 180, 240):
        ts = now + offset
        s.ingest('crypto', sym, ts, 100, 2e6, now=ts)
    row = s.rows['crypto'][sym]
    assert [t for t, _ in row.sampled] == [now, now+60, now+180]
    assert s.metrics['crypto']['sample_gaps'] == 1
    assert s.features('crypto', sym, row) == ((), 0)
