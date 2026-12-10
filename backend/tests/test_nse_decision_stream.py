from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.intel.decision_time import Bar, Features, features_at
from app.intel.nse_decision_stream import Aggregation, frame, session
from upstox_client.feeder.proto import MarketDataFeedV3_pb2 as proto


OPEN = int(datetime(2026, 12, 10, 9, 15, tzinfo=ZoneInfo('Asia/Kolkata')).timestamp())


def bar(t, close=100, volume=7):
    return Bar(t,101,99,close,volume)


def test_aggregate_only_confirmed_minutes_with_replacements():
    a = Aggregation()
    for i in range(5):
        assert a.update('X',bar(OPEN+i*60)) is None
    assert a.update('X',bar(OPEN+240,99.5,12)) is None
    assert a.update('X',bar(OPEN+120)) is None
    assert a.update('X',bar(OPEN+300)) == Bar(OPEN,101,99,99.5,40)


def test_missing_minute_and_reconnect_never_fill_gap():
    a = Aggregation()
    for i in (0,1,3,4,5,6,7):
        assert a.update('X',bar(OPEN+i*60)) is None
    assert a.gaps
    a = Aggregation()  # reconnect invalidates in-flight minutes
    for i in (8,9,10):
        assert a.update('X',bar(OPEN+i*60)) is None
    for i in (11,12,13,14):
        assert a.update('X',bar(OPEN+i*60)) is None
    assert a.update('X',bar(OPEN+900)) == bar(OPEN+600,volume=35)


def test_session_warmup_never_uses_prior_session_or_missing_bar():
    f = Features(minimum=13,session=session)
    for i in range(25):
        t = OPEN-86400+i*300
        assert f.append(bar(t),t+300)
    for i in range(12):
        t = OPEN+i*300
        assert f.append(bar(t),t+300)
        assert f.value is None
    assert f.append(bar(OPEN+3600),OPEN+3900)
    q = SimpleNamespace(epoch=OPEN+3900,bid=99.99,ask=100.01,depth=10000,turnover=1e8)
    assert features_at(f,[],q,OPEN+3900) is not None
    assert f.append(bar(OPEN+4200),OPEN+4500)
    assert f.value is None


def test_binary_adapter_ignores_snapshots_and_stale_frames():
    msg = proto.FeedResponse(type=proto.live_feed,currentTs=OPEN*1000)
    row = msg.feeds['key'].fullFeed.marketFF
    row.ltpc.ltt = OPEN*1000
    row.ltpc.ltp = 100
    row.vtt = 50000
    row.marketLevel.bidAskQuote.add(bidP=99.99,askP=100.01,bidQ=200,askQ=200)
    row.marketOHLC.ohlc.add(interval='I1',ts=OPEN*1000,open=100,high=101,low=99,close=100,vol=7)
    [(key,q,b)] = frame(msg.SerializeToString(),OPEN+.5)
    assert (key,q.epoch,b) == ('key',OPEN,bar(OPEN))
    assert not list(frame(msg.SerializeToString(),OPEN+11))
    msg.type = proto.initial_feed
    assert not list(frame(msg.SerializeToString(),OPEN+.5))
