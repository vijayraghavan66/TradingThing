import asyncio
import pytest
from app.data.market_stream import MarketStream


@pytest.mark.asyncio
async def test_two_subscribers_each_get_every_event():
    s = MarketStream("t")
    q1, q2 = asyncio.Queue(), asyncio.Queue()
    s.attach(q1, ["A"]); s.attach(q2, None)
    for p in (1.0, 2.0, 3.0):
        await s.ingest("A", p, source="x")
    await s.ingest("B", 9.0, source="x")
    assert [q1.get_nowait()["last_price"] for _ in range(3)] == [1.0, 2.0, 3.0]
    assert q1.empty()                      # symbol filter: B not delivered
    assert q2.qsize() == 4                 # non-destructive: second subscriber unaffected


@pytest.mark.asyncio
async def test_slow_subscriber_drops_oldest_and_detach():
    s = MarketStream("t", max_queue=2)
    q = asyncio.Queue(maxsize=2)
    sid = s.attach(q)
    for p in (1.0, 2.0, 3.0):
        await s.ingest("A", p)
    assert [q.get_nowait()["last_price"] for _ in range(2)] == [2.0, 3.0]
    s.detach(sid)
    await s.ingest("A", 4.0)
    assert q.empty() and s.metrics.subscribers == 0


@pytest.mark.asyncio
async def test_latency_uses_monotonic_and_wall_clock_fields():
    s = MarketStream("t"); q = asyncio.Queue(); s.attach(q)
    await s.ingest("A", 1.0)
    t = q.get_nowait()
    assert t["ingest_ts"] >= t["provider_ts"] and t["ingest_wall_ms"] > 1e12
