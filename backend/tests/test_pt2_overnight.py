"""Overnight additions: hub ring slicing, NSE depth hub safety, gross-edge stats, schedule, NSE research."""
import sqlite3
import time
from collections import deque

import pytest

from app.experiments import scalper
from app.marketdata import hub as khub
from app.marketdata import nse_hub, nse_research


def test_trades_after_matches_full_scan_and_detects_gap():
    h = khub.Hub(['BTC/USD'])
    h.trades = deque(maxlen=100)
    for _ in range(250):
        h.seq += 1
        h.trades.append(dict(seq=h.seq))
    for after in (0, 10, 149, 150, 151, 200, 249, 250, 300):
        got = h.trades_after(after, 5000)
        want = [t for t in h.trades if t['seq'] > after]
        assert [t['seq'] for t in got['trades']] == [t['seq'] for t in want]
        assert got['gap'] == (after > 0 and after + 1 < 151)
    assert len(h.trades_after(150, 7)['trades']) == 7


def _hub(monkeypatch, open_=True):
    monkeypatch.setattr(nse_hub, 'session_open', lambda now: open_)
    h = nse_hub.NSEHub({'INFY.NS': 'NSE_EQ|INE009A01021'}, None)
    h.connected = True
    q = h.quotes['INFY.NS']
    now = time.time()
    q.bids, q.asks, q.received_ts, q.exchange_ts = [[1500.0, 10]], [[1500.5, 12]], now, now - .2
    return h, q


def test_nse_quote_executable_only_when_fresh_open_and_connected(monkeypatch):
    h, q = _hub(monkeypatch)
    assert h.snapshot('INFY.NS')['executable']
    q.received_ts -= 10
    assert h.snapshot('INFY.NS')['reason'] == 'stale_quote'
    q.received_ts = time.time(); q.exchange_ts = q.received_ts - 5
    assert h.snapshot('INFY.NS')['reason'] == 'exchange_frame_lagged'
    q.exchange_ts = q.received_ts; h.connected = False
    assert h.snapshot('INFY.NS')['reason'] == 'feed_disconnected'
    h2, _ = _hub(monkeypatch, open_=False)
    assert h2.snapshot('INFY.NS')['reason'] == 'session_closed'


def test_nse_hub_has_no_order_routes():
    app = nse_hub.build_app(nse_hub.NSEHub({'INFY.NS': 'NSE_EQ|X'}, None))
    paths = {r.path for r in app.routes}
    methods = {m for r in app.routes for m in getattr(r, 'methods', set())}
    assert not any(w in p for p in paths for w in ('order', 'cancel', 'modify', 'place'))
    assert methods <= {'GET', 'HEAD'}


async def test_nse_hub_reconnect_after_restart_preserves_sessions(monkeypatch, tmp_path):
    import asyncio
    from contextlib import asynccontextmanager

    original = nse_hub.NSEHub({'INFY.NS': 'NSE_EQ|X'}, tmp_path)
    original.db.executemany('insert into sessions values(?,100,200,"previous session")',
                           [(epoch,) for epoch in range(1, 6)])
    original.db.close()
    restarted = nse_hub.NSEHub({'INFY.NS': 'NSE_EQ|X'}, tmp_path)
    monkeypatch.setattr(nse_hub, 'session_open', lambda now: True)

    async def authorize(client):
        return 'wss://unused.invalid'

    class Socket:
        async def send(self, message):
            raise asyncio.CancelledError

    @asynccontextmanager
    async def connect(*args, **kwargs):
        yield Socket()

    monkeypatch.setattr(restarted, 'authorize', authorize)
    monkeypatch.setattr(nse_hub.websockets, 'connect', connect)
    try:
        with pytest.raises(asyncio.CancelledError):
            await restarted.run()
        rows = restarted.db.execute('select epoch,reason from sessions order by epoch').fetchall()
        assert rows == [(epoch, 'previous session') for epoch in range(1, 6)] + [(6, None)]
    finally:
        restarted.db.close()


def test_nse_frame_inferred_trades_and_stale_frames(monkeypatch):
    pb = pytest.importorskip('upstox_client.feeder.proto.MarketDataFeedV3_pb2')
    h, _ = _hub(monkeypatch)
    h.quotes['INFY.NS'].vtt = None

    def frame(ts_ms, vtt, ltp, bid, ask):
        m = pb.FeedResponse(type=pb.live_feed, currentTs=ts_ms)
        ff = m.feeds['NSE_EQ|INE009A01021'].fullFeed.marketFF
        ff.ltpc.ltp, ff.ltpc.ltt, ff.vtt = ltp, ts_ms, vtt
        lv = ff.marketLevel.bidAskQuote.add(); lv.bidP, lv.bidQ, lv.askP, lv.askQ = bid, 5, ask, 7
        return m.SerializeToString()

    now = time.time()
    h.handle(frame(int(now * 1000), 1000, 1500.0, 1500.0, 1500.5), now)
    h.handle(frame(int(now * 1000), 1100, 1500.5, 1500.0, 1500.5), now + .1)
    assert h.trades[-1]['qty'] == 100 and h.trades[-1]['side'] == 'buy' and h.trades[-1]['inferred']
    before = h.frames
    h.handle(frame(int((now - 60) * 1000), 1200, 1500.0, 1499, 1500), now)   # 60 s old: dropped
    assert h.frames == before and h.dropped_stale_frames == 1


def test_gross_stats_and_persistence(tmp_path):
    L = scalper.Ledger(tmp_path / 'l.sqlite3')
    g = scalper.gross_stats([100, 0.01, 0.0002])
    assert g['n'] == 100 and abs(g['mean'] - 1e-4) < 1e-12 and g['t'] is not None
    L.save_learner('x', {(0, 0, 0): [1, 0.1, 0.01]}, dict(n=1, hits=1, signal_n=0, signal_sum=0.0), [5, 0.5, 0.1])
    gross, stats, oos = [0, 0.0, 0.0], {}, dict(n=0, hits=0, signal_n=0, signal_sum=0.0)
    L.load_learner('x', stats, oos, gross)
    assert gross == [5, 0.5, 0.1] and stats[(0, 0, 0)][0] == 1


def test_existing_books_unchanged_and_low_turnover_books_added():
    names = [s.name for s in scalper.SPECS]
    assert names[:7] == ['scalp-5s', 'scalp-15s', 'scalp-30s', 'trade-1m', 'trade-5m',
                         'intraday-momentum-5m', 'intraday-meanrev-5m']
    assert {s.horizon for s in scalper.SPECS[7:]} >= {900, 3600}
    assert scalper.MIN_OBS == 200 and scalper.BUFFER == 0.0005


def test_minute_history_never_bridges_gaps():
    f = scalper.Features()
    f.mids['X'] = deque([(10_000.0, 2.0)], maxlen=900)
    f.minute_mids['X'] = deque([(1000.0, 1.0), (1060.0, 1.1)])
    assert f.mid_at('X', 1100.0) == 1.1
    assert f.mid_at('X', 5000.0) is None   # nearest minute sample too far back


def test_next_swing_evaluations(monkeypatch, tmp_path):
    from app.api import mission_control as mc
    import json
    for home in ('swing-forward-nse', 'swing-forward-kraken', 'swing-forward-nse-sector-v1'):
        (tmp_path / home).mkdir()
        (tmp_path / home / 'status.json').write_text(json.dumps(dict(started=1796883710.0)))  # 2026-12-10 11:51 IST
    monkeypatch.setattr(mc, 'SUPPORT', tmp_path)
    s = mc.next_swing_evaluations(1796919000.0)   # 2026-12-10 21:40 IST
    assert s['swing-nse']['next'] == 1796960700.0       # 2026-12-11 09:15 IST
    assert s['swing-kraken']['next'] == 1796947200.0    # 2026-12-11 00:00 UTC
    assert s['swing-kraken']['following'] - s['swing-kraken']['next'] == 10 * 86400


def test_nse_research_non_overlapping_and_epoch_safe(tmp_path):
    db = sqlite3.connect(tmp_path / 't.sqlite3')
    db.execute('create table samples(symbol, at, exchange_ts, bid, ask, bid_qty, ask_qty, depth_bid5, depth_ask5,'
               ' ltp, vtt, tbq, tsq, epoch)')
    for i in range(4000):
        p = 100 + (i % 7) * .05
        db.execute('insert into samples values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   ('A', float(i), float(i), p, p + .05, 10, 10, 1000, 1000, p, i, 5, 5, 1 if i < 2000 else 2))
    db.commit()
    rows = nse_research.load(db)
    r = nse_research.study(rows, 5, nse_research.round_trip_cost_fraction(500), notional=500)
    # 4000 s / 5 s windows, minus epoch boundary losses: never more than one label per window
    assert r['observations'] <= 4000 // 5
    assert r['observations'] > 500
    assert nse_research.round_trip_cost_fraction(50_000) > 0.001   # ~13 bp at ₹50k


def test_nse_research_rejects_stale_frames_internal_gaps_and_unfillable_size():
    rows = [(float(i), 100., 100.01, 1000, 1000, 10000, 10000, 10, 10, 1, float(i))
            for i in range(1200)]
    cost = nse_research.round_trip_cost_fraction(500)
    normal = nse_research.study({'X': rows}, 5, cost, notional=500)
    assert normal['observations'] > 100
    stale = [(*r[:10], r[0]-4) for r in rows]
    assert nse_research.study({'X': stale}, 5, cost, notional=500)['observations'] == 0
    thin = [(r[0],r[1],r[2],1,1,*r[5:]) for r in rows]
    assert nse_research.study({'X': thin}, 5, cost, notional=500)['observations'] == 0
    # Endpoints can straddle a hole within the same connection epoch.
    sparse = [r for r in rows if int(r[0]) % 6 in (0, 5)]
    assert nse_research.study({'X': sparse}, 5, cost, notional=500)['observations'] == 0


def test_nse_holdout_is_purged_and_candidates_are_not_execution_claims():
    import math
    rows = []
    for i in range(1200):
        bid = 100 * math.exp(i*.001)
        rows.append((float(i),bid,bid+.01,10000,10000,100000,100000,10,10,1,float(i)))
    result = nse_research.study({'X': rows}, 5, nse_research.round_trip_cost_fraction(5000), notional=5000)
    assert result['last_training_label'] < result['holdout_start']
    assert result['purged'] >= 1
    assert result['hypothetical_candidates'] > 0 and result['actual_trades'] == 0
    # Entry latency, both spread legs and fees lower returns below mid-to-mid growth.
    assert result['net_expectancy_bp'] < (math.exp(.005)-1)*10000
