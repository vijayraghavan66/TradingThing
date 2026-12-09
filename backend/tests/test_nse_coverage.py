import sqlite3

from app.intel.nse_coverage import ranked, store
from app.intel.nse_model_worker import Quote


def test_liquid_etf_slots_and_turnover_order():
    def quote(turnover, ask=100):
        return Quote(1, 99.99, ask, 20000, turnover)
    data = {'SILVERBEES.NS': quote(4_999_999), 'GOLDBEES.NS': quote(6e6),
            'NIFTYBEES.NS': quote(7e6), 'WIDE.NS': quote(1e9, 101),
            'LIQUID.NS': quote(1e8), 'SECOND.NS': quote(8e6)}
    assert ranked(data, 3) == ['GOLDBEES.NS', 'NIFTYBEES.NS', 'LIQUID.NS']


def test_append_is_idempotent_and_preserves_original():
    with sqlite3.connect(':memory:') as db:
        db.execute('create table bars(market,symbol,ts,o,h,l,c,v,source, primary key(market,symbol,ts))')
        row = ('nse','GOLDBEES.NS',300,10,12,9,11,100,'upstox_v3')
        assert store(db, [row]) == 1
        assert store(db, [row[:6]+(12,)+row[7:]]) == 0
        assert db.execute('select * from bars').fetchall() == [row]


def test_history_and_current_session_requests_are_interleaved(tmp_path, monkeypatch):
    from app.intel import nse_coverage as coverage
    from datetime import datetime

    now = datetime(2026, 12, 9, 12, 0, tzinfo=coverage.IST).timestamp()
    worker = coverage.Collector(tmp_path, None, 50, 12)
    worker.day = datetime.fromtimestamp(now, coverage.IST).date()
    worker.directory = {'GOLDBEES.NS': 'NSE_EQ|INF204KB17I5'}
    worker.cohort = list(worker.directory)
    worker.cursor = 1
    requested = []
    monkeypatch.setattr(worker, 'get', lambda path, _: requested.append(path) or {'candles': []})
    worker.tick(None, now, 'test')
    worker.tick(None, now + 12, 'test')
    worker.tick(None, now + 24, 'test')
    assert len(requested) == 2
    assert '/intraday/' not in requested[0] and '/intraday/' in requested[1]
    assert worker.counts['empty'] == 2
