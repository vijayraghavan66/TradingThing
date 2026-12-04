from contextlib import closing
from datetime import datetime, timezone

import pandas as pd

from app.intel import learning


def test_only_complete_valid_exchange_bars_are_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(learning, 'HOME', tmp_path)
    ts = int(datetime(2026, 12, 4, 4, 0, tzinfo=timezone.utc).timestamp())
    frame = pd.DataFrame([
        (ts, 10, 13, 9, 12, 3), (ts + 300, 10, 11, 9, 12, 3),
        (ts + 301, 10, 13, 9, 12, 3), (ts + 600, 10, 13, 9, 12, 3),
    ], columns=['timestamp','open','high','low','close','volume'])
    rows = learning.normalize(frame, 'crypto', 'BTC/USD', ts + 600)
    assert len(rows) == 1
    learning.store(rows, ts + 600, home=tmp_path)
    learning.store(rows, ts + 600, home=tmp_path)
    assert learning.state()['samples'] == {'crypto': 1}
    with closing(learning.connect(tmp_path)) as db:
        assert db.execute('select source,ts,c from bars').fetchone() == ('kraken_ohlc', ts, 12)
    closed_ts = ts - 3600
    frame.loc[0,'timestamp'] = closed_ts
    assert not learning.normalize(frame, 'nse', 'RELIANCE.NS', ts + 600)


def test_schedule_state_persists(tmp_path, monkeypatch):
    monkeypatch.setattr(learning, 'HOME', tmp_path)
    learning.record('train', 101, 110, 'waiting for sufficient new labels')
    assert learning.state()['jobs']['train'] == {
        'started': 101, 'finished': 110, 'status': 'waiting for sufficient new labels', 'next_at': 86510,
    }
